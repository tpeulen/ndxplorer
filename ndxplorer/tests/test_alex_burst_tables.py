"""ALEX burst tables (``F_Dexc_Dem`` ...) under ndX's names: what is missing stays missing."""
from __future__ import annotations

import pathlib

import numpy as np
import pytest
import yaml

from ndxplorer.io import reader
from ndxplorer.core.data_source import DataSource

SETTINGS = pathlib.Path(reader.__file__).parents[1] / "settings"
N = 200


def _write(path, **columns):
    names = list(columns)
    rows = np.column_stack([columns[n] for n in names])
    path.write_text("\n".join([",".join(names)] + [",".join(f"{v:.9g}" for v in r) for r in rows])
                    + "\n")
    return DataSource(reader.read_csv_file(str(path)))


@pytest.fixture
def bursts():
    rng = np.random.default_rng(3)
    ms = rng.uniform(1.0, 9.0, N)
    start = np.cumsum(rng.uniform(0.05, 0.2, N))
    return {"F_Dexc_Dem": rng.poisson(40, N).astype(float),
            "F_Dexc_Aem": rng.poisson(30, N).astype(float),
            "F_Aexc_Aem": rng.poisson(50, N).astype(float),
            "ms": ms, "BurstStart": start, "BurstEnd": start + ms * 1e-3}


def _pick(bursts, *names):
    return {n: bursts[n] for n in names}


@pytest.mark.parametrize("unit", [1e-3, 1.0], ids=["s", "ms"])
@pytest.mark.parametrize("times", [True, False], ids=["BurstStart", "Tau only"])
def test_the_duration_is_the_bursts_in_either_unit(tmp_path, bursts, unit, times):
    columns = _pick(bursts, "F_Dexc_Dem", "F_Dexc_Aem", "F_Aexc_Aem",
                    *(("BurstStart", "BurstEnd") if times else ()))
    source = _write(tmp_path / "a_alex.csv", **columns, Tau=bursts["ms"] * unit)
    np.testing.assert_allclose(source.column_values("Duration (ms)"), bursts["ms"], rtol=1e-6)
    np.testing.assert_allclose(source.column_values("G|G Count Rate (KHz)"),
                               bursts["F_Dexc_Dem"] / bursts["ms"], rtol=1e-6)


def test_without_acceptor_excitation_there_is_no_stoichiometry(tmp_path, bursts):
    source = _write(tmp_path / "a_alex.csv", **_pick(bursts, "F_Dexc_Dem", "F_Dexc_Aem"),
                    Tau=bursts["ms"])
    assert not source.has_column("Number of Photons (R|R)")
    equations = yaml.safe_load((SETTINGS / "mfd.equations.yaml").read_text(encoding="utf-8"))
    source.compute_columns(constants={"Bg_G|G": 0.0, "Bg_R|G": 0.0, "Bg_R|R": 0.0, "alpha": 0.0,
                                      "beta": 0.0, "gG/gR": 1.0, "r": 1.0, "PhiA": 1.0, "PhiD": 1.0,
                                      "forster_radius": 52.0, "tauD0": 4.0}, equations=equations)
    assert not source.has_column("Stoichiometry")  # it was 1 for every burst
    np.testing.assert_allclose(
        source.column_values("FRET efficiency"),
        bursts["F_Dexc_Aem"] / (bursts["F_Dexc_Aem"] + bursts["F_Dexc_Dem"]), rtol=1e-6)


def test_without_a_duration_there_are_no_rates(tmp_path, bursts):
    """They were photons per 1000 ms, a duration nobody measured."""
    source = _write(tmp_path / "a_alex.csv",
                    **_pick(bursts, "F_Dexc_Dem", "F_Dexc_Aem", "F_Aexc_Aem"))
    assert not source.has_column("Duration (ms)")
    assert not source.has_column("G|G Count Rate (KHz)")
    np.testing.assert_array_equal(source.column_values("Number of Photons (R|R)"),
                                  bursts["F_Aexc_Aem"])
