from __future__ import annotations

import math
import pytest

from ndxplorer.core.parameter_registry import (
    PARAMETER_GROUPS,
    ParameterInfo,
    all_groups,
    get_parameter_info,
    group_of_parameter,
    step_of_parameter,
    tooltip_of_parameter,
)
from ndxplorer.core.parameters import Parameter
from ndxplorer.app.parameter_table import ParameterTable, parameter_record
from ndxplorer.app.features.accurate_fret import AccurateFretFeature


def test_parameter_registry_lookup():
    info_gg = get_parameter_info("gG/gR")
    assert info_gg.group == "FRET Corrections"
    assert info_gg.step == 0.05
    assert info_gg.unit == "unitless"
    assert "Relative detection efficiency" in info_gg.description

    info_bg = get_parameter_info("Bg_G|G")
    assert info_bg.group == "Background Rates"
    assert info_bg.unit == "kHz"

    # Dynamic background
    info_dyn_bg = get_parameter_info("Bg_custom_det")
    assert info_dyn_bg.group == "Background Rates"
    assert info_dyn_bg.unit == "kHz"

    # Dynamic IRF phasor
    info_girf = get_parameter_info("g_irf (G|G)")
    assert info_girf.group == "Phasor & IRF"
    assert info_girf.default == 1.0

    # Custom parameter fallback
    info_custom = get_parameter_info("my_custom_factor")
    assert info_custom.group == "Custom Parameters"
    assert info_custom.step == 0.05

    # Tooltip
    tt = tooltip_of_parameter("alpha", custom_note="Calibrated")
    assert "Calibrated" in tt
    assert "α (leakage)" in tt
    assert "FRET Corrections" in tt


def test_parameter_table_grouping():
    p1 = Parameter("alpha", value=0.08)
    p2 = Parameter("Bg_G|G", value=0.15)
    p3 = Parameter("T_K", value=298.15)
    p4 = Parameter("unknown_param", value=1.23)

    params = [p1, p2, p3, p4]
    changed_count = [0]

    def on_changed():
        changed_count[0] += 1

    table = ParameterTable(
        app=None,
        parameters=lambda: params,
        changed=on_changed,
        grouped=True,
    )

    records = table.records()
    # Check that group parents exist
    keys = [r["key"] for r in records]
    assert "group:FRET Corrections" in keys
    assert "group:Background Rates" in keys
    assert "group:Physical Constants" in keys
    assert "group:Custom Parameters" in keys

    # Check child rows
    alpha_row = next(r for r in records if r["key"] == "alpha")
    assert alpha_row["parent"] == "group:FRET Corrections"
    assert "α (leakage)" in alpha_row["note"]

    # Check cell_editable for group row: fixed is editable (toggles all in group), value is not
    group_row = next(r for r in records if r["key"] == "group:FRET Corrections")
    assert not table.cell_editable(group_row, "value")
    assert table.cell_editable(group_row, "fixed")

    # Toggling group row fixed holds/frees all parameters in that group
    table.edit(group_row, "fixed", True)
    assert all(p.fixed for p in params if p.name in ("alpha", "beta", "gamma"))
    rec_after = next(r for r in table.records() if r["key"] == "group:FRET Corrections")
    assert rec_after["fixed"] is True

    table.edit(group_row, "fixed", False)
    assert all(not p.fixed for p in params if p.name in ("alpha", "beta", "gamma"))
    rec_after2 = next(r for r in table.records() if r["key"] == "group:FRET Corrections")
    assert rec_after2["fixed"] is False

    # Individual parameter fixed toggle
    alpha_p = next(p for p in params if p.name == "alpha")
    table.edit(alpha_row, "fixed", True)
    assert alpha_p.fixed is True
    table.edit(alpha_row, "fixed", False)
    assert alpha_p.fixed is False


def test_parameter_table_step():
    p = Parameter("gamma", value=1.0, lb=0.1, ub=5.0, bounds_on=True)
    params = [p]
    changed_count = [0]

    def on_changed():
        changed_count[0] += 1

    table = ParameterTable(
        app=None,
        parameters=lambda: params,
        changed=on_changed,
        grouped=False,
    )

    rec = next(r for r in table.records() if r["key"] == "gamma")

    # Step UP (gamma step is 0.05)
    new_str = table.step(rec, "value", direction=1)
    assert new_str == "1.05"
    assert pytest.approx(float(p.value), 1e-6) == 1.05
    assert changed_count[0] == 1

    # Step DOWN
    new_str = table.step(rec, "value", direction=-1)
    assert new_str == "1"
    assert pytest.approx(float(p.value), 1e-6) == 1.0
    assert changed_count[0] == 2

    # Step with Shift (x10 = 0.5)
    from emtk.events import SHIFT_MODIFIER, ALT_MODIFIER
    new_str = table.step(rec, "value", direction=1, modifiers=SHIFT_MODIFIER)
    assert new_str == "1.5"
    assert pytest.approx(float(p.value), 1e-6) == 1.5

    # Step with Alt (x0.1 = 0.005)
    new_str = table.step(rec, "value", direction=-1, modifiers=ALT_MODIFIER)
    assert new_str == "1.495"
    assert pytest.approx(float(p.value), 1e-6) == 1.495


def test_mangled_detector_regex_fix():
    class DummyModel:
        has_data = True
        parameter_names = [
            "Number of Photons (G|G)",
            "Number of Photons (fit window) (G|G)",
            "Number of Photons (fit window) (R|G)",
            "Number of Photons (R|R)",
        ]

    class DummyApp:
        model = DummyModel()

    feature = object.__new__(AccurateFretFeature)
    feature.app = DummyApp()

    detectors = feature._detectors()
    # Must only extract canonical detectors and NOT "fit window" or "fit window) (G|G"
    assert "fit window" not in detectors
    assert "fit window) (G|G" not in detectors
    assert set(detectors) == {"G|G", "R|G", "R|R"}
