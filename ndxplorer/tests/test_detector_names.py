"""Detector names ``emission|excitation`` in ndX (``ndxplorer.core.detector_names``).

Columns say ``Number of Photons (G|G)``; the ``|`` of a detector name is not the
unit separator (``Tau | ns``), and a table written before the names (``Tau (green)``)
still matches what the shipped equations and views ask for.
"""
import numpy as np

from ndxplorer.app.default_view import choose_axes
from ndxplorer.app.model import find_parameter
from ndxplorer.core.data_source import float_column, store_from_columns
from ndxplorer.core.detector_names import canonical, left_of_pipe, spellings, to_names
from ndxplorer.core.equation_graph import compute_values_ast


def test_left_of_pipe_keeps_a_detector_name_whole():
    assert left_of_pipe("Tau | ns") == "Tau"
    assert left_of_pipe("Number of Photons (G|G)") == "Number of Photons (G|G)"
    assert left_of_pipe("S prompt G|G (kHz) | 0-2048") == "S prompt G|G (kHz)"
    assert left_of_pipe("G|G Count Rate (KHz)") == "G|G Count Rate (KHz)"


def test_historic_names_read_as_names():
    assert canonical("green") == "G|G" and canonical("r|g") == "R|G"
    assert spellings("R|R") == ["R|R", "yellow"]
    assert to_names("Number of Photons (green)") == "Number of Photons (G|G)"
    assert to_names("Green Count Rate (KHz)") == "G|G Count Rate (KHz)"
    assert to_names("S delayed yellow (kHz)") == "S_R|R"
    assert to_names("S prompt green (kHz)") == "S_G|G"
    assert to_names("S prompt green (photons)") == "S_G|G (photons)"
    assert to_names("S prompt G|G (photons)") == "S_G|G (photons)"
    assert to_names("Tau (R|G)") == "Tau (R|G)"


def test_equations_tell_the_acceptor_channels_apart():
    """``(R|G)`` and ``(R|R)`` share their left-of-``|`` part; neither may stand in for the other."""
    store = store_from_columns({"Tau (R|G)": np.array([1.0, 2.0])})
    computed = compute_values_ast(store, {}, [{"a": "'Tau (R|R)' * 2."}, {"b": "'Tau (R|G)' * 2."}])
    assert computed == ["b"]


def test_shipped_style_equations_compute_on_a_legacy_table():
    store = store_from_columns({"Green Count Rate (KHz)": np.array([3.0, 4.0]),
                                "Red Count Rate (KHz)": np.array([1.0, 1.0])})
    computed = compute_values_ast(
        store, {}, [{"Sum": "'G|G Count Rate (KHz)' + 'R|G Count Rate (KHz)'"}])
    assert computed == ["Sum"]
    names = [store.column(i).name() for i in range(store.n_columns())]
    np.testing.assert_allclose(float_column(store, names.index("Sum")), [4.0, 5.0])


def test_views_and_lookups_find_a_legacy_table_column():
    names = ["Number of Photons", "Proximity ratio", "Tau (green)", "r Experimental (green)"]
    axes = choose_axes(names, {})
    assert (axes["x"], axes["y"], axes["z"]) == ("Tau (green)", "Proximity ratio",
                                                 "r Experimental (green)")
    assert find_parameter(names, "Tau (G|G)") == "Tau (green)"


def test_current_name_does_not_mangle_window_ranges():
    from ndxplorer.core.detector_names import current_name

    assert current_name("S prompt green (kHz) | 0-2048") == "S prompt G|G (kHz) | 0:2048"
    assert current_name("S prompt G|G (kHz) | 159:809") == "S prompt G|G (kHz) | 159:809"
    assert current_name("S prompt green (photons) | 0-2048") == "S prompt G|G (photons) | 0:2048"

