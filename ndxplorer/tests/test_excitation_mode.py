"""PIE defaults follow recorded excitation windows, not feature-name guesses."""

from ndxplorer.app.default_view import choose_axes
from ndxplorer.core.excitation_mode import equations_for_mode, excitation_mode


def _provenance(setup):
    return {"artifacts": {1: {"operation_type": "burst_selection", "settings": {
        "channel_settings": setup}}}}


def test_recorded_excitation_windows_choose_the_matching_axes():
    pie = _provenance({"windows": {"prompt": [10, 100], "delayed": [100, 200]},
                       "detectors": {"G|G": {}, "R|G": {}, "R|R": {}}})
    single = _provenance({"windows": {}, "detectors": {"G|G": {}, "R|G": {}}})
    assert excitation_mode(pie) == "pie"
    assert excitation_mode(single) == "single"
    assert excitation_mode({}) is None
    names = ["Proximity ratio(PIE)", "Stoichiometry (PIE)", "Proximity ratio", "Tau (G|G)"]
    assert (choose_axes(names, {}, excitation_mode="pie")["x"],
            choose_axes(names, {}, excitation_mode="pie")["y"]) == tuple(names[:2])
    assert (choose_axes(names, {}, excitation_mode="single")["x"],
            choose_axes(names, {}, excitation_mode="single")["y"]) == tuple(names[2:])


def test_recorded_macrotime_alternation_is_not_mistaken_for_pie():
    setup = {"windows": {"prompt": [10, 100], "delayed": [100, 200]},
             "detectors": {"G|G": {}, "R|G": {}, "R|R": {}}}
    recorded = _provenance(setup)
    recorded["artifacts"][1]["settings"]["alex_phase"] = {
        "period_s": 1e-4, "windows_s": {"prompt": [0, 4e-5], "delayed": [5e-5, 9e-5]}}
    assert excitation_mode(recorded) == "alex"
    names = ["Proximity ratio(ALEX)", "Stoichiometry (ALEX)", "Proximity ratio(PIE)"]
    chosen = choose_axes(names, {}, excitation_mode="alex")
    assert (chosen["x"], chosen["y"]) == tuple(names[:2])
    recorded["artifacts"][1]["settings"]["alex_phase"] = {"period_s": 1e-4}
    assert excitation_mode(recorded) is None


def test_incompatible_equations_are_not_computed_but_unknown_mode_keeps_them():
    equations = [{"Proximity ratio": "1"}, {"Proximity ratio(PIE)": "2"}, {"custom": "3"},
                 {"PIE dependent": "'Proximity ratio(PIE)' * 2"}]
    assert equations_for_mode(equations, "single") == [equations[0], equations[2]]
    assert equations_for_mode(equations, "pie") == equations[1:]
    assert equations_for_mode(equations, None) == equations


def test_alex_mode_keeps_alex_and_excludes_pie_definitions():
    equations = [{"Proximity ratio(PIE)": "1"}, {"Proximity ratio(ALEX)": "2"},
                 {"dependent(ALEX)": "'Proximity ratio(ALEX)' * 2"}]
    assert equations_for_mode(equations, "alex") == equations[1:]


def test_user_saved_mode_specific_axes_are_kept():
    names = ["Proximity ratio(PIE)", "Stoichiometry (PIE)", "Tau (G|G)"]
    settings = {"default_axes": {"x": "Tau (G|G)", "y": "Stoichiometry (PIE)"},
                "default_axes_bursts_pie": {"x": "Stoichiometry (PIE)", "y": "Tau (G|G)"}}
    chosen = choose_axes(names, settings, excitation_mode="pie")
    assert (chosen["x"], chosen["y"]) == ("Stoichiometry (PIE)", "Tau (G|G)")


def test_loading_single_excitation_does_not_create_pie_equations():
    import numpy as np
    from ndxplorer.app.model import ExplorerModel
    from ndxplorer.core.data_source import DataSource

    source = DataSource.from_columns({"a": np.array([1., 2.]), "b": np.array([2., 4.])})
    source.provenance = _provenance({"windows": {}, "detectors": {"G|G": {}, "R|G": {}}})
    model = ExplorerModel()
    model.manager.equations = [{"cw": "'a' / 'b'"}, {"ratio(PIE)": "'a' / 'b'"}]
    model.set_source(source)
    assert "cw" in model.parameter_names and "ratio(PIE)" not in model.parameter_names
    assert len(model.manager.equations) == 2  # the user's definitions remain editable


def test_shipped_pie_formula_uses_channel_counts_and_duration_background():
    import numpy as np
    import yaml
    from ndxplorer.app.model import ExplorerModel
    from ndxplorer.core.data_source import DataSource
    from ndxplorer.settings.defaults import SHIPPED_DIR

    source = DataSource.from_columns({
        "Number of Photons (G|G)": np.array([100., 200.]),
        "Number of Photons (R|G)": np.array([50., 80.]),
        "Number of Photons (R|R)": np.array([25., 30.]),
        "Duration (ms)": np.array([2., 3.]),
    })
    source.provenance = _provenance({"windows": {"prompt": [10, 100], "delayed": [100, 200]},
                                     "detectors": {"G|G": {}, "R|G": {}, "R|R": {}}})
    model = ExplorerModel()
    model.manager.equations = yaml.safe_load((SHIPPED_DIR / "mfd.equations.yaml").read_text())
    model.manager.constants.update({"Bg_G|G": 2., "Bg_R|G": 1., "Bg_R|R": 0.5,
                                    "alpha": 0.1, "beta": 0.2})
    model.set_source(source)
    np.testing.assert_allclose(model.source.column_values("Fg"), [48., 64.66666667])
    np.testing.assert_allclose(model.source.column_values("Fy"), [12., 9.5])
    assert "Stoichiometry" in model.parameter_names
