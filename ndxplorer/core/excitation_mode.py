"""Identify excitation mode from recorded burst-search provenance."""


def _distinct_windows(windows):
    if not isinstance(windows, dict):
        return False
    names = {str(key).lower(): value for key, value in windows.items()}
    if not {"prompt", "delayed"} <= names.keys():
        return False
    prompt, delayed = names["prompt"], names["delayed"]
    if not (isinstance(prompt, (list, tuple)) and isinstance(delayed, (list, tuple))
            and len(prompt) == len(delayed) == 2):
        return False
    try:
        p0, p1 = map(float, prompt)
        d0, d1 = map(float, delayed)
        return p0 < p1 and d0 < d1 and (p1 <= d0 or d1 <= p0)
    except (TypeError, ValueError):
        return False


def excitation_mode(provenance=None, columns=None):
    """Return ``pie``, ``alex``, ``single`` or ``None``.

    By provenance, it is clear what experiment it is:
    - ALEX: alternating laser excitation (period_s, alex_phase, or explicit 'alex')
    - PIE: pulsed interleaved excitation (micro-time windows with prompt & delayed, R|R detector)
    - single: single excitation / continuous wave (no R|R detector, no excitation alternation)
    """
    if isinstance(provenance, dict):
        explicit = provenance.get("excitation_mode") or provenance.get("experiment")
        if isinstance(explicit, str):
            exp_low = explicit.strip().lower()
            if "alex" in exp_low:
                return "alex"
            if "pie" in exp_low:
                return "pie"
            if "single" in exp_low or "cw" in exp_low:
                return "single"

        records = [item.get("settings") or {} for item in (provenance.get("artifacts") or {}).values()
                   if item.get("operation_type") == "burst_selection"]
        if not records and "operations" in provenance:
            op_settings = provenance["operations"].get("burst_selection")
            if isinstance(op_settings, dict):
                records = [op_settings]
        if records:
            record = records[0]
            setup = record.get("channel_settings") or {}
            phase = record.get("alex_phase") or setup.get("alex_phase") or {}
            if phase:
                try:
                    if float(phase.get("period_s") or 0) > 0 and _distinct_windows(phase.get("windows_s")):
                        return "alex"
                except (TypeError, ValueError):
                    pass
                return None  # conflicting or incomplete alternation evidence must not become PIE
            window_record = record.get("micro_time_windows") or {}
            windows = setup.get("windows") or window_record.get("windows") or {}
            detectors = setup.get("detectors") or record.get("detectors") or {}
            if _distinct_windows(windows) and "R|R" in detectors:
                return "pie"
            if setup and not windows and "R|R" not in detectors:
                return "single"

    if columns:
        cols_lower = {str(c).lower() for c in columns}
        has_aa = any("r|r" in c for c in cols_lower)
        has_pie_alex = any("s_g|g" in c or "s_r|g" in c for c in cols_lower)
        has_tau = any(c.startswith("tau") for c in cols_lower)
        if has_pie_alex or has_aa:
            return "pie" if has_tau else "alex"
        if any("g|g" in c for c in cols_lower) and any("r|g" in c for c in cols_lower) and not has_aa:
            return "single"

    return None


def equations_for_mode(equations, mode):
    """Suppress shipped formulas incompatible with a known excitation mode."""
    if mode not in ("pie", "alex", "single"):
        return list(equations or [])
    import re

    items = [(str(name).lower(), str(expression)) for equation in equations or []
             if isinstance(equation, dict) for name, expression in equation.items()]
    all_names = [n for n, _ in items]
    has_explicit_pie = any("(pie)" in n for n in all_names)
    has_explicit_alex = any("(alex)" in n for n in all_names)

    filtered = []
    dropped_names = set()
    for equation in equations or []:
        if not isinstance(equation, dict):
            filtered.append(equation)
            continue
        drop = False
        for name, expr in equation.items():
            name_low = str(name).lower()
            expr_low = str(expr).lower()
            if mode == "single":
                if "(pie)" in name_low or "(alex)" in name_low:
                    drop = True
                    break
                if any(ref in expr_low for ref in ("'s_r|r'", "'fy'", "'sy'", "'stoichiometry'")):
                    drop = True
                    break
                if name_low in {"proximity ratio", "fg", "fr", "sg", "sr", "sy", "sg/sr"} and any(k in expr_low for k in ("'s_g|g'", "'s_r|g'", "'s_r|r'")):
                    drop = True
                    break
            elif mode in ("pie", "alex"):
                if (mode == "pie" and "(alex)" in name_low) or (
                    mode == "alex" and "(pie)" in name_low
                ):
                    drop = True
                    break
                if mode == "pie" and not has_explicit_pie and "(pie)" in name_low:
                    drop = True
                    break
                if mode == "alex" and not has_explicit_alex and "(alex)" in name_low:
                    drop = True
                    break
                if name_low in {"proximity ratio", "fg", "fr"} and "number of photons" in expr_low:
                    drop = True
                    break
                if name_low in {"sg", "sr"} and "count rate (khz)" in expr_low:
                    drop = True
                    break
                if name_low == "sg/sr" and "number of photons" in expr_low:
                    drop = True
                    break
                if ((mode == "pie" and has_explicit_pie) or (mode == "alex" and has_explicit_alex)) and name_low in {"proximity ratio", "fret efficiency", "r_fret"}:
                    drop = True
                    break
        if drop:
            dropped_names.update(str(k).lower() for k in equation)
        else:
            filtered.append(equation)

    kept_names = {str(k).lower() for eq in filtered if isinstance(eq, dict) for k in eq}
    truly_dropped = dropped_names - kept_names

    while True:
        still_kept = []
        new_drops = False
        for eq in filtered:
            if not isinstance(eq, dict):
                still_kept.append(eq)
                continue
            drop = False
            for name, expr in eq.items():
                refs = {ref.lower() for ref in re.findall(r"'([^']+)'", str(expr))}
                if refs & truly_dropped:
                    drop = True
                    truly_dropped.add(str(name).lower())
                    new_drops = True
                    break
            if not drop:
                still_kept.append(eq)
        filtered = still_kept
        if not new_drops:
            break

    return filtered
