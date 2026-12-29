"""FRET > Phasor reference from IRF…: the constants of the corrected phasor from TTTR files."""

from __future__ import annotations

import os
import pathlib

import numpy as np
import pytest

DATA = pathlib.Path(os.environ.get("TTTRLIB_DATA", pathlib.Path.home() / "dev/tttr-data"))
DATA = DATA / "imaging/pq/ht3"
MIRROR, CLSM = DATA / "crn_clv_mirror.ht3", DATA / "pq_ht3_clsm.ht3"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NDXPLORER_SETTINGS_DIR", str(tmp_path))
    from ndxplorer.app.frame import NdxApp
    from ndxplorer.core.data_source import DataSource

    a = NdxApp(features=["accurate_fret", "phasor_reference", "overlays"])
    y, x = np.indices((256, 256))
    # the median pixel phasor of the image test table (made from pq_ht3_clsm)
    g, s = np.full(x.size, 0.69), np.full(x.size, 0.47)
    a.model.set_source(DataSource.from_columns({
        "x pixel": x.ravel().astype(float), "y pixel": y.ravel().astype(float),
        "Frame": np.zeros(x.size), "g (G|G)": g, "s (G|G)": s,
        "Number of Photons (G|G)": np.full(x.size, 5.0)}))
    _frame(a)
    yield a
    a.close()


def _frame(app):
    from emtk.testing import RecordingPainter

    app.draw(RecordingPainter(), 0.0, 0.0, 1400.0, 900.0)


def feature(app):
    return next(f for f in app.features if f.name == "phasor_reference")


def test_the_fret_menu_has_the_entry(app):
    from ndxplorer.app.menus import iter_entries, merged_menus

    extra = [row for f in app.features for row in f.menu_entries()]
    rows = [(path, e["action"]) for path, e in iter_entries(merged_menus(extra))]
    assert (("FRET",), "phasor_reference") in rows
    assert feature(app).available("phasor_reference")


@pytest.mark.skipif(not (MIRROR.exists() and CLSM.exists()), reason="tttr-data not here")
def test_compute_and_apply_move_the_green_phasor_inside_the_circle(app):
    f = feature(app)
    f.write_constants({"f_rep": 32.0})   # the clsm data: 32 MHz
    dialog = f.open_dialog()
    f._file_answers = [str(MIRROR)]
    dialog.choose_irf()
    _frame(app)
    dialog.compute()
    # the IRF only: a pixel table has no burst duration, so no background rate x duration
    assert set(dialog.values) == {"g_irf (G|G)", "s_irf (G|G)"}, dialog.notes
    dialog.apply()
    _frame(app)
    source = app.model.source
    g = np.asarray(source.column_values("g corr (G|G)"), dtype=float)
    s = np.asarray(source.column_values("s corr (G|G)"), dtype=float)
    assert (0.69 - 0.5) ** 2 + 0.47 ** 2 > 0.25         # the raw phasor: outside
    assert np.all((g - 0.5) ** 2 + s ** 2 < 0.25)       # corrected: inside
    assert dialog.done and f.window is None


def test_the_dialog_shows_every_result_and_leaves_the_map_clear(app):
    """Only the first constant was shown, and the map to compare with was washed out and blurred."""
    from emtk.testing import RecordingPainter

    dialog = feature(app).open_dialog()
    dialog.values = {"g_irf (G|G)": 0.981028, "s_irf (G|G)": 0.180911}
    dialog.notes = ["IRF (G|G): 1200 photons, 3.6 % flat background removed"]
    painter = RecordingPainter()
    for _ in range(3):
        painter = RecordingPainter()
        app.draw(painter, 0.0, 0.0, 1400.0, 900.0)
    drawn = " ".join(t[5] for t in painter.texts)
    assert "g_irf (G|G) = 0.981028" in drawn and "s_irf (G|G) = 0.180911" in drawn
    assert "1200 photons" in drawn
    assert not dialog.window.modal and not dialog.modal
    x, y, w, h = dialog.window.box
    close = next(t for t in painter.texts if t[5] == "Close")
    assert y < close[1] < y + h - 10  # the longer text pushes no button out of the window
