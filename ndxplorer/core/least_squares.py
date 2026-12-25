"""Bounded nonlinear least squares, so that a curve fit needs no other package.

With ChiSurf installed the fit runs on its solver (MINPACK through IMP.bff). Without it, this is
Levenberg-Marquardt in numpy: a forward-difference Jacobian, Marquardt's scaling by the columns of
the Jacobian, and bounds held by projection (a parameter sitting on a bound the step pushes against
is left out of that step). Both reach the same minimum of a well-posed problem.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable, Optional, Tuple

import numpy as np

#: Relative tolerance of the cost, the step and the gradient, as MINPACK's defaults here.
TOLERANCE = 1e-10


def least_squares(fun: Callable[[np.ndarray], np.ndarray], x0, bounds: Tuple = (-np.inf, np.inf),
                  diff_step: Optional[float] = None, max_iterations: int = 200) -> SimpleNamespace:
    """Minimise ``0.5 * sum(fun(x)**2)`` subject to ``lower <= x <= upper``.

    Parameters
    ----------
    fun : callable
        ``fun(x) -> residuals``, a 1-D array of fixed length.
    x0 : array_like
        The start; moved onto the bounds when outside them.
    bounds : tuple
        ``(lower, upper)``, scalars or one entry per parameter.
    diff_step : float, optional
        Relative step of the forward differences (default ``sqrt(machine epsilon)``).
    max_iterations : int
        Accepted steps before giving up.

    Returns
    -------
    types.SimpleNamespace
        ``x``, ``fun``, ``jac``, ``cost``, ``nfev``, ``success`` and ``message``, named as
        ``chisurf.core.math.numerics.least_squares`` names them.
    """
    x = np.atleast_1d(np.asarray(x0, dtype=float)).copy()
    lower, upper = (np.broadcast_to(np.asarray(b, dtype=float), x.shape) for b in bounds)
    x = np.clip(x, lower, upper)
    relative = float(diff_step) if diff_step else np.sqrt(np.finfo(float).eps)
    calls = 0

    def residuals(at):
        nonlocal calls
        calls += 1
        return np.asarray(fun(at), dtype=float).ravel()

    def jacobian(at, r):
        columns = np.empty((r.size, at.size))
        for k in range(at.size):
            h = relative * max(abs(at[k]), 1.0 if at[k] == 0 else 0.0)
            if at[k] + h > upper[k]:
                h = -h  # step inwards at the upper bound
            moved = at.copy()
            moved[k] += h
            columns[:, k] = (residuals(moved) - r) / (moved[k] - at[k])
        return columns

    r = residuals(x)
    if not np.all(np.isfinite(r)):
        raise ValueError("The residuals are not finite at the start of the fit.")
    cost, damping = 0.5 * float(r @ r), 1e-3
    success, message = False, "The iteration limit was reached."
    J = jacobian(x, r)
    scale = np.zeros(x.size)
    for _ in range(max_iterations):
        gradient = J.T @ r
        free = ~(((x <= lower) & (gradient > 0)) | ((x >= upper) & (gradient < 0)))
        scale = np.maximum(scale, np.sqrt(np.sum(J * J, axis=0)))
        weights = np.where(scale > 0, scale, 1.0)
        if not free.any() or np.max(np.abs(gradient[free] / weights[free])) <= TOLERANCE * np.sqrt(
                2.0 * cost) or cost == 0.0:
            success, message = True, "The gradient vanished."
            break
        accepted = False
        while damping < 1e16:
            A = np.vstack([J[:, free], np.diag(np.sqrt(damping) * weights[free])])
            step = np.zeros(x.size)
            step[free] = np.linalg.lstsq(A, np.concatenate([-r, np.zeros(free.sum())]), rcond=None)[0]
            trial = np.clip(x + step, lower, upper)
            r_trial = residuals(trial)
            cost_trial = 0.5 * float(r_trial @ r_trial)
            if np.isfinite(cost_trial) and cost_trial < cost:
                accepted = True
                break
            if np.all(np.abs(trial - x) <= TOLERANCE * (np.abs(x) + TOLERANCE)):
                break
            damping *= 4.0
        if not accepted:
            success, message = True, "No step lowers the sum of squares."
            break
        small = (cost - cost_trial) <= TOLERANCE * cost and np.all(
            np.abs(trial - x) <= np.sqrt(TOLERANCE) * (np.abs(x) + np.sqrt(TOLERANCE)))
        x, r, cost, damping = trial, r_trial, cost_trial, max(damping / 9.0, 1e-14)
        J = jacobian(x, r)
        if small:
            success, message = True, "The sum of squares converged."
            break
    return SimpleNamespace(x=x, fun=r, jac=J, cost=cost, nfev=calls, success=success, message=message)
