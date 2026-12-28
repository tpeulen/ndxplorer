"""Channel backgrounds for the accurate-FRET calibration and ndX's ``Bg_<detector>``.

A background only ever enters the correction as ``counts - background``, and a
burst's background is a **rate** times its **duration** -- a 4 ms burst carries
four times the background of a 1 ms one. Everything here therefore holds rates
(kHz, what ndX's ``Bg_<detector>`` constants hold, one per detector of the
setup: ``Bg_G|G``, ``Bg_R|G``, ``Bg_R|R``) and derives per-burst counts as rate x
the burst's ``Duration (ms)`` (kHz x ms = photons).

* :func:`stored_background` -- what the Burst Analysis pipeline stored for the
  run the bursts are of, read with tttrlib (:mod:`ndxplorer.io.container`), in
  this order per detector: a **buffer** measurement's rate (the container's
  calibration report), the run's own background (``<run>/background``: the
  strict selection of background photons around its bursts), the container's
  ``background`` table (the inter-photon tail of all photons, Background step).
  When the run's record says that its background was not determined, the last
  does not take its place (:func:`undetermined_background`);
* :func:`fitted_background` -- from the measurement's own reference
  populations, when nobody knows the background.

Nothing here imports Qt or ChiSurf.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np

from ..core.detector_names import ACCEPTOR, ACCEPTOR_DIRECT, DONOR, canonical, spellings
from ..i18n import tr

__all__ = ["background_constant", "background_sources", "SOURCES", "burst_durations_ms", "fitted_background",
           "measured_background", "stored_background", "stored_rates",
           "stored_background_constants", "undetermined_background", "BACKGROUND_CONSTANTS", "BACKGROUND_ROLES",
           "ROLE_TO_BG", "RUN_BACKGROUND", "REPORT_NAME"]

#: Detector name (``emission|excitation``) -> the channel role of the calibration.
BACKGROUND_ROLES = {DONOR: "i_dd", ACCEPTOR: "i_da", ACCEPTOR_DIRECT: "i_aa"}


def background_constant(detector: str) -> str:
    """ndX's constant for *detector*'s background rate: ``Bg_<detector>`` (``Bg_G|G``)."""
    return f"Bg_{canonical(detector)}"


#: The two-colour detectors' constants (the calibration's three channels).
BACKGROUND_CONSTANTS = {d: background_constant(d) for d in (DONOR, ACCEPTOR, ACCEPTOR_DIRECT)}

#: Channel role -> the calibration's background factor.
ROLE_TO_BG = {"i_dd": "bg_dd", "i_da": "bg_da", "i_aa": "bg_aa"}

#: A run's background table (``<run>/background``), as ChiSurf's
#: ``chisurf.core.fio.fluorescence.run_background`` writes it.
RUN_BACKGROUND = "background"

#: The calibration report of Burst Analysis' Data Selection (its buffer rates).
REPORT_NAME = "burst_calibration"


def burst_durations_ms(table: Mapping[str, np.ndarray], detector: str = ""):
    """The bursts' durations in ms: the time each burst's background accumulates over.

    The burst's ``Duration (ms)`` -- the window every detector's photons of the
    burst were counted in -- for every detector. A detector's own ``Duration
    (<det>) (ms)`` is the span between its first and last photon (0 for a single
    photon, -1 for none), a statistic of the photons rather than a time, and is
    read only from a table without the burst's duration.
    """
    if "Duration (ms)" in table:
        return np.asarray(table["Duration (ms)"], dtype=float)
    for name in [f"Duration ({d}) (ms)" for d in spellings(detector)] if detector else []:
        if name in table:
            return np.asarray(table[name], dtype=float)
    return None


def fitted_background(i_dd, i_da, i_aa, split, *, durations=None,
                      min_population: int = 20) -> Dict[str, float]:
    """Channel background **rates** (kHz) estimated from the reference populations.

    In an acceptor-only burst the donor channel measures only background
    (``bg_dd``); in a donor-only burst the acceptor-excitation channel does
    (``bg_aa``). ``bg_da`` comes from fitting ``I_DA = alpha I_DD + bg_da T``
    over the donor-only bursts: the duration is a regressor, which is what
    separates background from leakage. Medians of per-burst rates, because
    these populations are the ones the mixture is least sure of.

    Parameters
    ----------
    i_dd, i_da, i_aa : array_like
        Channel counts; ``i_aa`` may be ``None``.
    split : mapping
        The population split of a calibration (``donor_only``/``acceptor_only``
        boolean masks).
    durations : array_like, optional
        Per-burst durations in ms; without them nothing can be estimated.
    min_population : int
        Smallest population accepted; below it the channel is left out.

    Returns
    -------
    dict
        ``{"bg_dd", "bg_da", "bg_aa"}`` for the channels that could be
        estimated, never negative.
    """
    out: Dict[str, float] = {}
    if split is None or durations is None:
        return out
    get = (lambda k: split.get(k, [])) if isinstance(split, Mapping) else \
        (lambda k: getattr(split, k, []))
    dt = np.asarray(durations, dtype=float)
    donor_only = np.asarray(get("donor_only"), dtype=bool)
    acceptor_only = np.asarray(get("acceptor_only"), dtype=bool)
    dd = np.asarray(i_dd, dtype=float)
    da = np.asarray(i_da, dtype=float)
    aa = None if i_aa is None else np.asarray(i_aa, dtype=float)
    if dt.size != dd.size:
        return out

    def rate(counts, mask):
        good = mask & np.isfinite(counts) & np.isfinite(dt) & (dt > 0)
        if int(good.sum()) < min_population:
            return None
        return float(max(0.0, np.median(counts[good] / dt[good])))

    if acceptor_only.size == dd.size:
        value = rate(dd, acceptor_only)
        if value is not None:
            out["bg_dd"] = value
    if aa is not None and donor_only.size == aa.size:
        value = rate(aa, donor_only)
        if value is not None:
            out["bg_aa"] = value
    if donor_only.size == dd.size and int(donor_only.sum()) >= min_population:
        x, y, t = dd[donor_only], da[donor_only], dt[donor_only]
        finite = np.isfinite(x) & np.isfinite(y) & np.isfinite(t) & (t > 0)
        if int(finite.sum()) >= min_population and np.ptp(x[finite]) > 0 and np.ptp(t[finite]) > 0:
            design = np.column_stack([x[finite], t[finite]])
            solution, *_ = np.linalg.lstsq(design, y[finite], rcond=None)
            out["bg_da"] = float(max(0.0, solution[1]))
    return out


#: The text columns of a background table.
_TEXT = ("Detector", "Source")


def _table(handle, uid) -> Optional[Dict[str, Any]]:
    """Object *uid* as ``{column: values}`` (lists of str for the text columns), or ``None``."""
    from ..io.container import read_store

    store = read_store(handle, uid)
    if store is None:
        return None
    out: Dict[str, Any] = {}
    for i in range(store.n_columns()):
        column = store.column(i)
        name = column.name()
        out[name] = ([column.string_at(r) for r in range(store.n_rows())] if name in _TEXT
                     else np.asarray(column.numpy()))
    return out


def _rates(table: Optional[Mapping[str, Any]]) -> Dict[str, Tuple[float, str, float]]:
    """``{detector: (kHz, source, seconds)}`` of a ``Detector``/``Rate`` table."""
    if not table or "Detector" not in table or "Rate" not in table:
        return {}
    rates = np.asarray(table["Rate"], dtype=float)
    sources = table.get("Source")
    seconds = table.get("Seconds")
    out = {}
    for row, detector in enumerate(table["Detector"]):
        source = str(sources[row]) if sources is not None else ""
        time = float(np.asarray(seconds, dtype=float)[row]) if seconds is not None else float("nan")
        out[canonical(str(detector))] = (float(rates[row]), source, time)
    return out


def _report_buffer(handle, run: str = "") -> Tuple[Dict[str, float], str]:
    """The buffer rates (``{detector: kHz}``) and files of the calibration report, if any: the
    run's (``<run>/burst_calibration``), else the measurement's."""
    import tttrlib

    objects = list(handle.objects())
    own = [o for o in objects if run and o.name == f"{run}/{REPORT_NAME}"]
    for obj in own + [o for o in reversed(objects) if o.name == REPORT_NAME]:
        try:
            report = json.loads(tttrlib.pto_read_blob(handle, obj.uid).decode("utf-8"))
        except Exception:  # noqa: BLE001
            continue
        buffer = report.get("buffer") or {}
        rates = {canonical(str(d)): float(v.get("B_kHz")) for d, v in (buffer.get("rates") or {}).items()
                 if isinstance(v, Mapping) and v.get("B_kHz") is not None}
        files = ", ".join(str(f).rsplit("/", 1)[-1] for f in buffer.get("files") or [])
        return {d: v for d, v in rates.items() if np.isfinite(v)}, files
    return {}, ""


#: The background sources a calibration can take its rates from, in the order a
#: window prefers them: the run's own record, a buffer measurement, the window's
#: ``Bg_<detector>`` constants, a fit to the reference populations, nothing.
SOURCES = ("run", "buffer", "fixed", "fit", "none")


def _run_records(handle, run: str) -> list:
    """The background records of *run* (of any run when empty), the newest last."""
    wanted = f"{run}/{RUN_BACKGROUND}" if run else ""
    return [o for o in handle.objects()
            if (o.name == wanted if run else str(o.name).endswith("/" + RUN_BACKGROUND))]


def _why_undetermined(handle, uid: int) -> str:
    """Why the record *uid* holds no background; ``""`` when it holds one.

    ChiSurf writes the reason as ``warning`` into the settings of the record. Versions before
    28 December 2026 stored rates beside such a warning, counted over a fraction of a second:
    these are no background either.
    """
    import tttrlib

    try:
        settings = json.loads(tttrlib.pto_tag(handle, uid, "_mmfdb_operation.settings_json", "")
                              or "{}")
    except ValueError:
        return ""
    return str(settings.get("warning") or "") if isinstance(settings, Mapping) else ""


def undetermined_background(container: str, run: str = "") -> str:
    """Why the background of *run* could not be determined around its bursts; ``""`` when it was,
    or when nobody tried.

    Raises
    ------
    OSError
        When the container cannot be opened.
    """
    from ..io.container import open_container

    with open_container(container) as handle:
        records = _run_records(handle, run)
        return _why_undetermined(handle, records[-1].uid) if records else ""


def background_sources(container: str, run: str = "", fallback: bool = True
                       ) -> Dict[str, Dict[str, Tuple[float, str, str]]]:
    """Every background the container stores for *run*, by source.

    ``{"run": {detector: (kHz, note, source)}, "buffer": {...}, "photons": {...}}``
    (``source``: the record's own word for it, ``"buffer"``, ``"inter-photon times"``):

    * ``run`` -- the run's own record ``<run>/background`` (its ``Source``: the
      strict selection of background photons around the run's bursts, or what
      Burst MLE took); with no *run*, the newest such record; a detector the
      record lacks (a container written before runs kept one) takes the
      measurement's ``photons`` rate (unless *fallback* is off, or the record says
      that the background was not determined: then ``run`` is empty);
    * ``buffer`` -- a buffer measurement's rate (Data Selection's Buffer row, in
      the run's calibration report ``<run>/burst_calibration``, else the
      container's);
    * ``photons`` -- the container's ``background`` table (the exponential tail
      of all photons' inter-photon times, Background step).

    A rate that is not finite is left out: "not measured" is not "measured as
    nothing".

    Raises
    ------
    OSError
        When the container cannot be opened.
    """
    from ..io.container import open_container

    with open_container(container) as handle:
        objects = list(handle.objects())
        buffer, files = _report_buffer(handle, run)
        runs = _run_records(handle, run)
        undetermined = bool(runs and _why_undetermined(handle, runs[-1].uid))
        own = _rates(_table(handle, runs[-1].uid)) if runs and not undetermined else {}
        flat = {}
        for obj in reversed(objects):
            if obj.name == RUN_BACKGROUND:
                flat = _rates(_table(handle, obj.uid))
                if flat:
                    break
    run_name = (runs[-1].name.rsplit("/", 1)[0] if runs else run) or ""
    out: Dict[str, Dict[str, Tuple[float, str, str]]] = {"run": {}, "buffer": {}, "photons": {}}
    for detector, rate in buffer.items():
        out["buffer"][detector] = (rate, tr("{rate} kHz: the buffer measurement {files}").format(
            rate=f"{rate:.4g}", files=files).strip(), "buffer")
    for detector, (rate, source, seconds) in own.items():
        if not np.isfinite(rate):
            continue
        where = (tr("{rate} kHz: the strict selection of background photons around the bursts of "
                    "{run}").format(rate=f"{rate:.4g}", run=run_name)
                 if source in ("strict selection", "strict", "") else
                 tr("{rate} kHz: {source}, stored with {run}").format(
                     rate=f"{rate:.4g}", source=source, run=run_name))
        if np.isfinite(seconds):
            where += tr(" ({seconds} s of background)").format(seconds=f"{seconds:.3g}")
        out["run"][detector] = (rate, where, source or "strict selection")
    for detector, (rate, _source, _seconds) in flat.items():
        if np.isfinite(rate):
            out["photons"][detector] = (rate, tr(
                "{rate} kHz: the inter-photon times of all photons of the measurement "
                "(Background step; not a strict selection)").format(rate=f"{rate:.4g}"),
                "inter-photon times")
    # A run written before runs kept their own record: the measurement's Background step.
    for detector, value in (out["photons"].items() if fallback and not undetermined else ()):
        out["run"].setdefault(detector, value)
    return out


def stored_background(container: str, run: str = "") -> Dict[str, Dict[str, Any]]:
    """The background the pipeline stored for *run*: ``{detector: {"rate", "source", "note"}}``.

    Per detector, the first of a **buffer** measurement's rate, the run's own
    record, and the inter-photon times of all photons
    (:func:`background_sources`). ``note`` says, in words, where the rate came
    from (the Parameters tooltip).

    A run whose record says that its background was not determined has a buffer's rates or none:
    molecules are then in the focus nearly all the time, and the inter-photon times of all photons
    give several times the background.

    Raises
    ------
    OSError
        When the container cannot be opened.
    """
    sources = background_sources(container, run, fallback=False)
    out: Dict[str, Dict[str, Any]] = {}
    unasked = () if undetermined_background(container, run) else ("run", "photons")
    for key in ("buffer", *unasked):
        for detector, (rate, note, source) in sources[key].items():
            out.setdefault(detector, {"rate": rate, "source": source, "note": note})
    return out


def stored_rates(container: str, run: str = "") -> Dict[str, float]:
    """The stored background of *run* as ``{detector: kHz}`` (:func:`stored_background`).

    Raises
    ------
    OSError
        When the container cannot be opened.
    """
    return {d: float(v["rate"]) for d, v in stored_background(container, run).items()}


def stored_background_constants(container: str, run: str = "") -> Dict[str, float]:
    """The stored rates as ndX constants (``Bg_<detector>``, kHz); ``{}`` when none."""
    try:
        rates = stored_rates(container, run)
    except Exception:  # noqa: BLE001
        logging.debug("could not read a background from %s", container, exc_info=True)
        return {}
    return {background_constant(d): float(v) for d, v in rates.items() if np.isfinite(v)}


def is_count_rate(column: str) -> bool:
    """Whether the intensity *column* is a rate (kHz) rather than photons per burst.

    A rate takes the background rate off as it is, a photon number the rate times the burst's
    duration. The unit decides, not the name in front of it: a table has both
    ``S prompt G|G (kHz)`` and ``S prompt G|G (photons)``. Without a unit, the names of the
    equations' own intensities (``S_G|G``, ...) are rates.
    """
    name = str(column).split(" | ", 1)[0].strip().lower()
    if "photons" in name:
        return False
    return "khz" in name or "rate" in name or name in ("s_g|g", "s_r|g", "s_r|r")


def measured_background(table: Mapping[str, np.ndarray], container: str,
                        run: str = "", source: str = "run",
                        mapping: Optional[Mapping[str, str]] = None
                        ) -> Tuple[Dict[str, np.ndarray], Dict[str, float], str]:
    """Per-burst background counts from the rates stored in the measurement.

    *source* is ``"run"`` (the run's own record ``<run>/background``) or
    ``"buffer"`` (a buffer measurement's rates); see :func:`background_sources`.

    Returns
    -------
    tuple
        ``(counts, rates, note)``: ``{role: per-burst counts}``,
        ``{"bg_dd"|"bg_da"|"bg_aa": kHz}``, and a note saying why nothing was
        read (empty when something was).
    """
    if not container:
        return {}, {}, tr("the bursts carry no container, so no stored background")
    try:
        rates = {d: v[0] for d, v in background_sources(container, run)[source].items()}
    except Exception:  # noqa: BLE001
        logging.debug("could not read a background from %s", container, exc_info=True)
        return {}, {}, tr("could not read a background from {container}").format(
            container=container)
    if not rates:
        reason = undetermined_background(container, run) if source == "run" else ""
        return {}, {}, (tr("the background of the run was not determined: {reason}").format(
                            reason=reason) if reason else
                        tr("the run stores no background record") if source == "run" else
                        tr("the measurement has no buffer measurement"))
    counts: Dict[str, np.ndarray] = {}
    out_rates: Dict[str, float] = {}
    for detector, role in BACKGROUND_ROLES.items():
        value: Optional[float] = rates.get(detector)
        if value is None or not np.isfinite(value):
            continue
        out_rates[ROLE_TO_BG[role]] = float(value)
        col_name = str((mapping or {}).get(role, ""))
        if is_count_rate(col_name):
            counts[role] = float(value)
            continue
        durations = burst_durations_ms(table, detector)
        if durations is None:
            continue
        counts[role] = np.clip(value * durations, 0.0, None)  # kHz x ms = counts
    return counts, out_rates, ""
