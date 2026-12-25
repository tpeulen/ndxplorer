"""The accurate-FRET calibration of a burst table, computed by tttrlib.

This is ndX's own calibration backend (:func:`calibrate_columns`, the contract
of :func:`ndxplorer.analysis.fret_calibration.calibrate`): burst columns and the
window's constants in, the result dict out. The algorithm is
``tttrlib.auto_calibrate``; what is here is ndX's side of it -- which column is
which channel, ndX's constant names against the Hellenkamp factors, the
background choices, and the columns and vector constants the result adds.

ChiSurf is optional. When it imports, the static FRET line is ChiSurf's
(linker-broadened); without it the lifetime route uses the no-linker line
``E = 1 - tau/tau_D(0)`` and the report says so. ChiSurf's own windows call
this function too, adding their light-path priors through ``priors``.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Mapping, Optional

import numpy as np
import tttrlib

from ..core.detector_names import ACCEPTOR, ACCEPTOR_DIRECT, DONOR
from ..i18n import mark, tr
from .fret_background import (ROLE_TO_BG, SOURCES, burst_durations_ms, fitted_background,
                              is_count_rate,
                              measured_background)
from .fret_calibration import DEFAULT_METHOD, METHOD_NAMES, REMOVED_METHODS

__all__ = ["calibrate_columns", "factors_from_constants", "constants_from_factors",
           "dimension_columns", "fixed_background", "background_source", "DIMENSION_HINTS", "FACTOR_NAMES",
           "population_method", "population_method_reason"]

#: The factors a calibration can write, in the paper's order (``r0`` travels along).
FACTOR_NAMES = ("alpha", "beta", "gamma", "delta", "r0")

_BOUNDS = {"gamma": (0.05, 20.0), "alpha": (0.0, 1.0), "beta": (0.01, 100.0),
           "delta": (0.0, 1.0), "bg_dd": (0.0, 1e6), "bg_da": (0.0, 1e6), "bg_aa": (0.0, 1e6),
           "r0": (1.0, 200.0), "phi_a": (0.0, 1.0), "phi_d": (0.0, 1.0)}

#: The donor-only lifetime (ns) :class:`~ndxplorer.analysis.fret_calibration.CalibrationOptions`
#: starts with (:func:`is_default_tau_d0`).
GENERIC_TAU_D0 = 4.0

#: Fewest fitted lifetimes a run uses the lifetime column for.
MIN_LIFETIMES = 15


#: Per-burst column name fragments of the gating dimensions tttrlib's
#: ``guess_burst_columns`` does not map (``tau_d`` is its ``tau_f`` role), as
#: Seidel-lab burst tables and ChiSurf's exports name them. Matched in order,
#: lower case, whole name first. Detectors are named ``emission|excitation``
#: (``G|G`` donor, ``R|G`` FRET acceptor, ``R|R`` directly excited acceptor); a
#: table written before the names is renamed when it is read
#: (:func:`ndxplorer.io.loading.current_names`).
DIMENSION_HINTS = {
    "tau_a": ("tau_a", "tau (r|r)", "tau (r|g)"),
    "r_d": ("r_d", "r scatter (g|g)", "r experimental (g|g)", "r (g|g)", "anisotropy (g|g)"),
    "r_a": ("r_a", "r scatter (r|r)", "r experimental (r|r)", "r (r|r)", "anisotropy (r|r)",
            "r scatter (r|g)", "r experimental (r|g)", "r (r|g)", "anisotropy (r|g)"),
}

#: What each dimension needs, for a user who does not have it.
DIMENSION_NEEDS = {
    "tau_d": mark("Tau (G|G) column"),
    "tau_a": mark("Tau (R|R) or Tau (R|G) column"),
    "r_d": mark("r (G|G) column (e.g. 'r Scatter (G|G)')"),
    "r_a": mark("r (R|R) or r (R|G) column (e.g. 'r Scatter (R|R)')"),
}


def population_method_reason() -> str:
    """Why the population finder cannot be chosen here, or ``""`` when it can.

    The choice is tttrlib's ``population_method`` option of
    ``auto_calibrate``; an older tttrlib has only the Gaussian mixture.
    """
    try:
        known = "population_method" in getattr(tttrlib, "_AFRET_OPTION_KEYS", ()) and hasattr(
            tttrlib.AutoCalibrateOptions(), "population_method")
    except Exception:  # noqa: BLE001 - a tttrlib without the calibration
        known = False
    return "" if known else mark("this tttrlib's calibration has no population_method option "
                                 "(only the Gaussian mixture)")


def population_method(value, notes: List[str]) -> str:
    """The finder a run uses for the setting *value*; *notes* gets why it is another one.

    A setting from the time ndX had a "Global likelihood" (:data:`REMOVED_METHODS`)
    and an unknown one take the default.
    """
    method = str(value or DEFAULT_METHOD).strip().lower()
    if method in REMOVED_METHODS:
        notes.append(tr("the population finder 'Global likelihood' was removed: its factors were "
                        "biased and its uncertainties and BIC were never computed. {method} was "
                        "used").format(method=METHOD_NAMES[DEFAULT_METHOD]))
        method = DEFAULT_METHOD
    elif method not in METHOD_NAMES:
        notes.append(tr("unknown population finder {value}: {method} was used").format(
            value=repr(value), method=METHOD_NAMES[DEFAULT_METHOD]))
        method = DEFAULT_METHOD
    reason = population_method_reason()
    if method != "gmm" and reason:
        notes.append(tr("population finder {method} not available ({reason}); the Gaussian "
                        "mixture was used").format(method=repr(method), reason=tr(reason)))
        method = "gmm"
    return method


def dimension_columns(names, overrides: Optional[Mapping[str, str]] = None
                      ) -> Dict[str, Optional[str]]:
    """Gating dimension -> the burst column that holds it (``None``: not in this table).

    ``S`` and ``E`` are computed from the channel counts and map to ``""``
    when the donor-excitation channels are there. ``tau_d`` is tttrlib's
    ``tau_f`` role; the others are matched with :data:`DIMENSION_HINTS`.
    *overrides* (``{dimension or role: column}``) win.
    """
    names = [str(n) for n in names]
    overrides = {k: v for k, v in dict(overrides or {}).items() if v}
    roles = {**guess_burst_columns(names), **overrides}
    counts = roles.get("i_dd") in names and roles.get("i_da") in names
    out: Dict[str, Optional[str]] = {"S": "" if counts else None, "E": "" if counts else None}
    out["tau_d"] = overrides.get("tau_d") or roles.get("tau_f")
    taken = set(v for v in roles.values() if v)
    lowered = [(n, n.strip().lower()) for n in names]
    for dim, hints in DIMENSION_HINTS.items():
        found = overrides.get(dim)
        for hint in (() if found else hints):
            found = next((n for n, low in lowered if low == hint), None) or next(
                (n for n, low in lowered if hint in low and n not in taken), None)
            if found:
                break
        out[dim] = found if found in names else None
        if found:
            taken.add(found)
    if out["tau_d"] not in names:
        out["tau_d"] = None
    return out


def guess_burst_columns(names, extra_hints=None) -> Dict[str, str]:
    """``tttrlib.guess_burst_columns`` for a table whose ranges are written ``a:b``.

    A tttrlib built before it read ``| 616:3784`` matches the gated streams
    only as ``| 616-3784``; the names are handed over in that spelling and the
    result mapped back, so either build finds the same columns. Drop this once
    every tttrlib in use is newer than its commit f2f21e89e.
    """
    import re

    names = [str(n) for n in names]
    older = {re.sub(r"(\|\s*\d+)\s*:\s*(\d+)\s*$", r"\1-\2", n): n for n in names}
    found = tttrlib.guess_burst_columns(list(older), extra_hints) if extra_hints else \
        tttrlib.guess_burst_columns(list(older))
    if "tau_f" not in found:
        tau_hints = {"tau_f": ("tau (g|g)", "burst lifetime (g|g)", "burst lifetime", "lifetime (g|g)",
                               "tau (green)")}  # nomenclature: ok (columns of old burst tables)
        more = tttrlib.guess_burst_columns(list(older), tau_hints)
        if "tau_f" in more:
            found["tau_f"] = more["tau_f"]
    return {role: older.get(column, column) for role, column in found.items()}


#: Background sources of settings written before the sources were named after
#: what they read (read side only: ``measurement`` was the container's record).
_SOURCE_RENAMES = {"measurement": "run"}


def background_source(value) -> str:
    """*value* as one of :data:`~ndxplorer.analysis.fret_background.SOURCES`
    (an older ``"measurement"`` reads as ``"run"``; anything unknown as ``"fixed"``)."""
    text = str(value or "").strip().lower()
    text = _SOURCE_RENAMES.get(text, text)
    return text if text in SOURCES else "fixed"


def _clamp(name: str, value: float) -> float:
    lo, hi = _BOUNDS[name]
    return float(min(hi, max(lo, float(value))))


def factors_from_constants(constants: Mapping[str, Any],
                           start: Optional[Mapping[str, float]] = None) -> Dict[str, float]:
    """ndX constants -> Hellenkamp factors.

    ndX's ``beta`` is the direct excitation (Hellenkamp ``delta``), its ``r`` is
    ``1/beta``, and its effective ``gamma = (PhiA/PhiD) / (gG/gR)``. A constant
    that is missing keeps its value in *start* (the uncorrected defaults when
    omitted); values are clamped to the factor bounds.
    """
    f = {"gamma": 1.0, "alpha": 0.0, "beta": 1.0, "delta": 0.0, "bg_dd": 0.0, "bg_da": 0.0,
         "bg_aa": 0.0, "r0": 52.0, "phi_a": 1.0, "phi_d": 1.0}
    f.update({k: float(v) for k, v in dict(start or {}).items() if k in f})

    def get(key):
        value = constants.get(key)
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        return value if np.isfinite(value) else None

    for key, name in (("PhiA", "phi_a"), ("PhiD", "phi_d"), ("alpha", "alpha"), ("Bg_G|G", "bg_dd"),
                      ("Bg_R|G", "bg_da"), ("Bg_R|R", "bg_aa"), ("forster_radius", "r0"),
                      ("beta", "delta")):
        if get(key) is not None:
            f[name] = _clamp(name, get(key))
    # constants stored before the backgrounds were named after their detectors
    for old, key, name in (("Bg", "Bg_G|G", "bg_dd"), ("Br", "Bg_R|G", "bg_da"),  # nomenclature: ok (read side)
                           ("By", "Bg_R|R", "bg_aa")):  # nomenclature: ok (read side)
        if get(old) is not None and get(key) is None:
            f[name] = _clamp(name, get(old))
    if get("r") is not None and get("r") > 0:
        f["beta"] = _clamp("beta", 1.0 / get("r"))
    if get("gG/gR") and f["phi_d"]:
        f["gamma"] = _clamp("gamma", (f["phi_a"] / f["phi_d"]) / get("gG/gR"))
    return f


def constants_from_factors(f: Mapping[str, float]) -> Dict[str, float]:
    """Hellenkamp factors -> ndX constants (the inverse of :func:`factors_from_constants`)."""
    gamma, beta = float(f["gamma"]), float(f["beta"])
    res = {
        "gG/gR": (f["phi_a"] / f["phi_d"]) / gamma if gamma else 1.0,
        "alpha": float(f["alpha"]), "beta": float(f["delta"]),
        "r": 1.0 / beta if beta else 1.0,
        "Bg_G|G": float(f["bg_dd"]), "Bg_R|G": float(f["bg_da"]), "Bg_R|R": float(f["bg_aa"]),
        "PhiA": float(f["phi_a"]), "PhiD": float(f["phi_d"]), "forster_radius": float(f["r0"]),
    }
    if "tau_d0" in f and np.isfinite(f["tau_d0"]):
        res["tauD0"] = float(f["tau_d0"])
    return res


def fixed_background(table: Mapping[str, np.ndarray], start: Mapping[str, float],
                     notes: List[str], mapping: Optional[Mapping[str, str]] = None) -> tuple:
    """The window's background rates held fixed: per-burst counts and the rates.

    ``Bg_G|G`` / ``Bg_R|G`` / ``Bg_R|R`` are rates (kHz). If the channel column is
    already a count rate (kHz), the background rate is subtracted directly without
    multiplying by duration. If it is photon counts, rate times duration is subtracted.

    Returns
    -------
    tuple
        ``({role: per-burst counts or rates}, {"bg_dd"|"bg_da"|"bg_aa": kHz})``.
    """
    counts: Dict[str, np.ndarray] = {}
    rates: Dict[str, float] = {}
    for role, detector in (("i_dd", DONOR), ("i_da", ACCEPTOR), ("i_aa", ACCEPTOR_DIRECT)):
        name = ROLE_TO_BG[role]
        rate = float(start.get(name, 0.0))
        rates[name] = rate
        col_name = str((mapping or {}).get(role, ""))
        if is_count_rate(col_name):
            counts[role] = float(rate)
            continue
        durations = burst_durations_ms(table, detector)
        if durations is None:
            if rate:
                notes.append(tr("no burst duration for {detector}: its fixed background of "
                                "{rate} kHz was not subtracted").format(
                                    detector=detector, rate=f"{rate:.3g}"))
            continue
        counts[role] = np.clip(rate * durations, 0.0, None)
    return counts, rates


def _options(options) -> Dict[str, Any]:
    if options is None:
        return {}
    if hasattr(options, "as_kwargs"):
        return dict(options.as_kwargs())
    return dict(options)


def _static_line(tau_d0: float, r0: float, linker_sigma: float):
    """ChiSurf's linker-broadened static FRET line, or ``None`` without ChiSurf."""
    try:
        from chisurf.core.fluorescence.fret.lines import static_fret_line
    except Exception:  # noqa: BLE001 - ChiSurf is optional
        return None
    return static_fret_line(float(tau_d0), r0=float(r0), sigma=float(linker_sigma))


def is_default_tau_d0(tau_d0: float) -> bool:
    """Whether *tau_d0* is a default, so that nobody has said what the donor has.

    The options' (:data:`GENERIC_TAU_D0`) and the shipped constants' ``tauD0``. A
    run replaces it by the donor-only bursts' own lifetime, and says so.
    """
    from ..settings.defaults import SHIPPED_DIR

    defaults = [GENERIC_TAU_D0]
    try:
        shipped = json.loads((SHIPPED_DIR / "mfd.constants.json").read_text(encoding="utf-8"))
        defaults.append(float(shipped["tauD0"]))
    except (OSError, ValueError, KeyError, TypeError):  # a build without the settings files
        pass
    return any(abs(float(tau_d0) - value) < 1e-4 for value in defaults)


def _missing_is_nan(values) -> np.ndarray:
    """*values* as floats, whatever is not finite as NaN."""
    arr = np.array(values, dtype=float)
    arr[~np.isfinite(arr)] = np.nan
    return arr


def _lifetimes(values, column: str, notes: List[str]) -> Optional[np.ndarray]:
    """The bursts' lifetimes in ns, NaN where none was fitted; ``None`` when the column has too few.

    Tables write 0 or -1 for a burst without a fit. Those are missing values, not
    lifetimes: averaged in, they shorten a population's lifetime and move its gamma.
    """
    tau = _missing_is_nan(values)
    tau[~(tau > 0)] = np.nan
    n = int(np.count_nonzero(np.isfinite(tau)))
    if n and np.nanmedian(tau) > 50.0:
        tau = tau * 1e-3
        notes.append(tr("{column}: taken for picoseconds (median {median} ns otherwise)").format(
            column=column, median=f"{np.nanmedian(tau) * 1e3:.4g}"))
    if n < MIN_LIFETIMES:
        notes.append(tr("{column} holds {n} fitted lifetimes, fewer than {least}: calibrated "
                        "without lifetimes").format(column=column, n=n, least=MIN_LIFETIMES))
        return None
    return tau


def _donor_only_lifetime(tau, split) -> Optional[tuple]:
    """``(median, its standard error, n)`` of the donor-only bursts' lifetimes, ns."""
    values = tau[np.asarray(split["donor_only"], dtype=bool)]
    values = values[np.isfinite(values)]
    if values.size < MIN_LIFETIMES:
        return None
    lo, mid, hi = np.quantile(values, [0.25, 0.5, 0.75])
    # the median of a normal sample: 1.2533 sigma / sqrt(n)
    return float(mid), float(1.2533 * (hi - lo) / 1.349 / np.sqrt(values.size)), int(values.size)


def _lifetime_gamma_sigma(result, counts, tau, line, opts, tau_d0: float) -> Optional[float]:
    """Bootstrap error of a gamma that was taken from the lifetimes, or ``None`` when it was not.

    ``auto_calibrate`` resamples the E-S fit whenever there are two FRET
    populations, also when gamma came from the lifetimes or is the mean of both
    routes. Here the route that gave the value is resampled (the FRET bursts,
    their assignment held), ``n_bootstrap`` times; NaN when that is less than 3.
    """
    split, factors = result["split"], result["factors"]
    source = str(opts.get("gamma_source", "auto"))
    es, lifetime = (result["gamma_estimates"].get(k, np.nan) for k in ("es", "lifetime"))
    labels = np.where(split["fret"], split["fret_labels"], -1)
    rows = np.flatnonzero(labels >= 0)
    if (counts("i_aa") is None or not np.isfinite(lifetime) or np.unique(labels[rows]).size < 2
            or not (source in ("lifetime", "combined") or not np.isfinite(es))):
        return None
    dd, da, aa = (np.asarray(counts(role))[rows] for role in ("i_dd", "i_da", "i_aa"))
    tau, labels = np.asarray(tau)[rows], labels[rows]
    if line is None:
        line = ([0.0, float(tau_d0)], [1.0, 0.0])
    spill = {"alpha": factors["alpha"], "delta": factors["delta"]}
    rng = np.random.default_rng(int(opts.get("seed", 0)))
    boots = []
    for _ in range(int(opts.get("n_bootstrap", 50))):
        s = rng.integers(0, rows.size, rows.size)
        routes = [tttrlib.gamma_from_lifetime(dd[s], da[s], tau[s], line=line, i_aa=aa[s],
                                              labels=labels[s], **spill)["gamma"]]
        if source == "combined" and np.isfinite(es) and np.unique(labels[s]).size > 1:
            routes.append(tttrlib.global_es_correction(dd[s], da[s], aa[s], labels[s],
                                                       **spill)["gamma"])
        if np.all(np.isfinite(routes)):
            boots.append(np.mean(routes))
    return float(np.std(boots)) if len(boots) > 2 else float("nan")


def calibrate_columns(columns: Mapping[str, np.ndarray], constants: Mapping[str, Any],
                      options=None, *, container: str = "",
                      progress: Optional[Callable[[int, int, str], Any]] = None,
                      priors: Optional[Mapping[str, tuple]] = None) -> dict:
    """Determine ndX's correction constants from the loaded bursts.

    Parameters
    ----------
    columns : mapping of str to ndarray
        The burst table's numeric columns.
    constants : mapping
        The window's constants: the starting point, and what held factors keep.
    options : CalibrationOptions or mapping
        ``factors``, ``background`` (:data:`~ndxplorer.analysis.fret_background.SOURCES`:
        "run", "buffer", "fixed", "fit", "none"; ``run`` names the run),
        ``min_population``, ``gamma_source``, ``use_priors``,
        ``n_bootstrap``, ``donor_lifetime``, ``linker_sigma``,
        ``inject_columns``, ``species_factors`` ("off", "auto", "on":
        population-wise gamma never, when the BIC prefers it, or whenever it is
        identifiable), ``dimensions`` (gating dimensions from
        ``tttrlib.AFRET_DIMENSIONS``; ``[]`` is the stoichiometry gating);
        optionally ``columns`` (``{role: column}`` overrides) and ``seed``.
    container : str
        The ``.pto`` the bursts came from (``background="run"`` / ``"buffer"``).
    progress : callable, optional
        ``progress(step, total, message)``; ``False`` stops the calibration.
    priors : mapping, optional
        ``{"gamma"|"alpha"|"delta": (mu, sigma)}`` light-path priors.

    Returns
    -------
    dict
        The contract's result (see :func:`ndxplorer.analysis.fret_calibration.calibrate`).
    """
    from .fret_result import finish

    opts = _options(options)
    table = {str(k): np.asarray(v, dtype=float) for k, v in dict(columns).items()
             if hasattr(v, "__len__") and not isinstance(v, (str, bytes)) and np.issubdtype(np.asarray(v).dtype, np.number)}
    mapping = {**guess_burst_columns(list(table)),
               **{k: v for k, v in dict(opts.get("columns") or {}).items() if v}}
    for role in ("i_dd", "i_da"):
        if mapping.get(role) not in table:
            return {"ok": False, "error": tr("could not identify the {role} column among "
                                             "{columns}…; pass it explicitly").format(
                                                 role=role, columns=", ".join(list(table)[:12]))}
    pick = lambda role: table.get(mapping.get(role, ""))  # noqa: E731
    background = background_source(opts.get("background", "run"))
    notes: List[str] = []
    per_burst: Dict[str, np.ndarray] = {}
    rates: Dict[str, float] = {}
    if background in ("run", "buffer"):
        per_burst, rates, note = measured_background(table, container, str(opts.get("run") or ""),
                                                     background, mapping=mapping)
        if note:
            notes.append(tr("{note}: the window's Bg_<detector> were used").format(note=note))

    start = factors_from_constants(constants)
    if background == "fixed" or (background in ("run", "buffer") and not per_burst):
        # a run without a stored record falls back to the window's rates
        per_burst, rates = fixed_background(table, start, notes, mapping=mapping)
    if background in ("none", "fit") or per_burst:
        start.update(bg_dd=0.0, bg_da=0.0, bg_aa=0.0)  # subtracted per burst instead
    kept = {n: start[n] for n in FACTOR_NAMES}
    species_mode = str(opts.get("species_factors", "auto")).lower()
    available = dimension_columns(list(table), opts.get("columns"))
    dimensions: List[str] = []
    for dim in list(opts.get("dimensions") or []):
        if available.get(dim) is None:
            notes.append(tr("gating dimension {dim} left out: this table has no {need}").format(
                dim=dim, need=tr(DIMENSION_NEEDS.get(dim, mark("column for it")))))
        elif dim not in dimensions:
            dimensions.append(dim)
    if dimensions == ["S"]:
        dimensions = []

    def counts(role):
        values = pick(role)
        if values is None:
            return None
        # np.clip keeps NaN: a burst without a count is in no population
        return np.clip(_missing_is_nan(values) - per_burst.get(role, 0.0), 0.0, None)

    extra_columns = {dim: _missing_is_nan(table[available[dim]])
                     for dim in ("tau_a", "r_d", "r_a") if dim in dimensions}
    if "tau_a" in extra_columns:
        extra_columns["tau_a"][~(extra_columns["tau_a"] > 0)] = np.nan
    method = population_method(opts.get("population_method"), notes)
    tau_d0 = opts.get("donor_lifetime")
    if tau_d0 is None:
        tau_d0 = float(constants.get("tauD0", GENERIC_TAU_D0) or GENERIC_TAU_D0)
    tau_d0 = float(tau_d0)
    tau_f = None
    if pick("tau_f") is not None:
        tau_f = _lifetimes(pick("tau_f"), mapping["tau_f"], notes)
    if tau_f is None and "tau_d" in dimensions:
        dimensions.remove("tau_d")
        dimensions = [] if dimensions == ["S"] else dimensions
    linker_sigma = float(opts.get("linker_sigma", 6.0))
    line = None if tau_f is None else _static_line(tau_d0, start["r0"], linker_sigma)

    def run(n_bootstrap: int, prefix: str) -> dict:
        seed = int(opts.get("seed", 0))
        rng = np.random.default_rng(seed)  # the draws ChiSurf's calibration always used
        cal_options = {"gamma_source": opts.get("gamma_source", "auto"),
                       "n_bootstrap": int(n_bootstrap), "seed": seed,
                       "use_priors": bool(opts.get("use_priors", True)),
                       "donor_lifetime": float(tau_d0), "line": line,
                       "bootstrap_indices": lambda size: rng.integers(0, size, size),
                       "species_factors": species_mode != "off"}
        if dimensions:
            cal_options["dimensions"] = list(dimensions)
        if not population_method_reason():
            cal_options["population_method"] = method
        consts = {k: start[k] for k in ("gamma", "alpha", "beta", "delta", "bg_dd", "bg_da",
                                        "bg_aa", "r0")}
        consts["priors"] = dict(priors or {})
        wrapped = None if progress is None else (
            lambda step, total, message: progress(step, total, prefix + message))
        table_ = {"i_dd": counts("i_dd"), "i_da": counts("i_da"), "i_aa": counts("i_aa"),
                  "tau_f": tau_f, **extra_columns}
        try:
            result = tttrlib.auto_calibrate(table_, consts, cal_options, wrapped)
        except Exception as exc:  # noqa: BLE001 - said, and without the extra dimensions again
            if not dimensions or dimensions == ["S", "E"]:
                raise
            notes.append(tr("calibration with extra dimensions failed ({err}); fell back to S "
                            "and E").format(err=exc))
            dimensions[:] = cal_options["dimensions"] = ["S", "E"]
            result = tttrlib.auto_calibrate(table_, consts, cal_options, wrapped)
        for name in ("gamma", "alpha", "beta", "delta"):
            start[name] = float(result["factors"][name])  # the next pass starts here
        return result

    fitted: Dict[str, float] = {}
    first = None
    if background == "fit":
        first = run(0, tr("pass 1 of 2 (backgrounds): "))
        fitted = fitted_background(pick("i_dd"), pick("i_da"), pick("i_aa"), first["split"],
                                   durations=burst_durations_ms(table, DONOR),
                                   min_population=int(opts.get("min_population", 20)))
        for role, detector in (("i_dd", DONOR), ("i_da", ACCEPTOR), ("i_aa", ACCEPTOR_DIRECT)):
            rate, durations = fitted.get(ROLE_TO_BG[role]), burst_durations_ms(table, detector)
            if rate is not None and durations is not None:
                per_burst[role] = np.clip(rate * durations, 0.0, None)
        rates = dict(fitted)
    elif tau_f is not None and is_default_tau_d0(tau_d0):
        given = dict(start)
        first = run(0, tr("pass 1 of 2 (populations): "))
        start.update(given)  # only the donor-only population is taken from this pass
    if first is not None and tau_f is not None and is_default_tau_d0(tau_d0):
        measured = _donor_only_lifetime(tau_f, first["split"])
        if measured is None:
            notes.append(tr("tau_D(0) = {tau} ns is a default and no donor-only bursts with "
                            "lifetimes were found to replace it: gamma from the lifetime and "
                            "gamma per population depend on it").format(tau=f"{tau_d0:.3f}"))
        else:
            default = tau_d0
            tau_d0 = measured[0]
            line = _static_line(tau_d0, start["r0"], linker_sigma)
            notes.append(tr("tau_D(0) = {tau} ± {error} ns from the {n} donor-only bursts was used "
                            "instead of the default {default} ns").format(
                                tau=f"{tau_d0:.3f}", error=f"{measured[1]:.3f}", n=measured[2],
                                default=f"{default:.2f}"))
    if tau_f is not None and line is None:
        notes.append(tr("ChiSurf is not available: the lifetime route used the no-linker "
                        "line E = 1 - tau/tau_D(0) instead of the static FRET line "
                        "(tau_D(0) = {tau} ns)").format(tau=f"{tau_d0:.2f}"))
    result = run(int(opts.get("n_bootstrap", 50)),
                 tr("pass 2 of 2: ") if first is not None else "")
    if tau_f is not None:
        sigma = _lifetime_gamma_sigma(result, counts, tau_f, line, opts, tau_d0)
        if sigma is None and int(opts.get("n_bootstrap", 50)) < 3:
            # without a bootstrap tttrlib gives the spread of the populations'
            # lifetime gammas, also beside a gamma from the E-S fit
            sigma = float("nan")
        if sigma is not None and not (priors or {}).get("gamma"):
            result["uncertainties"]["gamma"] = sigma
        measured = _donor_only_lifetime(tau_f, result["split"])
        if measured is not None and abs(measured[0] - tau_d0) > max(0.05 * tau_d0, 3 * measured[1]):
            notes.append(tr("the donor-only bursts have a lifetime of {tau} ± {error} ns, but "
                            "tau_D(0) = {used} ns was used: gamma from the lifetime and gamma per "
                            "population depend on it").format(
                                tau=f"{measured[0]:.3f}", error=f"{measured[1]:.3f}",
                                used=f"{tau_d0:.3f}"))
    for name in ("gamma", "alpha", "beta", "delta"):
        lo, hi = _BOUNDS[name]
        value = float(result["factors"][name])
        if result["estimated"][name] and (value >= hi or (value <= lo and lo > 0)):
            notes.append(tr("{name} = {value} is the end of the allowed range, not an estimate: the "
                            "data does not determine it").format(name=name, value=f"{value:.4g}"))
    return finish(result, start=start, kept=kept, constants=constants, opts=opts,
                  mapping=mapping, counts=counts, tau_f=tau_f, line=line, rates=rates,
                  per_burst=per_burst, fitted=fitted, notes=notes, background=background,
                  species_mode=species_mode, dimensions=dimensions,
                  population_method=method, tau_d0=tau_d0)
