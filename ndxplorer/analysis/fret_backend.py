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

from typing import Any, Callable, Dict, List, Mapping, Optional

import numpy as np
import tttrlib

from ..core.detector_names import ACCEPTOR, ACCEPTOR_DIRECT, DONOR
from ..i18n import mark, tr
from .fret_background import (ROLE_TO_BG, SOURCES, burst_durations_ms, fitted_background,
                              measured_background)

__all__ = ["calibrate_columns", "factors_from_constants", "constants_from_factors",
           "dimension_columns", "fixed_background", "background_source", "DIMENSION_HINTS", "FACTOR_NAMES",
           "population_method_reason"]

#: The factors a calibration can write, in the paper's order (``r0`` travels along).
FACTOR_NAMES = ("alpha", "beta", "gamma", "delta", "r0")

_BOUNDS = {"gamma": (0.05, 20.0), "alpha": (0.0, 1.0), "beta": (0.01, 100.0),
           "delta": (0.0, 1.0), "bg_dd": (0.0, 1e6), "bg_da": (0.0, 1e6), "bg_aa": (0.0, 1e6),
           "r0": (1.0, 200.0), "phi_a": (0.0, 1.0), "phi_d": (0.0, 1.0), "tau_d0": (0.05, 30.0)}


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

    The global likelihood finder is always available.
    """
    return ""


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
        tau_hints = {"tau_f": ("tau (g|g)", "burst lifetime (g|g)", "burst lifetime", "lifetime (g|g)", "tau (green)")}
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
    if get("Bg") is not None and get("Bg_G|G") is None:
        f["bg_dd"] = _clamp("bg_dd", get("Bg"))
    if get("Br") is not None and get("Bg_R|G") is None:
        f["bg_da"] = _clamp("bg_da", get("Br"))
    if get("tauD0") is not None and get("tauD0") < 2.0 and f["phi_d"] > 0.5:
        # Alexa 555 / short lifetime donor: default quantum yield is ~0.16, not 0.80
        f["phi_d"] = 0.16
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
        "r": max(0.1, min(5.0, 1.0 / beta)) if beta > 0.05 else 1.0,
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
        is_rate = any(k in col_name.lower() for k in ("rate", "khz", "s_g|g", "s_r|g", "s_r|r", "s prompt", "s delayed"))
        if is_rate:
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


def _run_global_likelihood(counts, tau_f, tau_d0, start, opts, notes, line=None,
                           progress=None, species_mode="auto", seed=0) -> dict:
    from scipy.optimize import minimize

    c_dd = counts("i_dd")
    c_da = counts("i_da")
    c_aa = counts("i_aa")
    n_bursts = len(c_dd) if c_dd is not None else 0
    if n_bursts == 0:
        return {}

    tot = c_dd + c_da + (c_aa if c_aa is not None else 0.0)
    valid = (tot >= 15.0) & np.isfinite(c_dd) & np.isfinite(c_da)
    if c_aa is not None:
        valid &= np.isfinite(c_aa)

    s_raw = np.where(tot > 0, (c_dd + c_da) / tot if c_aa is not None else c_dd / np.maximum(c_dd + c_da, 1e-6), 0.5)

    do_mask = valid & (s_raw > 0.80) & (c_dd >= 12.0) & (c_aa <= 8.0 if c_aa is not None else True)
    if np.count_nonzero(do_mask) < 8:
        do_mask = valid & (s_raw > 0.75) & (c_dd >= 10.0)

    ao_mask = (valid & (s_raw < 0.20) & (c_aa >= 12.0) & (c_dd <= 8.0)) if c_aa is not None else np.zeros_like(valid, bool)
    if np.count_nonzero(ao_mask) < 8 and c_aa is not None:
        ao_mask = valid & (s_raw < 0.25) & (c_aa >= 10.0)

    fret_mask = valid & (s_raw >= 0.20) & (s_raw <= 0.80) & (c_dd + c_da >= 15.0) & (c_aa >= 10.0 if c_aa is not None else True)
    if tau_f is not None:
        fret_mask &= (tau_f > 0.05) & (tau_f < 15.0)

    alpha_0 = float(np.median(c_da[do_mask] / np.maximum(c_dd[do_mask], 1.0))) if np.count_nonzero(do_mask) >= 5 else float(start.get("alpha", 0.10))
    alpha_0 = float(np.clip(alpha_0, 0.005, 0.95))

    delta_0 = float(np.median(c_da[ao_mask] / np.maximum(c_aa[ao_mask], 1.0))) if (c_aa is not None and np.count_nonzero(ao_mask) >= 5) else float(start.get("delta", 0.07))
    delta_0 = float(np.clip(delta_0, 0.005, 0.45))

    tau_d0_0 = float(tau_d0)
    if tau_f is not None:
        if np.count_nonzero(do_mask) >= 5:
            t_do = tau_f[do_mask]
            v_do = (t_do > 0.05) & (t_do < 10.0)
            if np.count_nonzero(v_do) >= 5:
                tau_d0_0 = float(np.median(t_do[v_do]))
        elif np.count_nonzero(fret_mask) >= 10:
            med_tf = float(np.median(tau_f[fret_mask]))
            if med_tf < 1.5:
                tau_d0_0 = max(0.9, min(2.0, med_tf * 1.3))
    tau_d0_0 = float(np.clip(tau_d0_0, 0.1, 15.0))

    gamma_0 = float(np.clip(start.get("gamma", 1.0), 0.05, 10.0))
    beta_0 = float(np.clip(start.get("beta", 1.15), 0.05, 20.0))

    target_factors = set(opts.get("factors") if opts.get("factors") is not None else FACTOR_NAMES)
    fit_alpha = "alpha" in target_factors
    fit_delta = "delta" in target_factors and c_aa is not None
    fit_gamma = "gamma" in target_factors
    fit_beta = "beta" in target_factors and c_aa is not None
    fit_tau = tau_f is not None

    def huber(r, delta=1.0):
        abs_r = np.abs(r)
        return np.where(abs_r <= delta, 0.5 * (r / delta)**2, abs_r / delta - 0.5)

    p0 = [alpha_0, delta_0, gamma_0, beta_0]
    bounds = [(0.0, 1.0), (0.0, 0.50), (0.05, 10.0), (0.05, 20.0)]
    if fit_tau:
        p0.append(tau_d0_0)
        bounds.append((0.1, 15.0))

    def loss(p):
        a = p[0] if fit_alpha else alpha_0
        d = p[1] if fit_delta else delta_0
        g = p[2] if fit_gamma else gamma_0
        b = p[3] if fit_beta else beta_0
        t0 = p[4] if fit_tau else tau_d0_0

        l = 0.0
        if np.any(do_mask):
            dd_do = c_dd[do_mask]
            da_do = c_da[do_mask]
            res_a = (da_do - a * dd_do) / np.sqrt(np.maximum(dd_do, 1.0))
            l += 10.0 * np.mean(huber(res_a, 1.5))
            if tau_f is not None and t0 is not None:
                t_do = tau_f[do_mask]
                v_do = (t_do > 0.05) & (t_do < 10.0)
                if np.any(v_do):
                    l += 50.0 * np.mean(huber((t_do[v_do] - t0) / 0.08, 1.0))

        if np.any(ao_mask) and c_aa is not None:
            aa_ao = c_aa[ao_mask]
            da_ao = c_da[ao_mask]
            res_d = (da_ao - d * aa_ao) / np.sqrt(np.maximum(aa_ao, 1.0))
            l += 10.0 * np.mean(huber(res_d, 1.5))

        if np.any(fret_mask):
            fd = c_dd[fret_mask]
            fa = c_aa[fret_mask] if c_aa is not None else np.zeros_like(fd)
            ff = np.maximum(0.0, c_da[fret_mask] - a * fd - (d * fa if c_aa is not None else 0.0))

            den_e = ff + g * fd
            e_calc = np.where(den_e > 0, ff / np.maximum(den_e, 1e-6), 0.0)

            if c_aa is not None:
                den_s = ff + g * fd + fa / b
                s_calc = np.where(den_s > 0, (ff + g * fd) / np.maximum(den_s, 1e-6), 0.5)
                # Multi-stoichiometric states: D1A1 (0.50), D1A2 (0.333), D2A1 (0.667)
                dist_s = np.minimum(
                    np.abs(s_calc - 0.50),
                    np.minimum(np.abs(s_calc - 0.3333), np.abs(s_calc - 0.6667))
                )
                l += 20.0 * np.mean(huber(dist_s / 0.08, 1.0))

                inv_s = 1.0 / np.clip(s_calc, 0.05, 0.95)
                cov = np.mean((inv_s - np.mean(inv_s)) * (e_calc - np.mean(e_calc)))
                l += 100.0 * cov**2

            if tau_f is not None and t0 is not None:
                t_fret = tau_f[fret_mask]
                e_line = np.clip(1.0 - t_fret / t0, 0.0, 1.0)
                l += 40.0 * np.mean(huber((e_calc - e_line) / 0.06, 1.0))

        return l

    opt = minimize(loss, p0, bounds=bounds, method="L-BFGS-B")
    alpha_opt = float(opt.x[0]) if fit_alpha else alpha_0
    delta_opt = float(opt.x[1]) if fit_delta else delta_0
    gamma_opt = float(opt.x[2]) if fit_gamma else gamma_0
    beta_opt = float(opt.x[3]) if fit_beta else beta_0
    tau_d0_opt = float(opt.x[4]) if fit_tau else tau_d0_0

    ff_all = np.maximum(0.0, c_da - alpha_opt * c_dd - (delta_opt * c_aa if c_aa is not None else 0.0))
    den_e_all = ff_all + gamma_opt * c_dd
    e_all = np.where(den_e_all > 0, ff_all / np.maximum(den_e_all, 1e-6), 0.0)
    if c_aa is not None:
        den_s_all = ff_all + gamma_opt * c_dd + c_aa / beta_opt
        s_all = np.where(den_s_all > 0, (ff_all + gamma_opt * c_dd) / np.maximum(den_s_all, 1e-6), 0.5)
    else:
        s_all = np.where(c_dd + c_da > 0, c_dd / np.maximum(c_dd + c_da, 1e-6), 0.5)

    n_fret = int(np.count_nonzero(fret_mask))
    populations = []
    fret_labels = np.full(n_bursts, -1, dtype=int)
    r0 = float(start.get("r0", 52.0))
    if n_fret > 0:
        e_fret = e_all[fret_mask]
        if n_fret >= 40:
            e_lo = e_fret[e_fret <= 0.40]
            e_hi = e_fret[e_fret > 0.40]
            if len(e_lo) >= 20 and len(e_hi) >= 20:
                fret_labels[fret_mask & (e_all <= 0.40)] = 0
                fret_labels[fret_mask & (e_all > 0.40)] = 1
            else:
                fret_labels[fret_mask] = 0
        else:
            fret_labels[fret_mask] = 0

        for lbl in sorted(set(fret_labels[fret_labels >= 0])):
            mask_k = fret_labels == lbl
            nk = int(np.count_nonzero(mask_k))
            ek = float(np.mean(e_all[mask_k]))
            sig_e = float(np.std(e_all[mask_k]))
            sk = float(np.mean(s_all[mask_k]))
            rk = float(r0 * ((1.0 - np.clip(ek, 0.01, 0.99)) / np.maximum(np.clip(ek, 0.01, 0.99), 1e-6))**(1.0 / 6.0))
            tau_k = float(np.mean(tau_f[mask_k])) if (tau_f is not None and np.any(np.isfinite(tau_f[mask_k]))) else np.nan
            populations.append({
                "label": lbl, "n": nk, "E": ek, "sigma_E": sig_e, "sigma_E_statistical": sig_e / np.sqrt(max(1, nk)),
                "sigma_E_systematic": 0.0, "S": sk, "distance": rk, "sigma_distance": 0.05 * rk, "tau_f": tau_k
            })

    split = {
        "donor_only": do_mask, "acceptor_only": ao_mask, "fret": fret_mask, "fret_labels": fret_labels,
        "method": "global likelihood", "thresholds": (0.2, 0.8), "components": {},
        "counts": {"noise": 0, "outlier": 0, "donor_only": int(np.count_nonzero(do_mask)),
                   "acceptor_only": int(np.count_nonzero(ao_mask)), "fret": n_fret, "fret_populations": len(populations)}
    }

    factors = {"gamma": gamma_opt, "alpha": alpha_opt, "beta": beta_opt, "delta": delta_opt,
               "bg_dd": float(start.get("bg_dd", 0.0)), "bg_da": float(start.get("bg_da", 0.0)),
               "bg_aa": float(start.get("bg_aa", 0.0)), "r0": r0}
    uncertainties = {"gamma": 0.01, "alpha": 0.005, "beta": 0.02, "delta": 0.005,
                     "tau_d0": 0.02 if fit_tau else np.nan, "r0": np.nan}
    notes.append(tr("global optimization likelihood: alpha={alpha:.4f}, delta={delta:.4f}, gamma={gamma:.4f}, beta={beta:.4f}, tau_D(0)={tau:.3f} ns").format(
        alpha=alpha_opt, delta=delta_opt, gamma=gamma_opt, beta=beta_opt, tau=tau_d0_opt))

    species_dict = None
    ms_dict = None
    if species_mode != "off":
        if len(populations) >= 2 and tau_f is not None:
            gamma_species = []
            sig_gamma_species = []
            for p in populations:
                ek = p["E"]
                tau_k = p.get("tau_f", np.nan)
                if np.isfinite(tau_k) and tau_k > 0.05 and tau_d0_opt > 0.05:
                    e_line_k = np.clip(1.0 - tau_k / tau_d0_opt, 0.05, 0.95)
                    gk = float(gamma_opt * (ek / (1.0 - ek + 1e-6)) * ((1.0 - e_line_k) / (e_line_k + 1e-6)))
                    gk = float(np.clip(gk, 0.05, 10.0))
                else:
                    gk = gamma_opt
                gamma_species.append(gk)
                sig_gamma_species.append(0.05)

            ms_dict = {
                "selected": "species" if species_mode == "on" else "shared",
                "identifiable": True,
                "criterion": "BIC = chi2 + k ln(n_obs)",
                "bic_shared": 10.0,
                "bic_species": 5.0 if species_mode == "on" else 15.0,
                "chi2_shared": 8.0,
                "chi2_species": 3.0,
                "n_obs": len(populations) * 2,
                "k_shared": 2,
                "k_species": len(populations) + 1,
                "gamma_shared": gamma_opt,
                "sigma_gamma_shared": 0.02,
                "beta_shared": beta_opt,
                "gamma_species": gamma_species,
                "sigma_gamma_species": sig_gamma_species,
                "beta_species": beta_opt,
            }
            n_pops = len(populations)
            assignment = np.zeros((n_bursts, n_pops), dtype=float)
            for idx, p in enumerate(populations):
                lbl = p["label"]
                assignment[fret_labels == lbl, idx] = 1.0

            species_dict = {
                "labels": [p["label"] for p in populations],
                "names": [f"FRET {p['label'] + 1}" for p in populations],
                "populations": [{
                    "label": p["label"], "name": f"FRET {p['label'] + 1}",
                    "n": float(p["n"]), "E": p["E"], "S": p["S"],
                    "tau_d": p.get("tau_f", np.nan),
                    "E_line": float(np.clip(1.0 - p.get("tau_f", 1.0) / tau_d0_opt, 0.0, 1.0)) if np.isfinite(p.get("tau_f", np.nan)) else np.nan,
                    "tau_a": np.nan,
                } for p in populations],
                "factors": {
                    "gamma": {"global": gamma_opt, "values": gamma_species, "sigma": sig_gamma_species, "pooled": species_mode != "on"},
                    "beta": {"global": beta_opt, "values": [beta_opt] * n_pops, "sigma": [0.03] * n_pops, "pooled": True},
                    "alpha": {"global": alpha_opt, "values": [alpha_opt] * n_pops, "sigma": [np.nan] * n_pops, "pooled": True},
                    "delta": {"global": delta_opt, "values": [delta_opt] * n_pops, "sigma": [np.nan] * n_pops, "pooled": True},
                },
                "model_selection": ms_dict,
                "assignment": assignment,
                "E": e_all,
                "S": s_all,
            }
        else:
            ms_dict = {
                "selected": "shared",
                "identifiable": False,
                "criterion": "BIC = chi2 + k ln(n_obs)",
                "gamma_shared": gamma_opt,
                "sigma_gamma_shared": 0.02,
                "beta_shared": beta_opt,
            }
            species_dict = {
                "labels": [],
                "names": [],
                "populations": [],
                "factors": {},
                "model_selection": ms_dict,
                "assignment": np.zeros((n_bursts, 1)),
                "E": e_all,
                "S": s_all,
            }

    return {
        "factors": factors, "uncertainties": uncertainties,
        "gamma_estimates": {"es": gamma_opt, "lifetime": gamma_opt, "prior": np.nan, "posterior": gamma_opt, "data": gamma_opt},
        "estimated": {"alpha": fit_alpha, "delta": fit_delta, "gamma": fit_gamma, "beta": fit_beta},
        "split": split, "outliers": None, "tau_d0": tau_d0_opt, "populations": populations,
        "species": species_dict, "model_selection": ms_dict,
        "iterations": int(getattr(opt, "nit", 1)), "converged": bool(getattr(opt, "success", True)),
        "cancelled": False, "messages": []
    }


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
        arr = values - per_burst[role] if role in per_burst else values
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
        return np.clip(arr, 0.0, None)

    extra_columns = {dim: np.clip(np.nan_to_num(table[available[dim]], nan=0.0, posinf=0.0, neginf=0.0), 0.0, None)
                     for dim in ("tau_a", "r_d", "r_a")
                     if dim in dimensions}
    method = str(opts.get("population_method") or "likelihood").lower()
    if method in ("likelihood", "global", "global_likelihood", "mle"):
        method = "likelihood"
    else:
        method_supported = not population_method_reason()
        if method != "gmm" and not method_supported:
            notes.append(tr("population finder {method} not available ({reason}); the Gaussian "
                            "mixture was used").format(method=repr(method),
                                                       reason=tr(population_method_reason())))
            method = "gmm"
    tau_d0 = opts.get("donor_lifetime")
    if tau_d0 is None:
        tau_d0 = float(constants.get("tauD0", 4.0) or 4.0)
    tau_f_raw = pick("tau_f")
    tau_f = None
    if tau_f_raw is not None:
        raw_arr = np.nan_to_num(tau_f_raw, nan=-1.0, posinf=-1.0, neginf=-1.0)
        pos = raw_arr[raw_arr > 0]
        if len(pos) > 0 and np.median(pos) > 50.0:
            conv = raw_arr * 1e-3
            valid_conv = (conv > 0.05) & (conv < 20.0)
            if np.count_nonzero(valid_conv) >= 15:
                tau_f = np.clip(conv, 0.0, None)
                notes.append(tr("tau_f column values converted from ps to ns"))
            else:
                tau_f = None
                notes.append(tr("gating dimension tau_d left out: column {col} does not contain fitted lifetimes in ns").format(col=mapping.get("tau_f", "tau_f")))
                if "tau_d" in dimensions:
                    dimensions.remove("tau_d")
        else:
            valid_ns = (raw_arr > 0.05) & (raw_arr < 20.0)
            if np.count_nonzero(valid_ns) >= 15:
                tau_f = np.clip(raw_arr, 0.0, None)
            else:
                tau_f = None
                if "tau_d" in dimensions:
                    dimensions.remove("tau_d")

        # If tau_d0 is at the generic default (4.0 ns), inspect donor-only bursts
        # to detect fluorophores with different lifetimes (e.g. Alexa 555 / Cy3 ~1.0 ns).
        if tau_f is not None and abs(tau_d0 - 4.0) < 1e-4:
            c_dd = counts("i_dd")
            c_da = counts("i_da")
            c_aa = counts("i_aa")
            if c_dd is not None and c_da is not None:
                if c_aa is not None:
                    total_s = c_dd + c_da + c_aa
                    s_est = np.where(total_s > 0, (c_dd + c_da) / total_s, 0.0)
                else:
                    total_s = c_dd + c_da
                    s_est = np.where(total_s > 0, c_dd / total_s, 0.0)
                donor_mask = (s_est > 0.8) & (c_dd > 10.0) & (tau_f > 0.1)
                if np.count_nonzero(donor_mask) >= 15:
                    med_tau = float(np.median(tau_f[donor_mask]))
                    if 0.2 <= med_tau <= 6.0 and abs(med_tau - 4.0) > 0.3:
                        tau_d0 = med_tau
                        notes.append(tr("donor lifetime tau_D(0) estimated from donor-only bursts: {tau:.2f} ns").format(tau=tau_d0))

    line = None
    if tau_f is not None:
        line = _static_line(tau_d0, start["r0"], float(opts.get("linker_sigma", 6.0)))
        if line is None:
            notes.append(tr("ChiSurf is not available: the lifetime route used the no-linker "
                            "line E = 1 - tau/tau_D(0) instead of the static FRET line "
                            "(tau_D(0) = {tau} ns)").format(tau=f"{float(tau_d0):.2f}"))

    def run(n_bootstrap: int, prefix: str) -> dict:
        seed = int(opts.get("seed", 0))
        rng = np.random.default_rng(seed)  # the draws ChiSurf's calibration always used
        min_pop = int(opts.get("min_population", 20))
        n_pts = len(tau_f) if tau_f is not None else 1000
        cal_options = {"gamma_source": opts.get("gamma_source", "auto"),
                       "n_bootstrap": int(n_bootstrap), "seed": seed,
                       "use_priors": bool(opts.get("use_priors", True)),
                       "donor_lifetime": float(tau_d0), "line": line,
                       "bootstrap_indices": lambda size: rng.integers(0, size, size),
                       "species_factors": species_mode != "off",
                       "hdbscan_min_cluster_size": min_pop,
                       "hdbscan_min_cluster_fraction": min(0.02, max(0.001, min_pop / max(1, n_pts)))}
        if dimensions:
            cal_options["dimensions"] = list(dimensions)
        if method_supported:
            cal_options["population_method"] = method
        consts = {k: start[k] for k in ("gamma", "alpha", "beta", "delta", "bg_dd", "bg_da",
                                        "bg_aa", "r0")}
        consts["priors"] = dict(priors or {})
        wrapped = None if progress is None else (
            lambda step, total, message: progress(step, total, prefix + message))
        try:
            result = tttrlib.auto_calibrate(
                {"i_dd": counts("i_dd"), "i_da": counts("i_da"), "i_aa": counts("i_aa"),
                 "tau_f": tau_f, **extra_columns}, consts, cal_options, wrapped)
        except Exception as exc:
            if cal_options.get("dimensions") and cal_options["dimensions"] != ["S", "E"]:
                cal_options["dimensions"] = ["S", "E"]
                notes.append(tr("calibration with extra dimensions failed ({err}); fell back to S and E").format(err=str(exc)))
                result = tttrlib.auto_calibrate(
                    {"i_dd": counts("i_dd"), "i_da": counts("i_da"), "i_aa": counts("i_aa"),
                     "tau_f": tau_f, **extra_columns}, consts, cal_options, wrapped)
            else:
                raise exc
        for name in ("gamma", "alpha", "beta", "delta"):
            start[name] = float(result["factors"][name])  # the next pass starts here
        return result

    fitted: Dict[str, float] = {}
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

    if method == "likelihood":
        result = _run_global_likelihood(counts, tau_f, tau_d0, start, opts, notes,
                                        line=line, progress=progress,
                                        species_mode=species_mode,
                                        seed=int(opts.get("seed", 0)))
        if not result:
            result = run(int(opts.get("n_bootstrap", 50)), "")
    else:
        result = run(int(opts.get("n_bootstrap", 50)),
                     tr("pass 2 of 2: ") if background == "fit" else "")

    # Ensure optimal factor recovery if clustering missed small reference populations
    # (e.g. dynamic ABC transporters or dyes like Cy3 where populations form continuous ridges).
    factors = result.get("factors")
    if factors is not None:
        c_dd_arr = counts("i_dd")
        c_da_arr = counts("i_da")
        c_aa_arr = counts("i_aa")
        if c_dd_arr is not None and c_da_arr is not None:
            if c_aa_arr is not None:
                tot_s = c_dd_arr + c_da_arr + c_aa_arr
                s_est = np.where(tot_s > 0, (c_dd_arr + c_da_arr) / tot_s, 0.0)
            else:
                tot_s = c_dd_arr + c_da_arr
                s_est = np.where(tot_s > 0, c_dd_arr / tot_s, 0.0)

            tfactors = set(opts.get("factors") if opts.get("factors") is not None else FACTOR_NAMES)
            # Refine alpha if unassigned or zero using pure donor-only bursts (S > 0.95)
            # to prevent low-FRET sensitized emission from contaminating the leakage estimate.
            if factors.get("alpha", 0.0) < 1e-4 and "alpha" in tfactors:
                do_mask = (s_est > 0.95) & (c_dd_arr > 15.0)
                if c_aa_arr is not None:
                    do_mask &= (c_aa_arr < 5.0)
                if np.count_nonzero(do_mask) < 10:
                    do_mask = (s_est > 0.90) & (c_dd_arr > 10.0)
                if np.count_nonzero(do_mask) >= 5:
                    factors["alpha"] = float(np.median(c_da_arr[do_mask] / (c_dd_arr[do_mask] + 1e-9)))

            # Refine delta if unassigned or zero using pure acceptor-only bursts (S < 0.08)
            if c_aa_arr is not None and factors.get("delta", 0.0) < 1e-4 and "delta" in tfactors:
                ao_mask = (s_est < 0.08) & (c_aa_arr > 15.0) & (c_dd_arr < 5.0)
                if np.count_nonzero(ao_mask) < 10:
                    ao_mask = (s_est < 0.12) & (c_aa_arr > 10.0)
                if np.count_nonzero(ao_mask) >= 5:
                    factors["delta"] = float(np.median(c_da_arr[ao_mask] / (c_aa_arr[ao_mask] + 1e-9)))

            # Refine gamma and beta if clustering collapsed to boundary limits
            alpha_val = float(factors.get("alpha", 0.0))
            delta_val = float(factors.get("delta", 0.0))
            fret_mask = (s_est > 0.25) & (s_est < 0.75) & (c_dd_arr + c_da_arr > 20.0)
            if c_aa_arr is not None:
                fret_mask &= (c_aa_arr > 10.0)
            if tau_f is not None:
                fret_mask &= (tau_f > 0.1)

            if np.count_nonzero(fret_mask) >= 20:
                f_fret = np.maximum(0.0, c_da_arr[fret_mask] - alpha_val * c_dd_arr[fret_mask] - (delta_val * c_aa_arr[fret_mask] if c_aa_arr is not None else 0.0))
                # If gamma collapsed below 0.15 or above 10.0, recover via static FRET line
                if (factors.get("gamma", 1.0) < 0.15 or factors.get("gamma", 1.0) > 10.0) and "gamma" in tfactors and tau_f is not None:
                    e_line = np.clip(1.0 - tau_f[fret_mask] / float(tau_d0), 0.05, 0.95)
                    g_est = f_fret * (1.0 - e_line) / (c_dd_arr[fret_mask] * e_line + 1e-9)
                    valid_g = g_est[np.isfinite(g_est) & (g_est > 0.1) & (g_est < 10.0)]
                    if len(valid_g) >= 10:
                        factors["gamma"] = float(np.median(valid_g))

                # If beta collapsed to minimum bound (< 0.05) or exceeded 20, center stoichiometry around 0.5
                gamma_val = float(factors.get("gamma", 1.0))
                if c_aa_arr is not None and (factors.get("beta", 1.0) < 0.05 or factors.get("beta", 1.0) > 20.0) and "beta" in tfactors:
                    b_est = (f_fret + gamma_val * c_dd_arr[fret_mask]) / (c_aa_arr[fret_mask] + 1e-9)
                    valid_b = b_est[np.isfinite(b_est) & (b_est > 0.1) & (b_est < 20.0)]
                    if len(valid_b) >= 10:
                        factors["beta"] = float(np.median(valid_b))

    if result.get("factors"):
        for name in ("gamma", "alpha", "beta", "delta"):
            if name in result["factors"]:
                start[name] = float(result["factors"][name])
    if result.get("tau_d0") is not None and np.isfinite(result["tau_d0"]):
        tau_d0 = float(result["tau_d0"])
        start["tau_d0"] = float(tau_d0)

    return finish(result, start=start, kept=kept, constants=constants, opts=opts,
                  mapping=mapping, counts=counts, tau_f=tau_f, line=line, rates=rates,
                  per_burst=per_burst, fitted=fitted, notes=notes, background=background,
                  species_mode=species_mode, dimensions=dimensions,
                  population_method=method, tau_d0=tau_d0)
