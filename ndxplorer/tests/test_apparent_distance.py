"""The shipped ``Rapp`` and ``kFRET`` describe the same transfer rate."""

import json

import numpy as np
import pytest
import yaml

tttrlib = pytest.importorskip("tttrlib")

from ndxplorer.core.data_source import compute_values  # noqa: E402
from ndxplorer.settings import defaults  # noqa: E402


def test_the_apparent_distance_gives_the_rate_at_isotropic_kappa2():
    constants = json.loads((defaults.SHIPPED_DIR / "mfd.constants.json").read_text())
    equations = yaml.safe_load((defaults.SHIPPED_DIR / "mfd.equations.yaml").read_text())
    rda = np.array([40.0, 50.0, 50.0, 60.0])
    kappa2 = np.array([2 / 3, 2 / 3, 0.2, 2.0])
    store = tttrlib.DataStore("t")
    store.set_n_rows(len(rda))
    store.add("RDA", rda)
    store.add("kappa2", kappa2)
    compute_values(store, constants, [e for e in equations if set(e) & {"Rapp", "kFRET"}])
    names = [store.column(i).name() for i in range(store.n_columns())]
    apparent, rate = (np.asarray(store.column(names.index(n)).numpy()) for n in ("Rapp", "kFRET"))
    np.testing.assert_allclose(apparent[:2], rda[:2], rtol=1e-12)
    assert apparent[2] > rda[2] and apparent[3] < rda[3]
    expected = (constants["forster_radius"] / apparent) ** 6 / constants["tauD0"]
    np.testing.assert_allclose(rate, expected, rtol=1e-12)
