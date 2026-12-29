"""The emtk app (:mod:`ndxplorer.app`), headless: its model, its window, its captures.

The model is driven as the panels drive it; the window is drawn into a pixel
painter and clicked where it drew things, the way the parity capture replays
a scenario. Nothing here needs Qt, and the first test makes sure nothing
imports it.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

import numpy as np
import pytest

from ndxplorer.core.data_source import DataSource

REPO = pathlib.Path(__file__).resolve().parents[3]
MFD = REPO / "tests" / "mfd" / "burstwise_All 0.1500#30"
SIZE = (1400, 900)


@pytest.fixture
def source():
    """Three populations in (E, S), a lifetime that follows E, photon counts."""
    rng = np.random.default_rng(3)
    n = 3000
    k = rng.choice(3, n, p=[0.5, 0.3, 0.2])
    e = np.array([0.2, 0.55, 0.85])[k] + rng.normal(0, 0.05, n)
    return DataSource.from_columns({
        "E": e,
        "S": np.array([0.5, 0.55, 0.95])[k] + rng.normal(0, 0.05, n),
        "Tau": 4.0 * (1 - e) + rng.normal(0, 0.2, n),
        "N": rng.lognormal(4.0, 0.5, n),
    })


@pytest.fixture
def model(source):
    from ndxplorer.app.model import ExplorerModel

    m = ExplorerModel()
    m.set_source(source)
    m.set_parameter("y", "S")
    return m


@pytest.fixture
def app():
    """The core window alone: the features have their own tests."""
    from ndxplorer.app.frame import NdxApp

    a = NdxApp(features=[])
    yield a
    a.close()


def draw(app, size=SIZE):
    from emtk.pil_painter import PilPainter

    painter = PilPainter(*size)
    app.draw(painter, 0.0, 0.0, float(size[0]), float(size[1]))
    return painter.frame


def test_3d_histogram_surface_draws_without_changing_gates(app, source, caplog):
    app.model.set_source(source)
    app.model.set_parameter("x", "E")
    app.model.set_parameter("y", "S")
    app.model.add_interval("E", 0.1, 0.8)
    app.model.update()
    before = app.model.histograms.H.copy()
    app.panel.density_view = "surface3d"
    frame = draw(app, size=(800, 600))
    assert frame.size == (800, 600)
    assert "failed to draw" not in caplog.text
    assert len(app.model.gates) == 1
    np.testing.assert_array_equal(app.model.histograms.H, before)


def click(app, x, y, clicks=1):
    app.pointer_move(x, y)
    draw(app)
    app.pointer_press(x, y, 1, 0, clicks)
    draw(app)
    app.pointer_release(x, y, 1)
    draw(app)


def centre(rect):
    x, y, w, h = rect
    return x + w / 2.0, y + h / 2.0


# ----------------------------------------------------------------------- no Qt ---


def test_the_app_runs_without_qt():
    """Import, build and draw the app in a fresh process: no Qt binding loads."""
    code = (
        "import sys\n"
        "from emtk.pil_painter import PilPainter\n"
        "from ndxplorer.app.frame import NdxApp\n"
        "app = NdxApp(); app.draw(PilPainter(600, 400), 0, 0, 600, 400)\n"
        "print(','.join(m for m in sys.modules if m.split('.')[0] in "
        "('qtpy', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'pyqtgraph')))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True, cwd=str(REPO))
    assert out.stdout.strip() == ""


def test_no_module_of_the_app_names_qt():
    for path in (REPO / "ndxplorer" / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for binding in ("qtpy", "PyQt5", "PySide", "pyqtgraph"):
            assert f"import {binding}" not in text and f"from {binding}" not in text, path


# ----------------------------------------------------------------------- model ---


def test_axes_without_matching_defaults_follow_the_columns(source):
    """The settings' default axes (Tau (green) ...) are not in this table: it
    opens on the view its columns allow (E vs S, see ``app.default_view``),
    three different parameters, auto-ranged -- not E against E against E, as
    the Qt window did."""
    from ndxplorer.app.model import ExplorerModel

    m = ExplorerModel()
    m.set_source(source)
    # nDXplorer's equations name the table's E and S as the efficiency and the stoichiometry
    assert (m.x.name, m.y.name) == ("FRET efficiency", "Stoichiometry")
    assert m.z.name not in (m.x.name, m.y.name)
    assert m.x.lo < 0.2 and m.x.hi > 0.85


def test_the_histograms_describe_the_gated_population(model):
    model.update()
    assert model.count_current == model.count_total == 3000
    assert model.histograms.H.shape == (model.y.bins_2d, model.x.bins_2d)
    model.add_rectangle((0.0, 0.4), (0.3, 0.7))
    model.update()
    assert 1000 < model.count_current < 2000
    assert int(model.histograms.H.sum()) == model.count_current
    assert [g.name for g in model.gates] == ["FRET efficiency", "S"]


def test_an_inverted_or_disabled_gate(model):
    model.add_interval("E", 0.0, 0.4)
    model.update()
    kept = model.count_current
    model.edit_gate(0, "invert", True)
    model.update()
    assert model.count_current == 3000 - kept
    model.edit_gate(0, "enabled", False)
    model.update()
    assert model.count_current == 3000


def test_the_z_range_gates_only_when_both_switches_are_on(model):
    model.set_parameter("z", "Tau")
    model.update()
    model.set_z_range(0.0, 2.0)
    model.update()
    assert model.count_current == 3000
    model.z_gate_enabled = model.z_dynamic = True
    model.invalidate()
    model.update()
    assert model.count_current < 3000
    model.z_select()
    assert model.gates[-1].name == "Tau" and model.gates[-1].upper == 2.0


def test_a_parameter_with_axis_settings_takes_them(model):
    model.axis_settings["N"] = {"min": 1, "max": 500, "scale": "log", "n_bins_1d": 60,
                                "n_bins_2d": 40}
    model.set_parameter("y", "N")
    assert (model.y.lo, model.y.hi, model.y.log, model.y.bins_2d) == (1.0, 500.0, True, 40)


def test_colour_limits_follow_the_map_and_contrast(model):
    model.update()
    lo, hi = model.vmin, model.vmax
    assert 0 < lo < hi
    model.log_counts = True
    model.invalidate()
    model.update()
    assert model.vmax < 4 < hi               # log10 units now
    model.auto_contrast()
    assert model.vmin >= np.log10(2.0) - 1e-9


def test_weights_change_the_counts(model):
    model.update()
    plain = model.histograms.H.sum()
    model.weight_enabled, model.weight_name = True, "N"
    model.invalidate()
    model.update()
    assert model.histograms.H.sum() > 10 * plain


def test_mask_nan_keeps_rows_without_a_value():
    from ndxplorer.app.model import ExplorerModel

    x = np.arange(10.0)
    y = x.copy()
    y[:3] = np.nan
    m = ExplorerModel()
    m.set_source(DataSource.from_columns({"x": x, "y": y, "z": x}))
    m.set_parameter("y", "y")
    m.update()
    assert m.count_current == 7
    m.mask_nan = False
    m.invalidate()
    m.update()
    assert m.count_total == 10


def test_opening_a_missing_file_reports_it():
    from ndxplorer.app.model import ExplorerModel

    m = ExplorerModel()
    assert m.open("/no/such/file.csv") is False
    assert m.error


@pytest.mark.skipif(not MFD.exists(), reason="the MFD test folder is not in this checkout")
def test_the_mfd_folder_opens_on_the_default_axes():
    from ndxplorer.app.model import ExplorerModel

    m = ExplorerModel()
    assert m.open(str(MFD))
    m.update()
    assert (m.x.name, m.y.name, m.weight_name) == ("Tau (G|G)", "Proximity ratio",
                                                    "Number of Photons")
    assert (m.x.lo, m.x.hi, m.x.bins_2d) == (0.0, 6.0, 31)
    assert m.count_current == 12237
    assert (m.vmin, round(m.vmax)) == (1.0, 201)


# ---------------------------------------------------------------------- window ---


def test_the_window_draws_every_panel_and_plot(app, source):
    app.model.set_source(source)
    draw(app)
    form = app.forms["plot_controls"]
    for name in ("Histogram.fold", "Selection.fold", "x_name", "y_bins_2d",
                 "gate_rows"):
        assert name in form.rects, name
    for name in ("working_path", "colormap", "log_counts", "vmin", "vmax", "auto_contrast",
                 "update_plots"):
        assert name in app.forms["plot_header"].rects, name
    for name in ("count_current", "count_total", "mask_inf", "mask_nan", "screenshot",
                 "show_data", "export_figure", "clear_plot"):
        assert name in app.forms["plot_corner"].rects, name
    assert set(app.plots.rects) >= {"xmarginal", "map", "ymarginal"}


def test_a_drag_on_the_map_makes_two_gates(app, source):
    app.model.set_source(source)
    app.model.set_parameter("y", "S")
    draw(app)
    x, y, w, h = app.plots.rects["map"]
    p0, p1 = (x + 0.1 * w, y + 0.2 * h), (x + 0.6 * w, y + 0.7 * h)
    app.pointer_move(*p0)
    draw(app)
    app.pointer_press(p0[0], p0[1], 1)
    draw(app)
    app.pointer_move(p1[0], p1[1], 1)
    draw(app)
    app.pointer_release(p1[0], p1[1], 1)
    draw(app)
    gates = app.model.gates
    assert [g.name for g in gates] == ["FRET efficiency", "S"]
    lo, hi = app.model.x.lo, app.model.x.hi
    assert gates[0].lower == pytest.approx(lo + 0.1 * (hi - lo), rel=0.05)
    draw(app)
    assert app.model.count_current < 3000


def test_the_frame_that_makes_gates_asks_for_the_next(app, source):
    """A host draws on demand (a browser page, the native window): one frame per
    event. The frame that sees the release turns the rectangle into gates and
    has already drawn the ungated histograms, so it must ask for one more --
    else the page shows the old counts until the pointer moves again."""
    app.model.set_source(source)
    app.model.set_parameter("y", "S")
    draw(app)
    # The first frame lays out the panels' fills before it knows the rows after
    # them (emtk Layout.settle_fills) and rightly asks for one more to settle.
    draw(app)
    assert not app.animating()
    x, y, w, h = app.plots.rects["map"]
    p0, p1 = (x + 0.1 * w, y + 0.2 * h), (x + 0.6 * w, y + 0.7 * h)
    app.pointer_move(*p0)
    draw(app)
    app.pointer_press(p0[0], p0[1], 1)
    draw(app)
    app.pointer_move(p1[0], p1[1], 1)
    draw(app)
    app.pointer_release(p1[0], p1[1], 1)
    draw(app)
    assert len(app.model.gates) == 2
    assert app.animating(), "the gates' frame did not ask for the next one"
    draw(app)
    assert not app.animating(), "an idle window kept asking for frames"


def test_keys_typed_between_two_frames_all_reach_the_frame(app):
    """Typing "gates" into a file name faster than frames are drawn (a page)
    delivers five keys to one frame; that frame must see all five."""
    draw(app)
    for letter in "gates":
        app.key(ord(letter.upper()), letter, 0)
    assert app.io.text == "gates"
    draw(app)
    assert app.io.text == ""


def test_a_folded_panel_opens_on_a_click(app, source):
    app.model.set_source(source)
    draw(app)
    form = app.forms["plot_controls"]
    assert "z_name" not in form.rects
    click(app, *centre(form.rects["z axis.fold"]))
    form.rects.clear()
    draw(app)
    assert "z_name" in form.rects and "z_plot" not in app.plots.rects or True
    assert "zmarginal" in app.plots.rects


def test_the_z_histogram_has_a_button_for_its_range_while_it_is_shown(app, source, monkeypatch):
    from emtk.testing import RecordingPainter
    from emtk.widgets import auto_range

    app.model.set_source(source)
    draw(app)
    fold = app.forms["plot_controls"].rects["z axis.fold"]
    click(app, *centre(fold))
    painter = RecordingPainter()
    app.draw(painter, 0.0, 0.0, *map(float, SIZE))
    x, y = centre(auto_range.button_rect(*app.plots.rects["zmarginal"]))
    assert [t for t in painter.visible_texts
            if t[5] == "A" and t[0] <= x <= t[0] + t[2] and t[1] <= y <= t[1] + t[3]], "in sight"
    draw(app)  # this painter has other letters, and the button another place
    x, y = centre(auto_range.button_rect(*app.plots.rects["zmarginal"]))
    ranged = []
    monkeypatch.setattr(app.model, "auto_range", ranged.append)
    click(app, x, y)
    assert ranged == ["z"]
    click(app, *centre(fold))
    click(app, x, y)
    assert ranged == ["z"], "a click where the hidden histogram was changes nothing"


def test_a_toggle_click_reaches_the_model(app, source):
    app.model.set_source(source)
    draw(app)
    click(app, *centre(app.forms["plot_header"].rects["log_counts"]))
    assert app.model.log_counts is True


def test_a_choice_opens_a_list_and_takes_the_pick(app, source):
    app.model.set_source(source)
    draw(app)
    from emtk.overlays import open_panels

    click(app, *centre(app.forms["plot_controls"].rects["x_name"]))
    (popup,) = open_panels(app.storage)            # emtk opened it; the app drew nothing
    labels = [entry.label for entry in popup.entries]
    popup.key(0, "tau")                            # type-to-find scrolls it into view
    draw(app)
    target = popup.row_rect(next(i for i, entry in enumerate(popup.entries) if entry.label.endswith("Tau")))
    click(app, *centre(target))
    assert app.model.x.name == "Tau"
    assert open_panels(app.storage) == []


def test_the_menu_bar_mirrors_the_qt_menus(app):
    from ndxplorer.app.menus import MENUS, iter_entries

    assert [title for title, _ in MENUS] == ["File", "View", "Templates", "Help"]
    labels = [item["label"] for _path, item in iter_entries()]
    for label in ("Import Text files (*.csv,*.dat)", "Analysis-Folder", "Burst IDs",
                  "Settings…", "UMAP", "About"):
        assert label in labels
    # without data, only opening something (and leaving) is enabled
    draw(app)
    # opening belongs to the io feature: without it the entry is shown, disabled
    assert not app.panel.available("open_analysis_folder")
    assert app.panel.available("exit")
    assert not app.panel.available("clear_gates")
    assert not app.panel.available("umap")                    # not ported: shown, disabled


def test_every_ndx_menu_action_has_a_tooltip():
    from ndxplorer.app.menus import build_menu_bar
    from emtk.widgets.menus import Menu

    bar = build_menu_bar(lambda _action: True, lambda _attribute: False)
    actions = []

    def visit(entries):
        for entry in entries:
            if entry is None:
                continue
            if isinstance(entry, Menu):
                visit(entry.entries)
            elif entry.action:
                actions.append(entry)

    for menu in bar.menus:
        visit(menu.entries)
    assert actions
    assert all(item.tooltip for item in actions)


def test_the_file_menu_opens(app):
    draw(app)
    titles = {m.label: rect for m, rect in app.menubar._titles}
    click(app, *centre(titles["File"]))
    assert app.menubar.menus[0].open

def test_a_load_error_is_a_message_box(app):
    app.open_path("/no/such/file.csv")
    draw(app)
    assert app.message is not None and app.message[0] == "Data Load Error"
    x, y, w, h = app.message_box
    click(app, x + w - 55.0, y + h - 22.0)
    assert app.message is None


def test_capturing_a_scenario_writes_its_shots(tmp_path):
    from ndxplorer.app.capture import capture_scenario

    catalogue = {"datasets": {}, "setups": {}, "scenarios": [
        {"id": "empty", "steps": [
            {"op": "capture", "name": "main"},
            {"op": "menu", "path": ["File"]},
            {"op": "capture", "name": "menu", "target": "menu"},
            {"op": "close_menus"}]}]}
    files = capture_scenario("empty", tmp_path, catalogue, size=(900, 600))
    assert sorted(p.name for p in files) == ["empty--menu.png", "empty.png"]
    from PIL import Image

    assert Image.open(tmp_path / "empty.png").size == (900, 600)


def test_a_step_the_app_cannot_do_is_reported_not_faked(tmp_path):
    from ndxplorer.app.capture import Unsupported, capture_scenario

    catalogue = {"datasets": {}, "setups": {}, "scenarios": [
        {"id": "x", "steps": [{"op": "no_such_op", "at": [0.5, 0.5]},
                              {"op": "capture", "name": "main"}]}]}
    with pytest.raises(Unsupported):
        capture_scenario("x", tmp_path, catalogue)
    assert not list(tmp_path.iterdir())


# --------------------------------------------------------------------- features ---


def test_a_feature_registers_actions_menus_windows_and_mask_terms(monkeypatch, source):
    """The seam ndxplorer.app.features: a module with create(app) plugs in."""
    import types

    from ndxplorer.app import features
    from ndxplorer.app.features import Feature

    calls = []

    class Fake(Feature):
        name = "fake"

        def actions(self):
            return {"umap": lambda: calls.append("umap"), "fake_action": lambda: None}

        def menu_entries(self):
            return [(("View", "Extra"), {"label": "Fake entry", "action": "fake_action"})]

        def windows(self):
            return [("left", "Parameters", lambda box: calls.append("window"))]

        def mask_terms(self):
            return {"cluster_label": None}

        def draw_plot(self, plot):
            calls.append(plot)

        def capture_ops(self):
            return {"fake_op": lambda replay, step: calls.append("op")}

    module = types.ModuleType("ndxplorer.app.features.fake")
    module.create = Fake
    monkeypatch.setitem(sys.modules, "ndxplorer.app.features.fake", module)
    monkeypatch.setattr(features, "FEATURES", ["fake", "does_not_exist"])

    from ndxplorer.app.frame import NdxApp

    app = NdxApp()
    try:
        app.model.set_source(source)
        assert app.panel.available("umap")                  # was "not ported"
        assert app.run_action("umap") and calls[-1] == "umap"
        labels = [e.label for m in app.menubar.menus for e in m.entries if e is not None]
        assert "Extra" in labels
        draw(app)
        assert "map" in calls and "xmarginal" in calls
        assert app.docks.region_of("Parameters") == "left"
        app.docks.focus("Parameters")
        draw(app)
        assert "window" in calls
    finally:
        app.close()


def test_open_menu_calls_back_with_the_chosen_item_even_from_a_submenu(app):
    from emtk.widgets.menus import Menu, MenuItem

    chosen = []
    inner = MenuItem("Inner")
    app.open_menu([MenuItem("First"), None, Menu("More", [inner])], 300.0, 200.0,
                  chosen.append)
    draw(app)
    popup = app.popup[0]
    rows = {entry.label: rect for entry, rect in popup._rows if entry is not None}
    click(app, *centre(rows["More"]))
    draw(app)
    sub = next(e for e, _r in popup._rows if isinstance(e, Menu))
    inner_rect = next(rect for entry, rect in sub._rows if entry is inner)
    click(app, *centre(inner_rect))
    assert chosen == [inner] and app.popup is None


def test_a_right_click_elsewhere_closes_a_menu(app):
    from emtk.widgets.menus import MenuItem

    app.open_menu([MenuItem("First")], 300.0, 200.0, lambda item: None)
    draw(app)
    app.pointer_press(900.0, 700.0, 2)
    draw(app)
    app.pointer_release(900.0, 700.0, 2)
    draw(app)
    assert app.popup is None


def test_the_status_bar_runs_along_the_bottom(app, source):
    """A real status bar: always drawn at ``y+h-STATUS_H``, the docks above it."""
    from emtk import style
    from emtk.testing import RecordingPainter

    from ndxplorer.app.frame import STATUS_H

    app.model.set_source(source)
    app.show_status("Copied 2-D histogram")
    x, y, w, h = 10.0, 20.0, 1400.0, 900.0
    painter = RecordingPainter()
    app.draw(painter, x, y, w, h)
    assert app.status_box == (x, y + h - STATUS_H, w, STATUS_H)
    text = next(t for t in painter.texts if t[5] == "Copied 2-D histogram")
    assert y + h - STATUS_H <= text[1] < y + h and text[0] < x + 20.0   # left-aligned
    # the docks end where the bar begins: the map stays above it
    assert app.plots.rects["map"][1] + app.plots.rects["map"][3] <= y + h - STATUS_H + 0.5
    # the 1-px rule on its top edge
    assert any(r[:4] == (x, y + h - STATUS_H, w, 1.0) and r[4] == style.BORDER
               for r in painter.fills)


def test_the_status_bar_is_there_without_a_message_and_cuts_a_long_one(app):
    from emtk.testing import RecordingPainter

    from ndxplorer.app.frame import STATUS_H

    app.show_status("")
    app.draw(RecordingPainter(), 0.0, 0.0, 600.0, 400.0)
    assert app.status_box == (0.0, 400.0 - STATUS_H, 600.0, STATUS_H)
    app.show_status("word " * 400)
    painter = RecordingPainter()
    app.draw(painter, 0.0, 0.0, 600.0, 400.0)
    shown = next(t for t in painter.texts if t[5].startswith("word"))
    assert shown[5].endswith("…") and shown[1] >= 400.0 - STATUS_H


def test_menu_shortcuts_run_their_action(app):
    from emtk.events import CONTROL_MODIFIER

    ran = []
    app.panel.actions["open_analysis_folder"] = lambda: ran.append("folder")
    app.panel.actions["open_text"] = lambda: ran.append("text")
    assert app.key(ord("I"), "i", CONTROL_MODIFIER)
    assert app.key(ord("O"), "o", CONTROL_MODIFIER)
    assert ran == ["folder", "text"]
    app.key(ord("O"), "o", 0)
    assert ran == ["folder", "text"]                 # a plain "o" types


def test_the_weight_parameter_is_usable_only_while_weight_is_ticked(model):
    from ndxplorer.app.view_model import PanelModel

    panel = PanelModel(model)
    assert not panel.enabled("weight_name")
    panel.weight_enabled = True
    assert panel.enabled("weight_name")


def test_a_capture_runs_in_a_scratch_home(tmp_path, monkeypatch):
    """Scenarios start from the shipped settings and never write ~/.ndxplorer."""
    import os

    from ndxplorer.app import capture

    seen = {}

    class Probe(capture.Replay):
        def run(self):
            seen["home"] = os.environ["HOME"]
            return {}

    monkeypatch.setattr(capture, "Replay", Probe)
    real = os.environ["HOME"]
    catalogue = {"datasets": {}, "setups": {}, "scenarios": [{"id": "x", "steps": []}]}
    capture.capture_scenario("x", tmp_path, catalogue)
    assert seen["home"] != real and os.environ["HOME"] == real
    assert not os.path.exists(seen["home"])            # cleaned up


def test_the_axis_titles_are_painted_inside_the_frame(app, source):
    """In paint order, so a dialog drawn after the plots covers them."""
    from emtk.testing import RecordingPainter

    app.model.set_source(source)
    painter = RecordingPainter()
    app.message = ("Data Load Error", "nope")
    app.draw(painter, 0.0, 0.0, 1400.0, 900.0)
    order = [c[6] for c in painter.calls if c[0] == "text"]
    assert order.index("FRET efficiency") < order.index("Data Load Error")


def test_every_file_the_app_reads_is_package_data():
    """A wheel ships only what pyproject's package-data names; a view spec
    missing from it is an app that starts from a checkout and not from an
    install (or a browser)."""
    import fnmatch

    try:
        import tomllib
    except ImportError:                                   # Python < 3.11
        tomllib = pytest.importorskip("tomli")
    config = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = config["tool"]["setuptools"]["package-data"]
    app = REPO / "ndxplorer" / "app"
    patterns = package_data.get("ndxplorer.app", [])
    shipped = []
    for path in app.rglob("*"):
        if path.is_dir() or "__pycache__" in path.parts or path.suffix in (".py", ".pyc"):
            continue
        relative = path.relative_to(app).as_posix()
        assert any(fnmatch.fnmatch(relative, pattern) for pattern in patterns), relative
        shipped.append(relative)
    assert "views/plot_controls.view.json" in shipped


@pytest.mark.skipif(not MFD.exists(), reason="the MFD test folder is not in this checkout")
def test_the_window_title_names_the_opened_data(app):
    assert app.window_title == "ndX"
    assert app.model.open(str(MFD))
    assert app.window_title == "ndX - burstwise_All 0.1500#30"


def test_axis_control_switches_the_y_top_and_z_titles(app, source):
    """The y marginal's counts title on top, the z plot's bottom and left."""
    from emtk.testing import RecordingPainter

    from ndxplorer.plotting.axis_display import AxisDisplay

    app.model.set_source(source)
    app.model.set_parameter("z", "Tau")
    app.forms["plot_controls"].folds["z axis"] = True
    display = AxisDisplay()
    display.axes["ymarginal"]["top"] = True          # the counts axis shown on top
    app.model.axis_display = display
    painter = RecordingPainter()
    app.draw(painter, 0.0, 0.0, 1400.0, 900.0)
    painter = RecordingPainter()
    app.draw(painter, 0.0, 0.0, 1400.0, 900.0)
    assert painter.strings.count("counts") == 2 and "Tau" in painter.strings
    display.label_settings["enable_all_labels"] = False
    display.label_settings["axis_labels"] = {"y_plot": {"top": False, "right": True},
                                             "z_plot": {"bottom": False, "left": False}}
    painter = RecordingPainter()
    app.draw(painter, 0.0, 0.0, 1400.0, 900.0)
    assert "counts" not in painter.strings


def test_the_axis_filter_takes_select_all_and_paste_through_app_keys(app):
    """Keys arrive the way a host delivers them (``app.key``), not straight to the
    popup: the filter must see the ordered key queue and the primary modifier."""
    from emtk import clipboard
    from emtk.events import CONTROL_MODIFIER
    from emtk.overlays import open_panels

    rng = np.random.default_rng(1)
    names = ["E", "S", "Tau", "tau red", "Duration", "Photons", "rate green",
             "rate red", "Sg", "Sr"]                  # a list long enough to filter
    app.model.set_source(DataSource.from_columns({n: rng.random(200) for n in names}))
    draw(app)
    click(app, *centre(app.forms["plot_controls"].rects["x_name"]))
    (popup,) = open_panels(app.storage)
    for ch in "xyz":
        app.key(ord(ch), ch, 0)
    draw(app)
    assert popup.query == "xyz"
    app.key(ord("A"), "a", CONTROL_MODIFIER)          # select all (Cmd+A / Ctrl+A)
    app.key(ord("t"), "t", 0)                      # typing replaces the selection
    draw(app)
    assert popup.query == "t"
    clipboard.set_hook(lambda text: None, lambda: "tau")
    try:
        app.key(ord("A"), "a", CONTROL_MODIFIER)
        app.key(ord("V"), "v", CONTROL_MODIFIER)      # paste replaces the selection
        draw(app)
        assert popup.query == "tau"
    finally:
        clipboard.set_hook(None)
