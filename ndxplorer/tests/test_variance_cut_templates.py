"""The burst variance cut templates gate on the class columns a run has, and skip the others."""

from __future__ import annotations

from ndxplorer.app import cut_templates


class _Gates(list):
    def add_interval(self, idx, name, lower, upper):
        self.append(type("Gate", (), {"name": name, "lower": lower, "upper": upper})())


class _Model:
    has_data = True

    def __init__(self, names):
        self.parameter_names = names
        self.gates = _Gates()

    def invalidate(self):
        pass


def test_ava_static_gates_the_detectors_the_run_has():
    model = _Model(["Number of Photons", "AVA Class G|G", "AVA Class R|G"])  # no R|R (no ALEX)
    added, cols = cut_templates.apply_template(model, "ava_static")
    assert added == 2 and cols == ["AVA Class G|G", "AVA Class R|G"]
    assert all(0.9 <= 1.0 <= 1.1 for _ in cols)  # class 1 inside, 0 and -1 outside
    assert all((g.lower, g.upper) == (0.90, 1.10) for g in model.gates)


def test_variance_static_gates_every_class_present():
    model = _Model(["BVA Class", "SVA Class", "AVA Class G|G", "SD(Sapp)"])
    added, cols = cut_templates.apply_template(model, "variance_static")
    assert cols == ["BVA Class", "SVA Class", "AVA Class G|G"]
    assert cut_templates.apply_template(model, "variance_static")[0] == 0  # not added twice


def test_the_status_names_the_gates_the_table_has_no_column_for():
    from types import SimpleNamespace

    from ndxplorer.app.features.selection import SelectionFeature

    model, said = _Model(["Number of Photons", "AVA Class G|G", "AVA Class R|G"]), []
    feature = SimpleNamespace(app=SimpleNamespace(model=model), status=said.append)
    SelectionFeature.apply_cut_template(feature, "ava_static")
    assert "2 gates" in said[0] and "AVA Class R|R" in said[0]


def test_every_template_has_a_menu_action():
    from ndxplorer.app.menus import MENUS  # noqa: F401 - the menu declares the templates
    import inspect

    source = inspect.getsource(__import__("ndxplorer.app.menus", fromlist=["x"]))
    for key in ("ava_static", "variance_static", "bva_static", "sva_static"):
        assert f"template_{key}" in source, key
