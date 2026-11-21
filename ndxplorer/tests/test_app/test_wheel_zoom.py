"""Test wheel zoom on 2D map and 1D marginals."""

import pathlib
import numpy as np
import pytest
from ndxplorer.app.frame import NdxApp
from emtk.pil_painter import PilPainter

REPO = pathlib.Path(__file__).resolve().parents[3]
MFD = REPO / "tests" / "mfd" / "burstwise_All 0.1500#30"
SIZE = (1400, 900)


def draw(app, size=SIZE):
    painter = PilPainter(*size)
    app.draw(painter, 0.0, 0.0, float(size[0]), float(size[1]))
    return painter.frame


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    a = NdxApp()
    assert a.open_path(str(MFD)), a.model.error
    draw(a)
    yield a
    a.close()


def test_wheel_zoom_on_map(app):
    model = app.model
    draw(app)

    orig_x_range = (model.x.lo, model.x.hi)
    orig_y_range = (model.y.lo, model.y.hi)

    map_rect = app.plots.rects.get("map")
    assert map_rect is not None
    mx = map_rect[0] + map_rect[2] / 2.0
    my = map_rect[1] + map_rect[3] / 2.0

    # Simulate wheel zoom in (positive steps)
    app.pointer_move(mx, my)
    app.wheel(mx, my, 1.0)
    draw(app)

    # The zoomed range should be smaller than original
    new_x_span = model.x.hi - model.x.lo
    orig_x_span = orig_x_range[1] - orig_x_range[0]
    assert new_x_span < orig_x_span
