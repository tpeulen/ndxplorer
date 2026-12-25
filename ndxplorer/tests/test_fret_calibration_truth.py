"""The FRET calibration against simulated bursts whose correction factors are known.

Every expected value is what the bursts were drawn with (Hellenkamp et al. 2018):
``F_dd = T (1 - E) / gamma``, ``F_da = T E``, ``F_aa = beta T``, and Poisson counts of
``F_dd``, ``F_da + alpha F_dd + delta F_aa`` and ``F_aa`` plus background. What is
checked: that the factors come out, that an uncertainty is one (it covers the truth and
follows the number of bursts, and there is none where none was computed), that the
window shows the efficiencies the calibration found, and that a stored calibration with
made-up uncertainties says so.
"""
from __future__ import annotations

import json
import pathlib
import types

import numpy as np
import pytest
import yaml

tttrlib = pytest.importorskip("tttrlib")
if not hasattr(tttrlib, "auto_calibrate"):
    pytest.skip("tttrlib without auto_calibrate", allow_module_level=True)

from ndxplorer.analysis import fret_backend as fb  # noqa: E402
from ndxplorer.analysis import fret_calibration as fc  # noqa: E402

TRUTH = {"gamma": 0.8, "alpha": 0.07, "delta": 0.05, "beta": 0.9}
TAU_D0 = 3.8
WINDOW = {"gG/gR": 2.0, "PhiA": 0.32, "PhiD": 0.16, "alpha": 0.10, "beta": 0.07, "r": 0.85,
          "Bg_G|G": 0.0, "Bg_R|G": 0.0, "Bg_R|R": 0.0, "forster_radius": 51.5, "tauD0": TAU_D0}
SETTINGS = pathlib.Path(fc.__file__).parents[1] / "settings"


def simulate(fret=((0.3, 1500), (0.75, 1500)), seed=1, n_do=500, n_ao=400, tau_d0=TAU_D0,
             lifetimes=True, missing=np.nan, bg=(0.0, 0.0, 0.0)):
    """A PIE burst table; *missing* is written where no lifetime could be fitted."""
    rng = np.random.default_rng(seed)
    cols = {k: [] for k in ("dd", "da", "aa", "tau", "dur", "kind")}

    def add(n, e, kind, donor=True, acceptor=True):
        t = rng.gamma(3.0, 40.0, n) + 30.0
        dur = rng.gamma(4.0, 0.5, n) + 0.2
        f_dd = t * (1 - e) / TRUTH["gamma"] * donor
        f_da = t * e * (donor and acceptor)
        f_aa = TRUTH["beta"] * t * acceptor
        dd = rng.poisson(f_dd + bg[0] * dur)
        da = rng.poisson(f_da + TRUTH["alpha"] * f_dd + TRUTH["delta"] * f_aa + bg[1] * dur)
        aa = rng.poisson(f_aa + bg[2] * dur)
        mean = tau_d0 * (1 - e)
        tau = mean * (1 + rng.normal(size=n) * 1.2 / np.sqrt(np.maximum(f_dd, 1.0)))
        tau = np.where((f_dd > 0) & (dd >= 5) & (tau > 0.05), tau, missing)
        for key, value in (("dd", dd), ("da", da), ("aa", aa), ("tau", tau), ("dur", dur),
                           ("kind", np.full(n, kind))):
            cols[key].append(np.asarray(value, dtype=float))

    add(n_do, 0.0, -1, acceptor=False)
    add(n_ao, 0.0, -2, donor=False)
    for k, (e, n) in enumerate(fret):
        add(n, e, k)
    c = {k: np.concatenate(v) for k, v in cols.items()}
    table = {"Number of Photons (G|G)": c["dd"], "Number of Photons (R|G)": c["da"],
             "Number of Photons (R|R)": c["aa"], "Duration (ms)": c["dur"]}
    if lifetimes:
        table["Tau (G|G)"] = c["tau"]
    return table, c["kind"]


def calibrate(table, window=None, n_bootstrap=30, dimensions=("S",), **settings):
    window = dict(WINDOW, **(window or {}))
    opts = fc.CalibrationOptions(donor_lifetime=window["tauD0"])
    opts.background, opts.linker_sigma, opts.n_bootstrap = "none", 0.0, n_bootstrap
    for dim, attr in fc.DIMENSION_ATTRS.items():
        setattr(opts, attr, dim in dimensions)
    for key, value in settings.items():
        assert hasattr(opts, key), key
        setattr(opts, key, value)
    result = fc.calibrate(table, window, opts)
    assert result["ok"], result.get("error")
    return result


GATINGS = [("S",), ("S", "E"), ("S", "E", "tau_d")]


# ------------------------------------------------------------- the factors
@pytest.mark.parametrize("dimensions", GATINGS, ids="".join)
def test_the_default_calibration_finds_the_simulated_factors(dimensions):
    table, _ = simulate()
    result = calibrate(table, dimensions=dimensions)
    for name, tolerance in (("gamma", 0.04), ("alpha", 0.006), ("delta", 0.004), ("beta", 0.04)):
        assert result["factors"][name] == pytest.approx(TRUTH[name], abs=tolerance), name


@pytest.mark.parametrize("bg", [(0.0, 0.0, 0.0), (1.0, 3.0, 1.0)], ids=["no background", "background"])
def test_delta_does_not_depend_on_the_cut_that_selects_its_bursts(bg):
    """Three measurements with 3000 acceptor-only bursts each: delta to 0.6 %. The cut in S
    removes the bursts with many R|G photons: uncorrected, delta is 2-3 % low."""
    window = {"Bg_G|G": bg[0], "Bg_R|G": bg[1], "Bg_R|R": bg[2]}
    deltas, errors = [], []
    for seed in range(3):
        table, _ = simulate(seed=seed, n_ao=3000, bg=bg)
        result = calibrate(table, window=window, background="fixed", n_bootstrap=30)
        deltas.append(result["factors"]["delta"])
        errors.append(result["uncertainties"]["delta"])
    assert np.mean(deltas) == pytest.approx(TRUTH["delta"], rel=0.018)
    assert np.max(np.abs(np.array(deltas) - TRUTH["delta"]) / errors) < 3.0


def test_the_photons_left_after_the_background_are_not_cut_at_0(monkeypatch):
    """The R|R photons of a donor-only burst are background, around 0 once it is taken off.
    (In cal1 the cut gave 1600 of 3400 such bursts S = 1 exactly, and only they were taken as
    donor-only.) The background that was taken off is handed over with the photons."""
    seen, real = [], tttrlib.auto_calibrate
    monkeypatch.setattr(tttrlib, "auto_calibrate",
                        lambda columns, *a, **k: (seen.append(dict(columns)), real(columns, *a, **k))[1])
    table, _ = simulate(bg=(1.0, 1.0, 2.0))
    calibrate(table, window={"Bg_G|G": 1.0, "Bg_R|G": 1.0, "Bg_R|R": 2.0}, background="fixed",
              n_bootstrap=0)
    for columns in seen:
        assert min(np.min(columns[key]) for key in ("i_dd", "i_da", "i_aa")) < 0
        for key, detector in (("da", "R|G"), ("aa", "R|R")):
            np.testing.assert_allclose(columns["i_" + key] + columns["removed_" + key],
                                       table[f"Number of Photons ({detector})"], atol=1e-9)


@pytest.mark.parametrize("missing", [np.nan, 0.0, -1.0], ids=["nan", "0", "-1"])
@pytest.mark.parametrize("dimensions", GATINGS, ids="".join)
def test_a_burst_without_a_lifetime_is_not_a_burst_of_0_ns(dimensions, missing):
    """One FRET population: gamma can only come from the lifetimes. The acceptor-only
    bursts have none; read as 0 ns they made it 0.59."""
    table, _ = simulate(fret=((0.6, 3000),), missing=missing)
    result = calibrate(table, dimensions=dimensions)
    assert result["factors"]["gamma"] == pytest.approx(TRUTH["gamma"], abs=0.03)
    assert result["factors"]["delta"] == pytest.approx(TRUTH["delta"], abs=0.004)
    assert result["estimated"]["delta"] and result["estimated"]["alpha"]


def test_acceptor_only_bursts_with_a_lifetime_do_not_count_as_a_population():
    """Leaked and background photons get a fitted lifetime too; it says nothing on gamma."""
    table, kind = simulate(fret=((0.6, 3000),))
    rng = np.random.default_rng(4)
    table["Tau (G|G)"] = np.where(kind == -2, rng.uniform(0.5, 4.0, len(kind)),
                                  table["Tau (G|G)"])
    gamma = calibrate(table, n_bootstrap=0)["factors"]["gamma"]
    assert gamma == pytest.approx(TRUTH["gamma"], abs=0.03)


@pytest.mark.parametrize("default", [4.0, "shipped"])
def test_a_default_donor_lifetime_gives_way_to_the_measured_one_and_says_so(default):
    if default == "shipped":
        default = json.loads((SETTINGS / "mfd.constants.json").read_text())["tauD0"]
    table, _ = simulate(fret=((0.6, 3000),), tau_d0=3.2)
    result = calibrate(table, window={"tauD0": default}, n_bootstrap=0)
    assert result["constants"]["tauD0"] == pytest.approx(3.2, abs=0.04)
    assert result["factors"]["gamma"] == pytest.approx(TRUTH["gamma"], abs=0.03)
    assert any("donor-only bursts was used instead of the default" in n for n in result["notes"])


def test_a_donor_lifetime_somebody_set_is_kept_and_a_contradiction_is_said():
    table, _ = simulate(tau_d0=3.2)
    result = calibrate(table, window={"tauD0": 3.7}, n_bootstrap=0)
    assert result["constants"]["tauD0"] == 3.7
    assert any("but tau_D(0) = 3.700 ns was used" in n for n in result["notes"])


# ------------------------------------------------------- the uncertainties
def test_the_uncertainties_cover_the_truth():
    """Eight measurements, four factors: no deviation beyond 4.5 stated errors, and as a whole
    of the size of the stated errors. (The 'Global likelihood' had beta wrong by 40 of its.)"""
    pulls = []
    for seed in range(8):
        table, _ = simulate(seed=seed, fret=((0.3, 800), (0.75, 800)), n_do=300, n_ao=300)
        result = calibrate(table, n_bootstrap=40)
        pulls.append([(result["factors"][n] - TRUTH[n]) / result["uncertainties"][n]
                      for n in ("alpha", "gamma", "beta", "delta")])
    pulls = np.array(pulls)
    assert np.all(np.isfinite(pulls))
    assert np.max(np.abs(pulls)) < 4.5
    assert np.sqrt(np.mean(pulls ** 2)) < 2.0


@pytest.mark.parametrize("source, fret", [("auto", ((0.3, 1), (0.75, 1))), ("auto", ((0.6, 2),)),
                                          ("lifetime", ((0.3, 1), (0.75, 1)))])
def test_an_uncertainty_follows_the_number_of_bursts(source, fret):
    """Nine times the bursts, a third of the error; a constant does not do that."""
    errors = []
    for scale in (1, 9):
        table, _ = simulate(fret=[(e, 300 * n * scale) for e, n in fret], n_do=200 * scale,
                            n_ao=200 * scale)
        result = calibrate(table, n_bootstrap=60, gamma_source=source, species_factors="off")
        errors.append([result["uncertainties"][n] for n in ("gamma", "alpha", "delta")])
    ratio = np.array(errors[0]) / np.array(errors[1])
    assert np.all((ratio > 1.8) & (ratio < 5.0)), ratio


def test_without_a_bootstrap_there_are_no_uncertainties():
    result = calibrate(simulate()[0], n_bootstrap=0)
    assert all(np.isnan(result["uncertainties"][n]) for n in ("gamma", "alpha", "beta", "delta"))


def test_what_the_data_does_not_determine_is_named():
    """One population without lifetimes says nothing about gamma: it stays, and has no error."""
    table, _ = simulate(fret=((0.6, 3000),), lifetimes=False)
    result = calibrate(table)
    assert result["factors"]["gamma"] == 1.0  # the window's
    assert np.isnan(result["uncertainties"]["gamma"])
    assert fc.undetermined(result) == ["gamma"]
    text = fc.report_text(result)
    assert "Not determined by this measurement, kept as before: gamma" in text
    assert "tau_D(0)" not in text and "tauD0" not in result["constants"]


# ---------------------------------------------------- the constants written
@pytest.mark.parametrize("beta", [0.04, 0.9, 20.0])
def test_the_window_gets_the_factor_that_was_found(beta):
    """r = 1/beta was cut to 0.1:5, and to 1 for beta below 0.05."""
    factors = dict(fb.factors_from_constants(WINDOW), beta=beta)
    constants = fb.constants_from_factors(factors)
    assert constants["r"] == pytest.approx(1.0 / beta)
    assert fb.factors_from_constants(constants)["beta"] == pytest.approx(beta)


def test_a_short_donor_lifetime_does_not_change_the_quantum_yield():
    factors = fb.factors_from_constants({"PhiA": 0.32, "PhiD": 0.8, "gG/gR": 0.5, "tauD0": 1.0})
    assert factors["phi_d"] == 0.8 and factors["gamma"] == pytest.approx(0.8)


# ------------------------------------------------------------- the finder
def test_hdbscan_is_the_default_everywhere():
    dialog = pytest.importorskip("ndxplorer.app.features.accurate_fret").OptionsDialog
    app = types.SimpleNamespace(model=types.SimpleNamespace(
        source=types.SimpleNamespace(parameter_names=["Number of Photons (G|G)"]),
        manager=types.SimpleNamespace(constants={"tauD0": 4.0})))
    window = dialog(types.SimpleNamespace(app=app))
    if not fb.population_method_reason():
        assert window.options.population_method == "hdbscan"
    assert fc.CalibrationOptions().population_method == "hdbscan"
    assert calibrate(simulate()[0], n_bootstrap=0)["population_method"] == "hdbscan"

    def choices(sections):
        for section in sections:
            if section.get("attr") == "population_method":
                yield section["options"]
            yield from choices(section.get("sections") or [])

    assert list(choices(fc.CalibrationOptions.spec()["sections"])) == [["hdbscan", "gmm"]]


@pytest.mark.parametrize("stored", ["likelihood", "global_likelihood", "mle"])
def test_a_setting_that_names_the_removed_method_takes_the_default_and_says_so(stored):
    table, _ = simulate()
    result = calibrate(table, population_method=stored, n_bootstrap=0)
    assert result["population_method"] == "hdbscan"
    assert any("'Global likelihood' was removed" in n for n in result["notes"])
    default = calibrate(table, n_bootstrap=0)
    assert result["factors"] == default["factors"]


def test_the_report_names_the_finder_that_found_the_populations():
    table, _ = simulate()
    by_s = "\n".join(fc.population_summary(calibrate(table, n_bootstrap=0)))
    assert "stoichiometry gating" in by_s and "HDBSCAN" not in by_s
    by_e = "\n".join(fc.population_summary(calibrate(table, dimensions=("S", "E"),
                                                     n_bootstrap=0)))
    assert "populations found by HDBSCAN" in by_e


# ------------------------------------------------------ what the window shows
def _rate_columns(table, seed=2):
    """The table as Burst Analysis writes it: each detector's rate over its own photons' span."""
    rng = np.random.default_rng(seed)
    out = dict(table)
    for det, gate in (("G|G", "prompt"), ("R|G", "prompt"), ("R|R", "delayed")):
        n = table[f"Number of Photons ({det})"]
        span = table["Duration (ms)"] * np.where(n > 1, (n - 1) / (n + 1), np.nan) \
            * rng.uniform(0.9, 1.0, len(n))
        out[f"{det} Count Rate (KHz)"] = np.where(n > 1, n / span, -1.0)
        out[f"S {gate} {det} (kHz) | 0:100"] = np.where(n > 1, n / span, -1.0)
        out[f"S {gate} {det} (photons) | 0:100"] = n
    return out


@pytest.mark.parametrize("mode", [None, "pie", "alex"])
def test_the_windows_efficiency_is_the_calibrated_one(mode):
    """The equations recompute the columns from the constants: same bursts, same E and S.

    From the detectors' own count rates and cut off at 0, a population at E = 0.05 was shown
    at 0.10; the simulated truth is the median here."""
    from ndxplorer.core.data_source import DataSource
    from ndxplorer.core.excitation_mode import equations_for_mode

    table, kind = simulate(fret=((0.05, 2000), (0.75, 2000)))
    table = _rate_columns(table)
    result = calibrate(table)
    source = DataSource.from_columns(table)
    equations = yaml.safe_load((SETTINGS / "mfd.equations.yaml").read_text(encoding="utf-8"))
    source.compute_columns(constants=dict(WINDOW, **result["constants"]),
                           equations=equations_for_mode(equations, mode))
    fret = kind >= 0
    for name in ("FRET efficiency", "Stoichiometry"):
        np.testing.assert_allclose(source.column_values(name)[fret],
                                   result["new_columns"][name][fret], atol=1e-6)
    shown = source.column_values("FRET efficiency")
    assert np.median(shown[kind == 0]) == pytest.approx(0.05, abs=0.01)
    assert np.median(shown[kind == 1]) == pytest.approx(0.75, abs=0.01)
    assert np.min(shown[kind == 0]) < 0  # the lower half of the population is still there


def test_without_donor_and_sensitised_signal_there_is_no_efficiency():
    """An acceptor-only burst whose corrected photons cancel has no E: missing, not 4.5e15."""
    from ndxplorer.core.data_source import DataSource

    # alpha 0.1, delta 0.07: 3 - 0.1 * 3 - 0.07 * 81.43 = -3 -> the sum is 0 up to rounding
    table = {"Duration (ms)": np.full(3, 1.0),
             "Number of Photons (G|G)": np.array([3.0, 30.0, 0.0]),
             "Number of Photons (R|G)": np.array([3.0, 33.0, 5.0]),
             "Number of Photons (R|R)": np.array([5.7 / 0.07, 0.0, 100.0])}
    source = DataSource.from_columns(table)
    equations = yaml.safe_load((SETTINGS / "mfd.equations.yaml").read_text(encoding="utf-8"))
    source.compute_columns(constants=dict(WINDOW, **{
        "Bg_G|G": 0.0, "Bg_R|G": 0.0, "Bg_R|R": 0.0, "alpha": 0.1, "beta": 0.07, "r": 1.0,
        "gG/gR": 1.0, "PhiA": 1.0, "PhiD": 1.0}), equations=equations)
    e = source.column_values("FRET efficiency")
    assert np.isnan(e[0]) and np.isnan(e[2])  # 5 - 0.07 * 100 = -2: less than nothing
    assert e[1] == pytest.approx(0.5)


def test_the_window_uses_the_gamma_of_each_population(tmp_path, monkeypatch):
    """Per-population gammas are read by the equations too: E 0.3 and 0.7, not 0.37 and 0.86."""
    pytest.importorskip("emtk.pil_painter")
    from emtk.pil_painter import PilPainter

    from ndxplorer.app.frame import NdxApp
    from ndxplorer.core.data_source import DataSource
    from ndxplorer.tests.test_fret_population_options import ZERO, bursts, options

    monkeypatch.setenv("HOME", str(tmp_path))
    columns = bursts()
    columns["Duration (ms)"] = np.random.default_rng(1).uniform(1, 3, len(columns["Tau (G|G)"]))
    app = NdxApp(layout_store=None)
    try:
        app.model.set_source(DataSource.from_columns(columns))

        def draw():
            for _ in range(2):
                app.draw(PilPainter(1400, 900), 0.0, 0.0, 1400.0, 900.0)

        draw()
        feature = next(f for f in app.features if f.name == "accurate_fret")
        feature.write_constants(dict(ZERO))
        feature.task_mode = "inline"

        def shown():
            draw()
            source, result = app.model.source, feature.window.result
            population = source.column_values("Population")
            return result, [np.nanmedian(source.column_values(name)[population == s])
                            for name in ("FRET efficiency", "Stoichiometry") for s in (0, 1)]

        feature.run(options("auto"))
        result, values = shown()
        assert result["model_selection"]["selected"] == "species"
        assert values == pytest.approx([0.3, 0.7, 0.5, 0.5], abs=0.015)
        assert [p["E"] for p in result["populations"]] == pytest.approx([0.3, 0.7], abs=0.015)
        assert result["factors"]["beta"] == pytest.approx(0.9, abs=0.03)
        # one gamma for all again: the equations must not go on with the two
        feature.run(options("off"))
        result, values = shown()
        assert values[:2] == pytest.approx([p["E"] for p in result["populations"]], abs=0.01)
    finally:
        app.close()


# ---------------------------------------------------- stored calibrations
WRITTEN = {"gamma": 0.01, "alpha": 0.005, "beta": 0.02, "delta": 0.005, "tau_d0": 0.02}


@pytest.mark.parametrize("document", [
    {"uncertainties": WRITTEN, "saved_utc": "2026-12-01T10:00:00"},
    {"report": "  stoichiometry cuts (global likelihood): 0.2 / 0.8"},
    {"population_method": "likelihood", "revision": 2},
])
def test_a_stored_calibration_of_the_removed_method_says_its_errors_were_not_computed(document):
    assert fc.uncertainties_were_written(document)
    text = fc.stored_warning(document)
    assert "were not computed" in text and "Calibrate again" in text


def test_only_the_affected_stored_calibrations_carry_a_warning():
    from ndxplorer.io.fret_calibration_io import payload, read_payload

    result = calibrate(simulate()[0])
    back = read_payload(payload(result["constants"], result=result))
    assert back["ok"] and back["warning"] == ""
    assert back["document"]["population_method"] == "hdbscan"
    old = {"columns": {"tau_f": "Tau (G|G)"}, "uncertainties": {"gamma": 0.006}}
    assert "0 ns" in fc.stored_warning(dict(old, saved_utc="2026-12-01T10:00:00"))
    assert fc.stored_warning(dict(old, saved_utc="2026-11-10T10:00:00")) == ""
    assert fc.stored_warning(dict(old, columns={}, saved_utc="2026-12-01T10:00:00")) == ""
    assert fc.stored_warning(None) == ""
