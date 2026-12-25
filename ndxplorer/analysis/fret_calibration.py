"""Accurate-FRET calibration of the loaded bursts: options, backend contract, report.

The calibration determines ndX's correction constants (γ, α, β, δ, the
backgrounds) from the measurement in the window rather than from typed-in
guesses, and adds the accurate per-burst columns. What is here is what both
windows need and neither should hold twice:

* :class:`CalibrationOptions` -- what the calibration may write, and how
  (``fret_calibration_options.view.json`` beside this module is its form, drawn
  by AutoForm in the Qt window and by :mod:`emtk.view_form` in the emtk app);
* the **backend contract**, :func:`calibrate`: burst columns and constants in,
  a result dict out. The window does the applying (see :func:`apply_result`),
  the backend only computes, so a window never hands its internals to the
  algorithm;
* :func:`report_text`, the report a finished calibration is read in.

The algorithm itself is not here: it is tttrlib's (``tttrlib.auto_calibrate``),
shared with ChiSurf, and :mod:`ndxplorer.analysis.fret_backend` is ndX's side
of it -- the default :func:`backend`. ChiSurf is optional throughout.
:func:`set_backend` installs another one (a test's).

Nothing here imports Qt or chisurf.
"""

from __future__ import annotations

import json
import logging
import pathlib
from typing import Any, Callable, Dict, List, Mapping, Optional

import numpy as np

from ..i18n import mark, tr

__all__ = [
    "CalibrationOptions",
    "FACTOR_ATTRS",
    "FACTOR_NAMES",
    "DIMENSION_ATTRS",
    "SPECIES_MODES",
    "OPTIONS_SPEC",
    "Backend",
    "backend",
    "set_backend",
    "unavailable_reason",
    "calibrate",
    "burst_columns",
    "apply_result",
    "report_text",
    "population_summary",
    "undetermined",
    "stored_warning",
    "uncertainties_were_written",
    "DEFAULT_METHOD",
    "METHOD_NAMES",
    "REMOVED_METHODS",
]

logger = logging.getLogger(__name__)

#: The options' form (an AutoForm view spec).
OPTIONS_SPEC = pathlib.Path(__file__).with_name("fret_calibration_options.view.json")

#: The Hellenkamp correction factors a calibration can write, in the order the
#: paper introduces them. ``r0`` is not a correction but travels with them,
#: because the distances depend on it.
FACTOR_NAMES = ("alpha", "beta", "gamma", "delta", "r0")

#: Factor name -> the option attribute holding whether it is applied.
FACTOR_ATTRS = {
    "alpha": "fit_alpha",
    "delta": "fit_delta",
    "gamma": "fit_gamma",
    "beta": "fit_beta",
    "r0": "fit_r0",
}


#: Gating dimension (``tttrlib.AFRET_DIMENSIONS``) -> the option attribute that
#: declares it. S and E are computed from the counts, so every measurement has
#: them; the others need a burst column (:func:`ndxplorer.analysis.fret_backend.dimension_columns`).
DIMENSION_ATTRS = {
    "S": "gate_S",
    "E": "gate_E",
    "tau_d": "gate_tau_d",
    "tau_a": "gate_tau_a",
    "r_d": "gate_r_d",
    "r_a": "gate_r_a",
}

#: The population-wise factor modes: ``off`` one global factor set (the
#: species model is not even tried), ``auto`` per population when the BIC
#: prefers it, ``on`` per population whenever the populations identify it.
SPECIES_MODES = ("off", "auto", "on")

#: The population finders of the gating dimensions, as a report names them
#: (tttrlib's ``population_method``).
METHOD_NAMES = {"hdbscan": "HDBSCAN", "gmm": "Gaussian mixture"}

#: The finder a window, a run and a setting without one take.
DEFAULT_METHOD = "hdbscan"

#: What ndX of 2026-11-21 to 2026-12-25 offered, and used by default, as
#: "Global likelihood". It minimised a hand-weighted sum of robust distances, and
#: its uncertainties, BICs and chi2 were constants in the program. A setting that
#: names it takes :data:`DEFAULT_METHOD`; a stored result of it is recognised by
#: :func:`stored_warning`.
REMOVED_METHODS = ("likelihood", "global", "global_likelihood", "global likelihood", "mle")

#: What a result is stored with since its numbers are all computed. Without it, a
#: calibration saved from :data:`_REVISION_SINCE` on is one of the versions
#: :func:`stored_warning` is about.
RESULT_REVISION = 2
_REVISION_SINCE = "2026-11-21"

#: The uncertainties every "Global likelihood" result carried.
_WRITTEN_UNCERTAINTIES = {"gamma": 0.01, "alpha": 0.005, "beta": 0.02, "delta": 0.005}


class CalibrationOptions:
    """The settings of one calibration run.

    The factors are a choice, and so is the route γ comes from. γ from a
    measurement's own populations is only as good as those populations, and
    somebody who determined γ properly on a reference sample wants α and δ
    fitted *around* it rather than replaced by a worse estimate. The
    calibration is still run in full whatever is chosen -- the report says
    what every factor came out as -- but only the selected ones are written.

    Parameters
    ----------
    donor_lifetime : float
        τ_D(0) in ns, normally the window's ``tauD0``.
    """

    def __init__(self, donor_lifetime: float = 4.0) -> None:
        #: Leakage of donor emission into the acceptor channel.
        self.fit_alpha: bool = True
        #: Direct excitation of the acceptor by the donor laser.
        self.fit_delta: bool = True
        #: Detection efficiency x quantum yield ratio.
        self.fit_gamma: bool = True
        #: Excitation flux / cross-section ratio of the two lasers.
        self.fit_beta: bool = True
        #: Förster radius. Not a correction factor; the distances depend on it.
        self.fit_r0: bool = False
        #: Where the detectors' background rates (Bg_G|G, Bg_R|G, Bg_R|R) come from:
        #: "run" the run's own background record (the default; the window falls
        #: back to "fixed" when the run has none), "buffer" a buffer measurement,
        #: "fixed" the window's Bg_<detector> parameters, "fit" the reference
        #: populations, "none" nothing.
        self.background: str = "run"
        #: The run of the container the bursts are of (``m.pto/<run>``), whose
        #: background record "run" reads; "" takes the newest.
        self.run: str = ""
        #: Smallest reference population accepted when fitting a background.
        self.min_population: int = 20
        #: Which route γ comes from.
        self.gamma_source: str = "auto"
        #: Combine the data estimates with the light-path priors.
        self.use_priors: bool = True
        #: Bootstrap resamples for the factor uncertainties (0 skips them).
        self.n_bootstrap: int = 50
        #: Donor-only lifetime τ_D(0), ns -- shapes the static FRET line.
        self.donor_lifetime: float = float(donor_lifetime)
        #: Linker width, Å.
        self.linker_sigma: float = 6.0
        #: Also add the accurate per-burst E / S / R_DA columns.
        self.inject_columns: bool = True
        #: Population-wise factors (γ per FRET population): "off", "auto", "on".
        self.species_factors: str = "auto"
        #: How the populations are found in more gating dimensions than S: "hdbscan"
        #: (HDBSCAN) or "gmm" (Gaussian mixture), :data:`METHOD_NAMES`.
        self.population_method: str = DEFAULT_METHOD
        #: The gating dimensions. S alone is the stoichiometry gating the
        #: calibration always had; any other one switches to the
        #: multidimensional mixture over all ticked ones (about ten times slower).
        self.gate_S: bool = True
        self.gate_E: bool = False
        self.gate_tau_d: bool = False
        self.gate_tau_a: bool = False
        self.gate_r_d: bool = False
        self.gate_r_a: bool = False
        #: Store the result in the measurement when it finishes. On by default
        #: and into the `.pto` container by default: a calibration determined
        #: from a measurement belongs beside that measurement's photons and
        #: burst table, not in a file next to it that a later copy leaves
        #: behind. Off writes nothing; the report window can still save.
        self.save_when_done: bool = True

    @staticmethod
    def spec() -> dict:
        """The options' view spec, parsed."""
        with open(OPTIONS_SPEC, encoding="utf-8") as handle:
            return json.load(handle)

    def factors(self) -> List[str]:
        """The factors the calibration may write, in the paper's order."""
        return [name for name, attr in FACTOR_ATTRS.items() if getattr(self, attr)]

    def dimensions(self) -> List[str]:
        """The gating dimensions for ``tttrlib.auto_calibrate``.

        ``[]`` -- the stoichiometry gating -- when S is the only one ticked (or
        none is): ``["S"]`` would run the multidimensional mixture over S alone,
        which is slower and not the gating the calibration's numbers were
        pinned with.
        """
        names = [name for name, attr in DIMENSION_ATTRS.items() if getattr(self, attr)]
        return [] if names in ([], ["S"]) else names

    def as_kwargs(self) -> dict:
        """The options as keyword arguments of a calibration run."""
        mode = str(self.species_factors).lower()
        return {
            "factors": self.factors(),
            "background": str(self.background),
            "run": str(self.run or ""),
            "min_population": int(self.min_population),
            "gamma_source": str(self.gamma_source),
            "use_priors": bool(self.use_priors),
            "n_bootstrap": int(self.n_bootstrap),
            "donor_lifetime": float(self.donor_lifetime),
            "linker_sigma": float(self.linker_sigma),
            "inject_columns": bool(self.inject_columns),
            "species_factors": mode if mode in SPECIES_MODES else "auto",
            "dimensions": self.dimensions(),
            "population_method": str(self.population_method or DEFAULT_METHOD).lower(),
        }

    def save_requested(self) -> bool:
        """Whether the finished calibration should be stored automatically."""
        return bool(self.save_when_done)


# ------------------------------------------------------------------ backend
#: ``backend(columns, constants, options, *, container="", progress=None) -> dict``.
Backend = Callable[..., dict]

_BACKEND: Dict[str, Any] = {"fn": None}

#: Why no calibration can run, when no backend is installed.
NO_BACKEND = mark("Accurate FRET needs tttrlib's FRET calibration (tttrlib.auto_calibrate), "
                  "which this tttrlib does not have.")


def set_backend(fn: Optional[Backend]) -> None:
    """Install the function that computes a calibration (``None`` removes it)."""
    _BACKEND["fn"] = fn


def backend() -> Optional[Backend]:
    """The installed backend: the one :func:`set_backend` put in, else ndX's own
    (:func:`ndxplorer.analysis.fret_backend.calibrate_columns`, computed by
    tttrlib), else ``None`` when tttrlib lacks the calibration."""
    if _BACKEND["fn"] is None:
        try:
            from .fret_backend import calibrate_columns
        except Exception:  # noqa: BLE001 - a tttrlib without auto_calibrate
            logger.warning("no FRET calibration backend: tttrlib's calibration "
                           "could not be imported", exc_info=True)
            return None
        _BACKEND["fn"] = calibrate_columns
    return _BACKEND["fn"]


def unavailable_reason() -> str:
    """Why a calibration cannot run here, or ``""`` when it can."""
    return "" if backend() is not None else NO_BACKEND


def calibrate(columns: Mapping[str, np.ndarray], constants: Mapping[str, float],
              options: CalibrationOptions, *, container: str = "",
              progress: Optional[Callable[[int, int, str], bool]] = None) -> dict:
    """Determine the correction constants from the loaded bursts.

    The contract every backend keeps, and the only thing a window calls.

    Parameters
    ----------
    columns : mapping of str to ndarray
        The burst table's numeric columns (:func:`burst_columns`). The
        backend recognises the channels itself (``Number of Photons
        (G|G)``…).
    constants : mapping of str to float
        The window's constants as they stand: the starting point, and what
        every factor the options hold keeps.
    options : CalibrationOptions
        What may be written, and how.
    container : str, optional
        The `.pto` the bursts came from, for ``background="run"`` / ``"buffer"``.
    progress : callable, optional
        ``progress(step, total, message) -> bool``; ``False`` stops the run.

    Returns
    -------
    dict
        ``{"ok": False, "error": str}``, or ``{"ok": True, ...}`` with

        ``constants``
            ndX constant name -> value, what the window is to hold;
        ``before``
            the same names -> the value the window held;
        ``new_columns``
            column name -> per-burst array, the accurate columns to add
            (empty when ``options.inject_columns`` is off);
        ``injected``
            their names, in order;
        ``factors``, ``uncertainties``
            every factor as determined, and its standard error (NaN: not
            computed); ``estimated`` says which ones the data determined;
        ``determined``, ``held``, ``applied_factors``
            what each factor came out as, which ones were held at the
            window's value, and which were written;
        ``populations``
            one dict per FRET population (``label``, ``n``, ``E``,
            ``sigma_E``, ``S``, ``distance``…);
        ``background``, ``background_fitted``, ``background_per_burst``
            where the backgrounds came from;
        ``columns``
            which burst column each channel role was read from;
        ``report``
            the calibration's own text.
    """
    fn = backend()
    if fn is None:
        return {"ok": False, "error": NO_BACKEND}
    try:
        result = fn(dict(columns), dict(constants), options, container=container,
                    progress=progress)
    except Exception as exc:  # noqa: BLE001 - reported, the window goes on
        logger.exception("the FRET calibration failed")
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    result = dict(result or {})
    result.setdefault("ok", False)
    if result["ok"]:
        result.setdefault("new_columns", {})
        result.setdefault("injected", list(result["new_columns"]))
    return result


def burst_columns(data_source) -> Dict[str, np.ndarray]:
    """The numeric columns of a data source, as ``{name: float array}``.

    A column holding no finite value (a text column reads as all NaN) is left
    out.
    """
    if data_source is None:
        return {}
    columns: Dict[str, np.ndarray] = {}
    for name in data_source.parameter_names:
        values = data_source.column_values(name)
        if values is not None and values.size and np.any(np.isfinite(values)):
            columns[str(name)] = np.asarray(values, dtype=float)
    return columns


def apply_result(result: Mapping[str, Any], *, write_constants: Callable[[dict], None],
                 data_source=None,
                 write_vector: Optional[Callable[[str, dict], None]] = None) -> List[str]:
    """Write a successful result into a window: new columns, constants, vectors.

    The window says how its constants are written (*write_constants*: the Qt
    window's parameter table, the emtk app's constants mapping); the columns
    go into its :class:`~ndxplorer.core.data_source.DataSource`. A result
    carrying species-specific factors has ``"vectors"``: per factor name
    ``{"values", "populations", "uncertainties", "default", "column", "codes",
    "probabilities"}`` (the arguments of the constants' ``set_vector``), handed
    to *write_vector* after the scalar constants, so the per-burst population
    column and probability columns it names already exist.

    Returns
    -------
    list of str
        The columns added.
    """
    added: List[str] = []
    if data_source is not None:
        for name, values in dict(result.get("new_columns") or {}).items():
            data_source.set_column(str(name), np.asarray(values, dtype=float))
            added.append(str(name))
    from ..settings.defaults import RETIRED
    retired = {n for _day, names in RETIRED.values() for n in names}
    constants = {str(k): float(v) for k, v in dict(result.get("constants") or {}).items() if str(k) not in retired}
    if constants:
        write_constants(constants)
    if write_vector is not None:
        for name, vector in dict(result.get("vectors") or {}).items():
            write_vector(str(name), dict(vector))
    return added


def uncertainties_were_written(document: Optional[Mapping[str, Any]]) -> bool:
    """Whether a stored calibration is of :data:`REMOVED_METHODS`.

    Its report names the method, and its uncertainties are the same four
    numbers in every measurement: constants of the program.
    """
    doc = dict(document or {})
    errors = dict(doc.get("uncertainties") or {})
    return (str(doc.get("population_method") or "").lower() in REMOVED_METHODS
            or "(global likelihood)" in str(doc.get("report") or "")
            or all(errors.get(k) == v for k, v in _WRITTEN_UNCERTAINTIES.items()))


def stored_warning(document: Optional[Mapping[str, Any]]) -> str:
    """What is wrong with a stored calibration (its payload), or ``""``.

    * Written by the removed "Global likelihood"
      (:func:`uncertainties_were_written`).
    * Written from 2026-11-21 on by a version that read a burst without a fitted
      lifetime as 0 ns, from a table with lifetimes.
    """
    doc = dict(document or {})
    if uncertainties_were_written(doc):
        return tr("This calibration was made with 'Global likelihood', a method that ndX no longer "
                  "has. Its uncertainties and its model selection (BIC, chi2) were not computed "
                  "from the data, and its factors are biased, β most of all. Calibrate again.")
    if (not doc.get("revision") and str(doc.get("saved_utc") or "") >= _REVISION_SINCE
            and dict(doc.get("columns") or {}).get("tau_f")):
        return tr("This calibration was made by a version that took bursts without a fitted "
                  "lifetime for bursts of 0 ns. γ from the lifetime and γ per population can be "
                  "too low. Calibrate again.")
    return ""


# ------------------------------------------------------------------- report
def undetermined(result: Mapping[str, Any]) -> List[str]:
    """The factors this measurement did not determine: they stayed where they started.

    β of a single FRET population is not among them: it is set so that the
    population has S = 0.5, which the report says.
    """
    estimated = dict(result.get("estimated") or {})
    centred = any("S = 0.5" in line for line in str(result.get("report") or "").splitlines())
    return [n for n in ("alpha", "delta", "gamma", "beta")
            if estimated.get(n) is False and not (n == "beta" and centred)]


def _bic(value) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{value:.2f}" if np.isfinite(value) else "—"


def population_summary(result: Mapping[str, Any]) -> List[str]:
    """What the population-wise factor test decided, and which vectors were written.

    Lines for the report: the mode, the gating dimensions, the model the BIC
    selected (shared or per population) with both BICs, whether the
    per-population model was identifiable at all, and the vector constants
    written (``gamma[FRET 1]``…). Empty for a result without the test (an
    older result, or a loaded calibration).
    """
    mode = result.get("species_mode")
    if mode is None:
        return []
    labels = {"off": tr("off (one global factor set)"), "auto": tr("auto (the BIC decides)"),
              "on": tr("on (per population whenever identifiable)")}
    dims = list(result.get("dimensions") or [])
    gating = tr("Gating dimensions: {dims}").format(
        dims=", ".join(dims) if dims else tr("S (stoichiometry gating)"))
    if dims:
        # by what found them: HDBSCAN falls back to the mixture when it finds none
        found = {"hdbscan": "hdbscan", "mixture_nd": "gmm"}.get(
            str(result.get("gating") or ""), str(result.get("population_method") or ""))
        if found in METHOD_NAMES:
            gating += " — " + tr("populations found by {method}").format(
                method=METHOD_NAMES[found])
    lines = [tr("Mode: {mode}").format(mode=labels.get(str(mode), mode)), gating]
    ms = dict(result.get("model_selection") or {})
    if mode == "off":
        lines.append(tr("Model selection: not run — scalar factors only"))
    elif not ms:
        lines.append(tr("Model selection: not run (no acceptor-excitation channel or no FRET "
                        "population)"))
    else:
        selected = tr("per population") if ms.get("selected") == "species" else tr("shared")
        if ms.get("forced"):
            selected = tr("per population (forced; the BIC preferred shared)")
        lines.append(tr("Model selection: {selected} — BIC shared {bic_shared}, per population "
                        "{bic_species}").format(selected=selected,
                                                bic_shared=_bic(ms.get("bic_shared")),
                                                bic_species=_bic(ms.get("bic_species"))))
        lines.append(tr("Identifiable: yes") if ms.get("identifiable") else
                     tr("Identifiable: no — per-population γ needs, for every FRET population, "
                        "a donor lifetime that puts it on the static FRET line "
                        "(0.05 < E < 0.95), and at least two populations"))
        if ms.get("held"):
            lines.append(tr("γ is held fixed: no per-population γ was written"))
    vectors = dict(result.get("vectors") or {})
    if vectors:
        written = []
        for name, vector in vectors.items():
            if name == "gG/gR" and "gamma" in vectors:
                continue  # the same factor, as the equations read it
            sigmas = list(vector.get("uncertainties") or [])
            for i, (population, value) in enumerate(zip(vector.get("populations") or [],
                                                        vector.get("values") or [])):
                sigma = sigmas[i] if i < len(sigmas) else None
                text = f"{name}[{population}] = {float(value):.4f}"
                if sigma is not None and np.isfinite(float(sigma)):
                    text += f" ± {float(sigma):.4f}"
                written.append(text)
        lines.append(tr("Vector constants written: {vectors}").format(vectors=", ".join(written)))
        lines.append(tr("(Parameters tab; right-click a vector > Make scalar to go back to "
                        "one value)"))
    elif mode != "off":
        lines.append(tr("Vector constants written: none — scalar factors only"))
    return lines


def report_text(result: Mapping[str, Any]) -> str:
    """The whole report of a finished calibration, as the report window shows it.

    The calibration's own text, then the constants before -> after, what was
    held fixed (and what this measurement would have given), where the
    backgrounds came from, and the columns added.
    """
    before = dict(result.get("before") or {})
    lines = [str(result.get("report") or "")]
    kept = undetermined(result)
    if kept:
        lines += ["", tr("Not determined by this measurement, kept as before: {factors}").format(
            factors=", ".join(kept))]
    lines += ["", tr("ndX constants:")]
    lines += [
        f"  {name}: {before.get(name)!s} → {float(value):.4f}"
        for name, value in dict(result.get("constants") or {}).items()
    ]
    # What was deliberately not written, and what it would have been. A factor
    # held fixed is a decision, and the number it was held against is the only
    # way to judge whether it was a good one.
    held = dict(result.get("held") or {})
    if held:
        determined = dict(result.get("determined") or {})
        lines += ["", tr("Held fixed (not calibrated):")]
        lines += [
            "  " + tr("{name}: kept {value}").format(name=name, value=f"{float(value):.4f}")
            + (" — " + tr("this measurement would have given {value}").format(
                value=f"{float(determined[name]):.4f}") if name in determined else "")
            for name, value in held.items()
        ]
    per_burst = list(result.get("background_per_burst") or [])
    fitted = dict(result.get("background_fitted") or {})
    source = result.get("background")
    used = ", ".join(f"{k} {float(v):.3g}" for k, v in dict(result.get("constants") or {}).items()
                     if str(k).startswith("Bg_"))
    if source == "fit":
        lines += [
            "",
            tr("Background, fitted from the reference populations: {values}").format(
                values=", ".join(f"{k} = {float(v):.2f}" for k, v in fitted.items()))
            if fitted else
            tr("Background: the reference populations were too small to fit one — the "
               "window's constants were used"),
        ]
    elif source in ("run", "buffer"):
        where = tr("the run's record") if source == "run" else tr("the buffer measurement")
        lines += [
            "",
            tr("Background: {where} ({values} kHz) × burst duration").format(
                where=where, values=used)
            if per_burst else
            tr("Background: no {where} — the window's Bg_<detector> were used").format(
                where=where),
        ]
    elif source == "fixed":
        lines += ["", tr("Background: the window's Bg_<detector> ({values} kHz) × burst "
                         "duration").format(values=used)]
    elif source == "none":
        lines += ["", tr("Background: none (set to zero)")]
    summary = population_summary(result)
    if summary:
        lines += ["", tr("Population-wise factors:")] + [f"  {line}" for line in summary]
    if result.get("injected"):
        lines += ["", tr("New columns: {columns}").format(columns=", ".join(result["injected"]))]
    return "\n".join(lines)
