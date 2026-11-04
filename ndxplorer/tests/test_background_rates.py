"""ndX's shipped equations against simulated bursts with a known background.

A background is a rate per detector, ``Bg_<detector>`` (kHz); a burst collects
it for as long as the burst lasts, ``Bg x Duration (ms)`` photons in each
detector. The bursts here are simulated photon by photon -- donor, FRET,
leakage, direct excitation and a Poisson background, each photon at a time
inside the burst -- and written as the burst table writes them (per-detector
counts, the burst's duration, each detector's own span and count rate, the PIE
streams), so every background-correcting equation is checked against the truth
it should recover:

* the corrected photons ``Fg``, ``Fr`` (and their PIE / ALEX forms, ``Fy``),
* the FRET efficiency, the stoichiometry and the proximity ratio,
* the phasor's background share ``f_bg (<det>)``,

and the definitions they replaced (rates minus a placeholder ``Bg`` of 1.2 kHz,
ratios of per-detector count rates) are shown to miss it.
"""
from __future__ import annotations

import pathlib

import numpy as np
import pytest
import yaml

from ndxplorer.core.data_source import compute_values, float_column, store_from_columns

SHIPPED = pathlib.Path(__file__).resolve().parents[1] / "settings"

#: The truth of the simulation.
E_TRUE, S_TRUE = 0.30, 0.50
BG = {"G|G": 3.0, "R|G": 2.0, "R|R": 1.5}  # kHz
ALPHA, BETA = 0.08, 0.05
BRIGHT = 25.0  # kHz: donor + acceptor (gamma = 1) under donor excitation
N_BURSTS = 20000


def _simulate(seed: int = 7, beta: float = BETA) -> dict:
    """A burst table of :data:`N_BURSTS` simulated bursts and their truth (*beta*: the direct
    excitation; a setup without PIE/ALEX has no R|R to correct it with)."""
    rng = np.random.default_rng(seed)
    duration = rng.uniform(0.5, 5.0, N_BURSTS)  # ms
    # expected fluorescence photons of each burst (gamma = 1: PhiA/PhiD = gG/gR = 1)
    d = BRIGHT * (1 - E_TRUE) * duration
    a = BRIGHT * E_TRUE * duration
    y = (a + d) * (1 - S_TRUE) / S_TRUE  # S = (a + d) / (a + d + y), r = 1
    expected = {
        "G|G": d + BG["G|G"] * duration,
        "R|G": a + ALPHA * d + beta * y + BG["R|G"] * duration,
        "R|R": y + BG["R|R"] * duration,
    }
    columns: dict = {}
    first = np.full(N_BURSTS, np.inf)
    last = np.full(N_BURSTS, -np.inf)
    times = {}
    for det, mean in expected.items():
        n = rng.poisson(mean)
        times[det] = [np.sort(rng.uniform(0.0, t, k)) for t, k in zip(duration, n)]
        span = np.array([(s[-1] - s[0]) if s.size > 1 else (0.0 if s.size else -1.0)
                         for s in times[det]])
        columns[f"Number of Photons ({det})"] = n.astype(float)
        columns[f"Duration ({det}) (ms)"] = span
        with np.errstate(divide="ignore", invalid="ignore"):
            columns[f"{det} Count Rate (KHz)"] = np.where(span > 0, n / span, np.nan)
        first = np.minimum(first, [s[0] if s.size else np.inf for s in times[det]])
        last = np.maximum(last, [s[-1] if s.size else -np.inf for s in times[det]])
    # the burst: from its first to its last photon of any detector
    columns["Duration (ms)"] = last - first
    columns["Number of Photons"] = sum(columns[f"Number of Photons ({d})"] for d in BG)
    # PIE streams: the detectors of this setup are the streams (prompt G|G, R|G; delayed R|R)
    for window, det, r in (("prompt", "G|G", "10-250"), ("prompt", "R|G", "10-250"),
                           ("delayed", "R|R", "250-500")):
        columns[f"S {window} {det} (photons) | {r}"] = columns[f"Number of Photons ({det})"]
        columns[f"S {window} {det} (kHz) | {r}"] = columns[f"{det} Count Rate (KHz)"]
    # ALEX tables: counts and the burst duration Tau in seconds
    columns["F_Dexc_Dem"] = columns["Number of Photons (G|G)"]
    columns["F_Dexc_Aem"] = columns["Number of Photons (R|G)"]
    columns["F_Aexc_Aem"] = columns["Number of Photons (R|R)"]
    columns["Tau"] = columns["Duration (ms)"] * 1e-3
    return {"columns": columns, "d": d, "a": a, "y": y, "duration": duration}


def _constants(bg=None) -> dict:
    out = {"gG/gR": 1.0, "PhiA": 0.8, "PhiD": 0.8, "alpha": ALPHA, "beta": BETA, "r": 1.0,
           "forster_radius": 52.0, "tauD0": 4.0}
    out.update({f"Bg_{d}": v for d, v in (BG if bg is None else bg).items()})
    return out


def _shipped_equations() -> list:
    return yaml.safe_load((SHIPPED / "mfd.equations.yaml").read_text(encoding="utf-8"))


def _compute(columns: dict, equations: list, constants: dict) -> dict:
    store = store_from_columns({k: np.asarray(v, dtype=float) for k, v in columns.items()})
    compute_values(store, constants=constants, equations=equations)
    names = [store.column(i).name() for i in range(store.n_columns())]
    return {n: float_column(store, store.find(n)) for n in names}


@pytest.fixture(scope="module")
def simulated():
    sim = _simulate()
    sim["out"] = _compute(sim["columns"], _shipped_equations(), _constants())
    return sim


@pytest.fixture(scope="module")
def two_colour():
    """Bursts without direct excitation, for the equations of a setup without R|R."""
    sim = _simulate(seed=11, beta=0.0)
    sim["out"] = _compute(sim["columns"], _shipped_equations(), _constants())
    return sim


def _pooled(out: dict, num: str, den: list) -> float:
    """A ratio of photon sums over all bursts: unbiased by the per-burst Poisson noise."""
    good = np.all([np.isfinite(out[n]) for n in [num] + den], axis=0)
    return float(np.sum(out[num][good]) / np.sum(sum(out[n][good] for n in den)))


def test_corrected_photons_are_the_fluorescence(simulated, two_colour):
    """``Fg``, ``Fr``, ``Fy`` (and the PIE / ALEX forms): the fluorescence, on average."""
    out = two_colour["out"]
    assert np.mean(out["Fg"]) == pytest.approx(np.mean(two_colour["d"]), rel=0.01)
    assert np.mean(out["Fr"]) == pytest.approx(np.mean(two_colour["a"]), rel=0.01)
    out = simulated["out"]
    for suffix in ("(PIE)", "(ALEX)"):
        assert np.mean(out[f"Fg{suffix}"]) == pytest.approx(np.mean(simulated["d"]), rel=0.01)
        assert np.mean(out[f"Fr{suffix}"]) == pytest.approx(np.mean(simulated["a"]), rel=0.01)
        assert np.mean(out[f"Fy{suffix}"]) == pytest.approx(np.mean(simulated["y"]), rel=0.01)


@pytest.mark.parametrize("suffix", ["", "(PIE)", "(ALEX)"])
def test_efficiency_matches_the_truth(simulated, two_colour, suffix):
    out = (two_colour if suffix == "" else simulated)["out"]
    pooled = _pooled(out, f"Fr{suffix}", [f"Fr{suffix}", f"Fg{suffix}"])
    assert pooled == pytest.approx(E_TRUE, abs=0.005)
    e = out[f"FRET efficiency{suffix}"]
    assert np.nanmedian(e[np.isfinite(e)]) == pytest.approx(E_TRUE, abs=0.03)


@pytest.mark.parametrize("suffix", ["(PIE)", "(ALEX)"])
def test_stoichiometry_matches_the_truth(simulated, suffix):
    out = simulated["out"]
    num = out[f"Fr{suffix}"] + out[f"Fg{suffix}"]
    den = num + out[f"Fy{suffix}"]
    assert float(np.nansum(num) / np.nansum(den)) == pytest.approx(S_TRUE, abs=0.005)
    s = out[f"Stoichiometry {suffix}"]
    assert np.nanmedian(s[np.isfinite(s)]) == pytest.approx(S_TRUE, abs=0.03)


def test_proximity_ratio_is_a_ratio_of_counts(simulated):
    out, c = simulated["out"], simulated["columns"]
    expected = c["Number of Photons (R|G)"] / (c["Number of Photons (G|G)"]
                                               + c["Number of Photons (R|G)"])
    assert np.allclose(out["Proximity ratio"], expected, equal_nan=True)


def test_phasor_background_share_is_rate_times_duration(simulated):
    out, c = simulated["out"], simulated["columns"]
    # f_bg needs the phasor columns' inputs only: give it a g, s pair
    cols = dict(c, **{"g (G|G)": np.full(N_BURSTS, 0.5), "s (G|G)": np.full(N_BURSTS, 0.3)})
    phasor = _compute(cols, _shipped_equations(), _constants() | {
        "g_irf (G|G)": 1.0, "s_irf (G|G)": 0.0})
    expected = BG["G|G"] * c["Duration (ms)"] / c["Number of Photons (G|G)"]
    assert np.allclose(phasor["f_bg (G|G)"], expected, equal_nan=True)
    assert np.allclose(phasor["g corr (G|G)"], 0.5 / (1 - expected), equal_nan=True)
    # the background photons it takes out are the ones the bursts collected
    taken = np.sum(expected * c["Number of Photons (G|G)"])
    assert taken == pytest.approx(np.sum(BG["G|G"] * simulated["duration"]), rel=0.02)


def test_the_replaced_definitions_miss_the_truth(two_colour):
    """What ndX computed before: rates minus a placeholder background (``Bg`` 1.2 kHz,
    ``Br`` 0.6 kHz), and -- even with the true rates -- ratios of per-detector count rates,
    each divided by its own detector's photon span. Medians of E, truth 0.30: placeholders
    0.32, true rates 0.306, the shipped equations 0.300."""
    c = two_colour["columns"]
    old = [
        {"Sg": "'G|G Count Rate (KHz)'"}, {"Sr": "'R|G Count Rate (KHz)'"},
        {"Fg": "'Sg' - 'Bg'"}, {"Fr": "'Sr' - 'Br' - 'alpha' * 'Sg'"},
        {"FRET efficiency": "(1.+ ('Fg' / 'Fr') / 'gG/gR' * 'PhiA' / 'PhiD')**(-1.0)"},
    ]

    def median(out):
        e = out["FRET efficiency"]
        return float(np.nanmedian(e[np.isfinite(e)]))

    placeholder = _compute(c, old, _constants() | {"Bg": 1.2, "Br": 0.6})
    rates = _compute(c, old, _constants() | {"Bg": BG["G|G"], "Br": BG["R|G"]})
    assert abs(median(placeholder) - E_TRUE) > 0.015
    assert abs(median(rates) - E_TRUE) > 0.004
    assert abs(median(two_colour["out"]) - E_TRUE) < 0.002


def test_a_detectors_own_span_is_not_the_burst_duration(simulated):
    """``Duration (<det>) (ms)`` is the span of that detector's photons (0 for one, -1 for
    none): background times it misses the background of the burst."""
    c = simulated["columns"]
    span = [{"Fr": "'Number of Photons (R|G)' - 'Bg_R|G' * 'Duration (R|G) (ms)'"
                   " - 'alpha' * ('Number of Photons (G|G)' - 'Bg_G|G' * 'Duration (G|G) (ms)')"}]
    out = _compute(c, span, _constants())
    assert np.mean(out["Fr"]) > 1.05 * np.mean(simulated["a"])


def test_no_retired_background_names_in_the_shipped_settings():
    import json

    text = (SHIPPED / "mfd.equations.yaml").read_text(encoding="utf-8")
    constants = json.loads((SHIPPED / "mfd.constants.json").read_text(encoding="utf-8"))
    for retired in ("'Bg'", "'Br'", "'By'", "'B_G|G'", "'B_R|G'", "'B_R|R'", "n_bg", "g_bg",
                    "s_bg"):
        assert retired not in text
        assert retired.strip("'") not in constants
    assert {"Bg_G|G", "Bg_R|G", "Bg_R|R"} <= set(constants)
