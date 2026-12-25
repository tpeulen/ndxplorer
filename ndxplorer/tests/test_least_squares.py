"""nDXplorer's own least squares, for a curve fit without ChiSurf."""

import numpy as np
import pytest

from ndxplorer.core.least_squares import least_squares

X = np.linspace(0.0, 4.0, 81)


def _decay(p):
    return p[0] * np.exp(-X / p[1]) + p[2]


def _noisy(truth, seed=1, sigma=0.02):
    return _decay(truth) + np.random.default_rng(seed).normal(0.0, sigma, X.size)


def test_it_finds_the_parameters_of_a_decay():
    data = _decay([2.0, 0.8, 0.1])
    fit = least_squares(lambda p: _decay(p) - data, [1.0, 2.0, 0.0])
    assert fit.success
    np.testing.assert_allclose(fit.x, [2.0, 0.8, 0.1], rtol=1e-6)


def test_a_minimum_outside_the_bounds_is_held_on_the_bound():
    data = _noisy([2.0, 0.8, 0.1])
    fit = least_squares(lambda p: _decay(p) - data, [1.0, 1.5, 0.0],
                        bounds=([0.0, 1.0, -1.0], [5.0, 3.0, 1.0]))
    assert fit.success and fit.x[1] == 1.0
    # the other two are the linear least squares at tau = 1
    design = np.stack([np.exp(-X), np.ones_like(X)], axis=1)
    np.testing.assert_allclose(fit.x[[0, 2]], np.linalg.lstsq(design, data, rcond=None)[0], rtol=1e-5)


@pytest.mark.parametrize("seed", range(6))
def test_it_agrees_with_the_solver_chisurf_brings(seed):
    numerics = pytest.importorskip("chisurf.core.math.numerics")
    rng = np.random.default_rng(seed)
    data = _noisy([rng.uniform(1, 4), rng.uniform(0.3, 2.0), rng.uniform(-0.2, 0.2)], seed)
    bounds = ([0.0, 0.05, -1.0], [10.0, 5.0, 1.0])
    start = [1.0, 1.0, 0.0]
    own = least_squares(lambda p: _decay(p) - data, start, bounds=bounds)
    other = numerics.least_squares(lambda p: _decay(p) - data, start, bounds=bounds)
    assert own.cost == pytest.approx(other.cost, rel=1e-8)
    np.testing.assert_allclose(own.x, other.x, rtol=1e-4, atol=1e-6)


def test_parameters_of_very_different_size():
    """Marquardt's scaling: a rate of 1e-6 beside an amplitude of 1e5."""
    t = np.linspace(0.0, 4e6, 60)
    data = 1.5e5 * np.exp(-t * 1.2e-6)
    fit = least_squares(lambda p: p[0] * np.exp(-t * p[1]) - data, [1.0e5, 0.5e-6])
    np.testing.assert_allclose(fit.x, [1.5e5, 1.2e-6], rtol=1e-6)
