"""Accurate FRET in the emtk app: the FRET menu, the host interface, save and load.

The calibration algorithm is a backend behind
:func:`ndxplorer.analysis.fret_calibration.calibrate` (by default ndX's own,
computed by tttrlib). These tests install a small deterministic backend, so what
is checked is the window's side of the contract: what it hands over, how it
applies the result, the report, and keeping the calibration.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

SIZE = (1400, 900)


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.fixture
def backend():
    """A deterministic backend: records what it was given, returns known numbers."""
    from ndxplorer.analysis import fret_calibration as fc

    seen = {}

    def fake(columns, constants, options, *, container="", progress=None):
        seen.update(columns=columns, constants=constants, options=options,
                    container=container)
        if progress is not None:
            progress(1, 2, "half way")
        green = columns["Number of Photons (green)"]
        red = columns["Number of Photons (red)"]
        return {
            "ok": True,
            "constants": {"gG/gR": 0.9, "alpha": 0.05},
            "before": {k: constants.get(k) for k in ("gG/gR", "alpha")},
            "new_columns": {"FRET efficiency (accurate)": red / (green + red)},
            "factors": {"alpha": 0.05, "beta": 1.1, "gamma": 0.9, "delta": 0.07, "r0": 52.0},
            "uncertainties": {"alpha": 0.001, "beta": 0.01, "gamma": 0.02, "delta": 0.001},
            "populations": [{"label": 0, "n": 100, "E": 0.5, "sigma_E": 0.01, "S": 0.5,
                             "distance": 52.0, "tau_f": 2.0}],
            "held": {"r0": 52.0},
            "determined": {"r0": 52.0},
            "applied_factors": ["alpha", "beta", "gamma", "delta"],
            "background": "fit",
            "background_fitted": {"bg_dd": 1.0},
            "report": "Automatic FRET calibration (test)",
        }

    fc.set_backend(fake)
    yield seen
    fc.set_backend(None)


def _columns(n=400, seed=0):
    rng = np.random.default_rng(seed)
    return {
        "Number of Photons (green)": rng.uniform(20, 200, n),
        "Number of Photons (red)": rng.uniform(20, 200, n),
        "Number of Photons (yellow)": rng.uniform(20, 200, n),
        "Duration (ms)": rng.uniform(0.5, 3.0, n),
    }


@pytest.fixture
def app(home):
    from ndxplorer.app.frame import NdxApp
    from ndxplorer.core.data_source import DataSource

    a = NdxApp(layout_store=None)
    a.model.set_source(DataSource.from_columns(_columns()))
    draw(a, 2)
    yield a
    a.close()


def draw(app, frames: int = 1):
    from emtk.pil_painter import PilPainter

    for _ in range(frames):
        painter = PilPainter(*SIZE)
        app.draw(painter, 0.0, 0.0, float(SIZE[0]), float(SIZE[1]))
    return painter.frame


def feature(app):
    return next(f for f in app.features if f.name == "accurate_fret")


# ------------------------------------------------------------ host interface
def test_burst_columns_and_apply_result_write_into_a_data_source():
    """The contract's window side: numeric columns out; constants and columns in."""
    from ndxplorer.analysis.fret_calibration import apply_result, burst_columns
    from ndxplorer.core.data_source import DataSource

    source = DataSource.from_columns(_columns(50))
    columns = burst_columns(source)
    assert set(columns) >= {"Number of Photons (green)", "Duration (ms)"}
    written = {}
    added = apply_result({"constants": {"alpha": 0.1}, "new_columns": {"E acc": np.ones(50)}},
                         write_constants=written.update, data_source=source)
    assert added == ["E acc"] and written == {"alpha": 0.1}
    assert np.allclose(source.column_values("E acc"), 1.0)


def test_the_default_backend_is_ndxs_own_on_tttrlib(app):
    """No backend installed: ndX's own calibration (tttrlib) is used, and Calibrate is on."""
    from ndxplorer.analysis import fret_calibration as fc
    from ndxplorer.analysis.fret_backend import calibrate_columns

    fc.set_backend(None)
    assert fc.backend() is calibrate_columns
    assert fc.unavailable_reason() == ""


def test_without_a_backend_the_options_say_why_and_calibrate_is_off(app, monkeypatch):
    import sys

    from ndxplorer.analysis import fret_calibration as fc

    fc.set_backend(None)
    # a tttrlib without the calibration: the backend cannot be imported
    monkeypatch.setitem(sys.modules, "ndxplorer.analysis.fret_backend", None)
    assert app.run_action("fret_calibration")
    draw(app)
    dialog = feature(app).window
    assert dialog.unavailable_text() == fc.NO_BACKEND
    assert not dialog.enabled("calibrate")
    assert fc.calibrate({}, {}, fc.CalibrationOptions())["ok"] is False
    fc.set_backend(None)


def test_a_calibration_run_applies_constants_and_columns_and_reports(app, backend):
    f = feature(app)
    f.task_mode = "inline"
    assert app.run_action("fret_calibration")
    draw(app)
    options = f.window
    options.fit_gamma = False            # the form writes the options
    options.press("calibrate")
    draw(app, 2)
    # what the backend got: the table's columns, the window's constants, the options
    assert "Number of Photons (red)" in backend["columns"]
    assert backend["constants"]["gG/gR"] == pytest.approx(
        float(app.model.bundle.constants["gG/gR"]))
    assert backend["options"].factors() == ["alpha", "delta", "beta"]
    # applied
    assert f.constants["gG/gR"] == pytest.approx(0.9)
    assert f.constants["alpha"] == pytest.approx(0.05)
    assert "FRET efficiency (accurate)" in app.model.parameter_names
    # reported
    from ndxplorer.app.features.accurate_fret import ReportWindow

    report = f.window
    assert isinstance(report, ReportWindow)
    assert [r["factor"] for r in report.factor_rows()] == ["α", "β", "γ", "δ", "R₀"]
    assert report.factor_rows()[-1]["written"].startswith("held")
    assert "New columns: FRET efficiency (accurate)" in report.report_text
    assert "Automatic FRET calibration (test)" in report.report_text


def test_a_failed_run_says_why_and_changes_nothing(app, backend):
    from ndxplorer.analysis import fret_calibration as fc

    fc.set_backend(lambda *a, **k: {"ok": False, "error": "no donor-only population"})
    f = feature(app)
    f.task_mode = "inline"
    before = dict(f.constants)
    app.run_action("fret_calibration")
    draw(app)
    f.window.press("calibrate")
    draw(app, 2)
    assert app.message == ("Accurate FRET", "no donor-only population")
    assert f.constants == before


# ---------------------------------------------------------------- save/load
def test_save_and_load_round_trip_through_a_file(app, backend, home):
    """No container: the file route, through the io service, both ways."""
    f = feature(app)
    f.write_constants({"alpha": 0.123, "gG/gR": 0.77})
    path = home / "cal.fretcal.json"
    app.run_action("save_fret_calibration")
    draw(app)
    app.io_service.answer(str(path))
    doc = json.loads(path.read_text())
    assert doc["format"] == "chisurf.fret_calibration"
    assert doc["constants"]["alpha"] == pytest.approx(0.123)

    f.write_constants({"alpha": 0.5})
    app.message = None
    app.run_action("load_fret_calibration")
    draw(app)
    app.io_service.answer([str(path)])
    draw(app)
    question = f.questions[0]
    assert "alpha: 0.5 → 0.123" in question.text
    question.press("yes")
    draw(app)
    assert f.constants["alpha"] == pytest.approx(0.123)


def test_save_and_load_round_trip_through_the_container(app, backend, tmp_path):
    """With a `.pto` behind the bursts, Yes stores into it and Load offers it back."""
    import tttrlib

    container = tmp_path / "measurement.pto"
    handle = tttrlib.PtoFile()
    assert handle.create(str(container), "test") and handle.commit()
    handle.close()
    app.model.source.provenance = {"container_path": str(container)}
    f = feature(app)
    f.write_constants({"alpha": 0.321})
    app.run_action("save_fret_calibration")
    draw(app)
    f.questions[0].press("yes")
    draw(app)
    assert app.message[1].startswith("Stored in")
    from ndxplorer.io.fret_calibration_io import stored_calibrations

    assert stored_calibrations(container=str(container))[-1]["constants"]["alpha"] == \
        pytest.approx(0.321)

    app.message = None
    f.write_constants({"alpha": 0.9})
    app.run_action("load_fret_calibration")
    draw(app)
    assert "1 stored calibration" in f.questions[0].text
    f.questions[0].press("yes")          # the newest stored one
    draw(app)
    f.questions[0].press("yes")          # apply it
    draw(app)
    assert f.constants["alpha"] == pytest.approx(0.321)


# --------------------------------------------------------------------- menus
def test_the_fret_menu_sits_before_help_and_mmfdb_says_why_it_is_off(app):
    from ndxplorer.app.menus import iter_entries, merged_menus

    extra = [e for feat in app.features for e in feat.menu_entries()]
    menus = merged_menus(extra)
    titles = [title for title, _ in menus]
    assert titles[-2:] == ["FRET", "Help"]
    rows = {entry["action"]: (path, entry["label"]) for path, entry in iter_entries(
        [m for m in menus]) if entry}
    assert rows["fret_calibration"][0] == ("FRET",)
    path, label = rows["open_from_mmfdb"]
    assert path == ("File", "Import") and label == "From MMFDB…"
    assert not app.panel.available("open_from_mmfdb")
    assert app.panel.available("fret_calibration")
    entry = next(e for _p, e in iter_entries(menus) if e and e["action"] == "open_from_mmfdb")
    assert "only inside ChiSurf" in entry["description"]


def test_a_host_with_an_mmfdb_client_enables_from_mmfdb(app):
    """ChiSurf's window sets ``app.mmfdb_opener``; the entry then runs it."""
    opened = []
    app.mmfdb_opener = lambda: opened.append(True)
    assert app.panel.available("open_from_mmfdb")
    assert app.run_action("open_from_mmfdb")
    assert opened == [True]
    assert app.message is None


def test_report_text_lists_what_was_written_and_held():
    from ndxplorer.analysis.fret_calibration import report_text

    text = report_text({"report": "R", "constants": {"alpha": 0.2}, "before": {"alpha": 0.1},
                        "held": {"gamma": 1.0}, "determined": {"gamma": 0.9},
                        "background": "none", "injected": ["E"]})
    assert "alpha: 0.1 → 0.2000" in text
    assert "gamma: kept 1.0000 — this measurement would have given 0.9000" in text
    assert "Background: none (set to zero)" in text and "New columns: E" in text


def test_nothing_here_imports_qt():
    import subprocess
    import sys

    code = ("import sys, ndxplorer.app.features.accurate_fret, "
            "ndxplorer.analysis.fret_calibration, ndxplorer.io.fret_calibration_io; "
            "print([m for m in sys.modules if m.startswith(('PyQt', 'qtpy', 'PySide'))])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_opening_a_measurement_restores_its_stored_constants(app, tmp_path):
    """Its newest saved calibration and background are applied, once per value."""
    import tttrlib

    from ndxplorer.io.fret_calibration_io import save_calibration

    container = tmp_path / "measurement.pto"
    handle = tttrlib.PtoFile()
    assert handle.create(str(container), "test") and handle.commit()
    handle.close()
    # the vector as `vectors()` saves it: uncertainties by population
    vector = {"populations": ["FRET 1", "FRET 2"], "values": [0.45, 0.81],
              "uncertainties": {"FRET 1": 0.02, "FRET 2": 0.12}, "column": "Population"}
    save_calibration({"alpha": 0.234, "gG/gR": 0.77}, path=None, embed=True,
                     vectors={"gamma": vector},
                     ndx=type("W", (), {"data_source": type("S", (), {
                         "provenance": {"container_path": str(container)}})()})())
    f = feature(app)
    app.model.source.provenance = {"container_path": str(container)}
    app.data_changed()
    assert f.constants["alpha"] == pytest.approx(0.234)
    assert f.constants["gG/gR"] == pytest.approx(0.77)
    assert f.vectors()["gamma"]["values"] == pytest.approx([0.45, 0.81])
    assert f.vectors()["gamma"]["uncertainties"] == pytest.approx({"FRET 1": 0.02,
                                                                   "FRET 2": 0.12})

    f.write_constants({"alpha": 0.5})            # tuned by hand afterwards
    app.data_changed()
    assert f.constants["alpha"] == pytest.approx(0.5), "an unchanged store was re-applied"


#: A calibration as ndX stored it between 2026-11-21 and 2026-12-25: the four errors are
#: constants of the "Global likelihood" that wrote them.
GLOBAL_LIKELIHOOD = {
    "factors": {"alpha": 0.061, "beta": 1.736, "gamma": 0.829, "delta": 0.034, "r0": 52.0},
    "uncertainties": {"gamma": 0.01, "alpha": 0.005, "beta": 0.02, "delta": 0.005, "tau_d0": 0.02},
    "report": "Automatic FRET calibration\n  gamma  = 0.8290 ± 0.0100\n"
              "  stoichiometry cuts (global likelihood): 0.250 / 0.750"}


def _stored(app, tmp_path):
    """A measurement with that calibration in it, opened in the window."""
    import tttrlib

    from ndxplorer.io.fret_calibration_io import save_calibration

    container = tmp_path / "old.pto"
    handle = tttrlib.PtoFile()
    assert handle.create(str(container), "test") and handle.commit()
    handle.close()
    f = feature(app)
    app.model.source.provenance = {"container_path": str(container)}
    saved = save_calibration({"alpha": 0.061, "r": 0.576}, ndx=f, embed=True,
                             result=GLOBAL_LIKELIHOOD)
    assert saved["ok"] and saved["where"] == "container"
    return f, container


def test_opening_a_measurement_with_a_made_up_calibration_says_so(app, tmp_path):
    f, container = _stored(app, tmp_path)
    before = container.read_bytes()
    said = []
    app.show_status = said.append
    app.data_changed()
    assert f.constants["alpha"] == pytest.approx(0.061)  # restored as it is
    assert "were not computed" in said[-1] and "Calibrate again" in said[-1]
    # and it is the tooltip of the constants that came from it
    assert "were not computed" in app.model.constant_notes["r"]
    assert container.read_bytes() == before


def test_loading_a_made_up_calibration_says_so_before_and_after(app, tmp_path):
    f, container = _stored(app, tmp_path)
    app.run_action("load_fret_calibration")
    draw(app)
    f.questions[0].press("yes")          # the newest stored one
    draw(app)
    assert "were not computed" in f.questions[0].text
    f.questions[0].press("yes")          # apply it
    draw(app)
    window = f.window
    assert "were not computed" in window.header_text()
    assert window.report_text.startswith("! This calibration was made with 'Global likelihood'")
    rows = {row["factor"]: row for row in window.factor_rows()}
    assert rows["β"]["value"] == pytest.approx(1.736) and rows["β"]["error"] is None


def test_the_options_start_with_the_windows_donor_lifetime_and_hdbscan(app):
    f = feature(app)
    f.write_constants({"tauD0": 3.3})
    app.run_action("fret_calibration")
    options = f.window.options
    assert options.donor_lifetime == pytest.approx(3.3)
    assert options.population_method == "hdbscan"


def test_a_measurement_whose_stored_constants_cannot_be_read_says_so(app, tmp_path):
    """The window keeps its own factors then: alpha 0.10 where the calibration found 0.061."""
    f, container = _stored(app, tmp_path)
    container.write_bytes(b"not a container any more")
    said = []
    app.show_status = said.append
    app.data_changed()
    assert "old.pto" in said[-1] and "could not be read" in said[-1]
