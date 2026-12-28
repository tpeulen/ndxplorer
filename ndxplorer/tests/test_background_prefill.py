"""``Bg_<detector>``: named after the setup's detectors, filled from what the pipeline stored.

The Burst Analysis pipeline stores a run's background beside its bursts, per
detector (``<run>/background``: ``Detector``, ``Rate`` in kHz, ``Source``), a
buffer measurement's rates in the run's calibration report, and the Background
step's inter-photon estimate for the whole measurement (``background``). ndX
takes, per detector, the buffer, else the run's own record, else the
measurement's; the Parameters tooltip says which. The containers here are
written with tttrlib alone, as the pipeline writes them.
"""
from __future__ import annotations

import json
import os
import pathlib
import time

import numpy as np
import pytest

RUN = "sliding_window_All 0.1500#60"


def _store(columns: dict):
    import tttrlib

    store = tttrlib.DataStore()
    for name, values in columns.items():
        store.add(name, values if isinstance(values, list) else np.asarray(values))
    return store


@pytest.fixture()
def container(tmp_path):
    """A container with a burst run, as the pipeline writes one."""
    import tttrlib

    path = tmp_path / "m000.pto"
    handle = tttrlib.PtoFile()
    assert handle.create(str(path), "test")
    uid = tttrlib.pto_add_store(handle, "burst_table", f"{RUN}/bi4_bur/m000.bur", _store({
        "First Photon": np.arange(0, 400, 40), "Last Photon": np.arange(30, 430, 40),
        "Duration (ms)": np.full(10, 2.0), "Number of Photons (G|G)": np.full(10, 40.0),
        "Number of Photons (R|G)": np.full(10, 20.0), "Number of Photons (R|R)": np.full(10, 15.0),
    }))
    tttrlib.pto_describe(handle, uid, data_format="dstore", row_grain="burst",
                         operation_type="burst_selection", parameters={"min_photons": 60})
    assert handle.commit()
    handle.close()
    return path


def _add(path, kind, name, columns=None, blob=None):
    import tttrlib

    handle = tttrlib.PtoFile()
    assert handle.open(str(path), True)
    if blob is not None:
        tttrlib.pto_add_blob(handle, kind, "json", name, json.dumps(blob).encode("utf-8"))
    else:
        tttrlib.pto_add_store(handle, kind, name, _store(columns))
    assert handle.commit()
    handle.close()


def _flat(path):
    """The Background step's estimate of the whole measurement (inter-photon times)."""
    _add(path, "background_data", "background",
         {"Detector": ["G|G", "R|G", "R|R"], "Rate": [1.8, 0.7, 0.4]})


def _run_record(path, run=RUN, rates=(1.9, 0.67, 0.39), detectors=("G|G", "R|G", "R|R")):
    _add(path, "background_data", f"{run}/background", {
        "Detector": list(detectors), "Rate": list(rates),
        "Source": ["strict selection"] * len(detectors), "Seconds": [120.0] * len(detectors)})


def test_the_constants_are_named_after_the_detectors():
    from ndxplorer.analysis.fret_background import BACKGROUND_CONSTANTS, background_constant

    assert background_constant("G|G") == "Bg_G|G"
    assert background_constant("A|A") == "Bg_A|A"
    assert background_constant("green") == "Bg_G|G"  # a table written before the names
    assert set(BACKGROUND_CONSTANTS.values()) == {"Bg_G|G", "Bg_R|G", "Bg_R|R"}


def test_the_runs_own_background_wins_over_the_measurements(container):
    from ndxplorer.analysis.fret_background import stored_background, stored_background_constants

    _flat(container)
    _run_record(container)
    found = stored_background(str(container), RUN)
    assert {d: v["rate"] for d, v in found.items()} == pytest.approx(
        {"G|G": 1.9, "R|G": 0.67, "R|R": 0.39})
    assert all(v["source"] == "strict selection" for v in found.values())
    assert "strict selection" in found["G|G"]["note"] and RUN in found["G|G"]["note"]
    assert stored_background_constants(str(container), RUN) == pytest.approx(
        {"Bg_G|G": 1.9, "Bg_R|G": 0.67, "Bg_R|R": 0.39})


def test_another_runs_background_is_not_this_ones(container):
    from ndxplorer.analysis.fret_background import stored_background

    _flat(container)
    _run_record(container, run="other run", rates=(9.0, 9.0, 9.0))
    found = stored_background(str(container), RUN)
    assert {d: v["source"] for d, v in found.items()} == {
        "G|G": "inter-photon times", "R|G": "inter-photon times", "R|R": "inter-photon times"}
    assert found["G|G"]["rate"] == pytest.approx(1.8)


@pytest.mark.parametrize("rates", [(np.nan, np.nan, np.nan), (0.0, 0.644, 0.0)])
def test_a_background_that_was_not_determined_has_no_substitute(container, rates):
    """Molecules in the focus nearly all the time leave no time to count the background in. The
    record says so (one written before 28 December 2026 holds the rates of one photon beside the
    warning); the tail over all photons is several times too high exactly there."""
    import tttrlib

    from ndxplorer.analysis.fret_background import (
        background_sources, measured_background, stored_background, undetermined_background)

    _flat(container)
    assert undetermined_background(str(container), RUN) == ""
    _run_record(container, rates=rates)
    handle = tttrlib.PtoFile()
    assert handle.open(str(container), True)
    uid = handle.find(f"{RUN}/background")
    tttrlib.pto_describe(handle, uid, data_format="dstore", row_grain="channel",
                         operation_type="background_correction",
                         parameters={"warning": "0.1 % of the time is free of bursts"})
    assert handle.commit()
    handle.close()
    assert undetermined_background(str(container), RUN) == "0.1 % of the time is free of bursts"
    assert stored_background(str(container), RUN) == {}
    found = background_sources(str(container), RUN)
    assert found["run"] == {}
    assert found["photons"]["G|G"][0] == pytest.approx(1.8)  # to be chosen, not taken unasked
    counts, used, note = measured_background({"Duration (ms)": np.ones(3)}, str(container), RUN)
    assert (counts, used) == ({}, {}) and "0.1 % of the time" in note
    # a buffer measurement does not depend on the bursts
    _add(container, "calibration_data", f"{RUN}/burst_calibration", blob={
        "buffer": {"files": ["/data/Buffer_1.ptu"], "rates": {"G|G": {"B_kHz": 0.95}}}})
    assert {d: v["rate"] for d, v in stored_background(str(container), RUN).items()} == {"G|G": 0.95}


def test_a_buffer_measurement_wins(container):
    from ndxplorer.analysis.fret_background import stored_background

    _run_record(container)
    _add(container, "calibration_data", f"{RUN}/burst_calibration", blob={
        "buffer": {"files": ["/data/Buffer_1.ptu"],
                   "rates": {"G|G": {"B_kHz": 0.95}, "R|G": {"B_kHz": 0.5}}}})
    found = stored_background(str(container), RUN)
    assert found["G|G"]["rate"] == pytest.approx(0.95) and found["G|G"]["source"] == "buffer"
    assert "Buffer_1.ptu" in found["G|G"]["note"]
    # a detector the buffer has no rate for keeps the run's
    assert found["R|R"]["source"] == "strict selection"


def test_any_detector_of_the_setup(container):
    from ndxplorer.analysis.fret_background import stored_background_constants

    _run_record(container, rates=(2.5,), detectors=("A|A",))
    assert stored_background_constants(str(container), RUN) == {"Bg_A|A": 2.5}


def test_restorable_drops_retired_names_of_an_old_saved_calibration(container):
    from ndxplorer.io import fret_calibration_io as cio

    class _Source:
        provenance = {"container_path": str(container), "run": RUN}

    class _Window:
        data_source = _Source()

    cio.save_calibration({"gG/gR": 0.5, "B_G|G": 9.0, "Bg": 1.2, "n_bg": 0.0}, ndx=_Window())
    _run_record(container)
    stored = cio.restorable(str(container), cio.run_of(_Window()))
    assert stored["saved"] == {"gG/gR": 0.5}
    assert stored["background"] == pytest.approx({"Bg_G|G": 1.9, "Bg_R|G": 0.67, "Bg_R|R": 0.39})
    assert set(stored["notes"]) == set(stored["background"])


def test_opening_the_run_prefills_the_parameters(container, tmp_path, monkeypatch):
    """The window opened on the run holds the run's background and says where it came from."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NDXPLORER_SETTINGS_DIR", str(tmp_path / "ndx"))
    _flat(container)
    _run_record(container)
    from ndxplorer.app.frame import NdxApp

    app = NdxApp(features=["io", "overlays", "accurate_fret"])
    try:
        assert app.open_path(f"{container}/{RUN}"), app.model.error
        from emtk.pil_painter import PilPainter

        for _ in range(4):
            app.draw(PilPainter(1200, 800), 0.0, 0.0, 1200.0, 800.0)
        constants = dict(app.model.manager.constants)
        assert constants["Bg_G|G"] == pytest.approx(1.9)
        assert constants["Bg_R|R"] == pytest.approx(0.39)
        assert not {"Bg", "Br", "By", "B_G|G", "n_bg", "g_bg", "s_bg"} & set(constants)
        assert "strict selection" in app.model.constant_notes["Bg_R|G"]
        panel = next(f.constants for f in app.features if getattr(f, "constants", None)
                     is not None and hasattr(f.constants, "table"))
        row = next(r for r in panel.table.rows() if r["param"] == "Bg_G|G")
        assert "strict selection" in row["note"]
    finally:
        app.close()


# ------------------------------------------------------------- settings folders
def _old_settings(folder: pathlib.Path, written: str = "2026-10-01"):
    """A settings folder seeded before the background became ``Bg_<detector>``."""
    from ndxplorer.settings import defaults

    folder.mkdir(parents=True)
    shipped = defaults.SHIPPED_DIR
    (folder / "mfd.settings.json").write_text((shipped / "mfd.settings.json").read_text())
    (folder / "mfd.constants.json").write_text(json.dumps(
        {"gG/gR": 0.7, "Bg": 1.2, "Br": 0.6, "By": 0.6, "n_bg": 0.0, "g_bg": 0.0, "PhiA": 0.3}))
    (folder / "mfd.equations.yaml").write_text(
        "- Fg: >-\n    'Sg' - 'Bg'\n- Mine: >-\n    'Fg' * 2\n")
    old = time.mktime(time.strptime(written, "%Y-%m-%d"))
    for f in folder.iterdir():
        os.utime(f, (old, old))
    return folder / "mfd.settings.json"


def test_an_old_settings_folder_takes_the_rewritten_equations(tmp_path):
    from ndxplorer.settings.bundle import read_settings

    bundle = read_settings(_old_settings(tmp_path / "s"))
    equations = {next(iter(e)): next(iter(e.values())) for e in bundle.equations}
    assert "'Bg_G|G' * 'Duration (ms)'" in equations["Fg"]
    assert equations["Mine"] == "'Fg' * 2"  # the user's own stays
    names = list(dict.fromkeys(next(iter(e)) for e in bundle.equations))  # "Fg" has alternatives
    assert names[:2] == ["Fg", "Mine"]  # and its order
    assert bundle.constants["gG/gR"] == 0.7  # the user's values stay
    assert not {"Bg", "Br", "By", "n_bg", "g_bg"} & set(bundle.constants)
    assert bundle.constants["Bg_G|G"] == 0.0


def test_a_folder_saved_since_keeps_its_own_definitions(tmp_path):
    from ndxplorer.settings.bundle import read_settings

    path = _old_settings(tmp_path / "s")
    for f in path.parent.iterdir():
        os.utime(f, None)  # saved today... after the rewrite: still replaced the same day
    tomorrow = time.time() + 86400
    for f in path.parent.iterdir():
        os.utime(f, (tomorrow, tomorrow))
    bundle = read_settings(path)
    equations = {next(iter(e)): next(iter(e.values())) for e in bundle.equations}
    # its own formula, with the background under the constant's present name
    assert equations["Fg"] == "'Sg' - 'Bg_G|G'"
