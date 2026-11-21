import numpy as np

from ndxplorer.plotting.hexbin import hexbin_raster


def test_hexbin_keeps_finite_in_range_points_and_weights():
    x = [0., 0.5, 0.5, 1., -0.1, np.nan]
    y = [0., 0.5, 0.5, 1., 0.5, 0.5]
    image, cells = hexbin_raster(x, y, 8, 8)
    assert cells.sum() == 4
    assert cells.max() == 2
    assert image.shape == (64, 64)
    _, weighted = hexbin_raster(x, y, 8, 8, weights=[1., 2., 3., 4., 10., 10.])
    assert weighted.sum() == 10
    assert weighted.max() == 5


def test_hexbin_obeys_gates_without_changing_histogram():
    from ndxplorer.app.model import ExplorerModel
    from ndxplorer.app.view_model import PanelModel
    from ndxplorer.core.data_source import DataSource

    model = ExplorerModel()
    model.set_source(DataSource.from_columns({"x": np.arange(10.), "y": np.arange(10.)}))
    model.set_parameter("x", "x")
    model.set_parameter("y", "y")
    model.add_interval("x", 2, 5)
    model.update()
    before = model.histograms.H.copy()
    PanelModel(model).density_view = "hexbin"
    raster = model.map_counts()
    assert raster.max() > 0
    np.testing.assert_array_equal(model.histograms.H, before)
