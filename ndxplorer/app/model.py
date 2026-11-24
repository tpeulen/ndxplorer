"""What the emtk app shows, as plain data, and the computation behind it.

:class:`ExplorerModel` holds the loaded table, the three axes, the gate list,
the colour settings and the histograms computed from them. It knows nothing
about drawing: the frame (:mod:`ndxplorer.app.frame`) reads it and calls its
methods, and a test drives it the same way without a window.

It is also the *model* the panels' ``view.json`` specs bind to, in AutoForm's
sense: a ``value`` section reads and writes an attribute (``x_bins_1d``), a
``choice`` reads ``options_source`` (``parameter_names``), a button calls a
method (``auto_x``), and :meth:`enabled` says which controls are usable.

Every computation is the one the Qt window uses -- the reader, the data
manager's mask, :func:`~ndxplorer.utils.histogram_computation.compute_histograms`,
:mod:`ndxplorer.core.gates`, the colour limits in
:mod:`ndxplorer.core.histograms`. The model only decides *when*: a change marks
it dirty, and the next frame recomputes once, however many changes arrived.
That is the Qt window's 40 ms request batching, without a timer.
"""

from __future__ import annotations

import math
import os
import pathlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..core.data import DataManager, MaskState
from ..core.data_source import DataSource
from ..core.detector_names import to_names
from ..core.gates import GateList
from ..i18n import tr
from ..core.histograms import auto_contrast_limits, colour_limits, display_counts
from ..logging_config import logging
from ..utils.axis_helpers import robust_axis_range, settings_for_axis
from ..utils.histogram_computation import Axis, HistogramAxes, compute_histograms

__all__ = ["AxisState", "ExplorerModel", "Histograms", "find_parameter"]


#: Anisotropy columns of the burst and pixel fits: ``r Scatter (G|G)``, ``r Experimental S0 (G|G)``,
#: ``r0 (G|G)``, ``rho (G|G)``, ``rS``, ``r_scatter`` -- an ``r`` word, not ``R|R ...`` or ``R_FRET``.
_ANISOTROPY = re.compile(r"^(r0|rho|rs|r[ _](scatter|experimental|exp)|r)(\b|$)(?!\|)")
#: Signal columns ndX and the setup name per detector: ``S_G|G``, ``S_R|R (kHz)``, ``Sg``, ``Fy``, ``F_G|G``.
_SIGNAL = re.compile(r"^[sf](_[a-z]\|[a-z]|[gry])(\b|$|\s)")
#: Quality columns: the fits' 2I* deviance and its P+2S check, chi², the scatter flag, the burst search confidence.
_QUALITY = ("2i*", "chi2", "chi²", "χ²", "chisq", "likelihood", "bifl scatter?", "confidence", "quality")


def parameter_category(name: str) -> tuple[int, str]:
    """A display group for an existing feature; its stored name is unchanged."""
    text = str(name).lower()
    if "anisotrop" in text or _ANISOTROPY.match(text):
        return 3, "🟠 Anisotropy"
    if any(word in text for word in _QUALITY):
        return 5, "🔴 Quality"
    if text.startswith("e_") or any(word in text for word in ("fret", "proximity", "stoichiometry", "sapp")):
        return 2, "🟢 FRET"
    if "lifetime" in text or "microtime" in text or "tau" in text or "τ" in text:
        return 0, "🟣 Lifetimes"
    if "duration" in text or "macrotime" in text or "first photon" in text or "last photon" in text:
        return 4, "🟡 Times"
    if _SIGNAL.match(text) or any(word in text for word in ("photon", "count", "intens", "prompt", "delayed",
                                                            "brightness")):
        return 1, "🔵 Intensity and counts"
    return 6, "⚪ Other"

#: What the Qt window's axis spin boxes start at.
DEFAULT_BINS_1D = 81
DEFAULT_BINS_2D = 31


@dataclass
class AxisState:
    """One axis of the plot: which parameter, and how it is binned and scaled.

    Attributes
    ----------
    name : str
        The parameter shown; ``""`` before data is loaded.
    bins_1d, bins_2d : int
        Bins of the marginal and of the 2-D map (z has no 2-D bins).
    lo, hi : float
        The range.
    log : bool
        Logarithmic axis.
    norm : bool
        Marginal drawn as a normalised density.
    auto_scale : bool
        Auto-range the axis when its parameter changes and the axis settings
        do not describe it (the Qt window's third check box).
    """

    name: str = ""
    bins_1d: int = DEFAULT_BINS_1D
    bins_2d: int = DEFAULT_BINS_2D
    lo: float = 0.0
    hi: float = 1.0
    log: bool = False
    norm: bool = False
    auto_scale: bool = True

    @property
    def scale(self) -> str:
        return "log" if self.log else "lin"


@dataclass
class Histograms:
    """The histograms one recompute produced.

    ``H`` is ``(n_y, n_x)``, row 0 at the *lowest* y -- the orientation
    :func:`compute_histograms` returns.
    """

    x: Tuple[np.ndarray, np.ndarray]
    y: Tuple[np.ndarray, np.ndarray]
    H: np.ndarray
    x_edges: np.ndarray
    y_edges: np.ndarray
    z: Optional[Tuple[np.ndarray, np.ndarray]] = None
    count: int = 0
    revision: int = 0


def find_parameter(names: Sequence[str], wanted: str, contains: bool = False) -> Optional[str]:
    """The parameter called *wanted* -- exactly (ignoring case), or containing it.

    The Qt window's ``set_axis_by_name``: an exact match first, then a table
    written before the detector names (``Tau (green)`` for ``Tau (G|G)``), a
    substring match when *contains*.
    """
    if not wanted:
        return None
    for name in names:
        if name == wanted:
            return name
    low = wanted.lower()
    for name in names:
        if name.lower() == low:
            return name
    key = to_names(wanted).lower()  # a legacy table's "Tau (green)" for "Tau (G|G)"
    for name in names:
        if to_names(name).lower() == key:
            return name
    if contains:
        for name in names:
            if low in name.lower():
                return name
    return None


class ExplorerModel:
    """The state of one ndXplorer window, and the histograms it implies.

    Parameters
    ----------
    settings_file : str or Path, optional
        The ``*.settings.json`` (default: the user's, seeded from the packaged
        one) -- axis settings, default axes, equations and constants.
    """

    def __init__(self, settings_file=None) -> None:
        from ..settings.bundle import read_settings

        self.bundle = read_settings(settings_file)
        self.axis_settings: Dict[str, dict] = dict(self.bundle.axis_settings)
        self.manager = DataManager()
        self.manager.constants = dict(self.bundle.constants)
        self.manager.equations = list(self.bundle.equations or [])
        self.source: Optional[DataSource] = None
        self.path: str = ""
        self.working_path: str = ""
        self.error: str = ""

        self.x = AxisState()
        self.y = AxisState()
        self.z = AxisState(bins_2d=0)
        self.weight_enabled = False
        self.weight_name = ""
        colormap = str(self.bundle.settings.get("colormap", "viridis"))
        from ..plotting.colormap_lut import available_colormaps

        # The Qt window falls back to viridis when the settings name a map it
        # does not have (the shipped settings say gist_earth).
        self.colormap = colormap if colormap in available_colormaps() else "viridis"
        self.log_counts = False
        # Rendering only: the underlying histogram, marginals and gates remain
        # the actual counts.  The density view is a binned Gaussian KDE.
        self.density_view = "histogram"
        self._density_cache = None
        self.vmin = 0.0
        self.vmax = 1.0
        self.mask_inf = True
        self.mask_nan = True
        #: "dynamic z-selection": the z range gates the other plots.
        self.z_gate_enabled = False
        #: The Qt window's second switch for the same gate ("dynamic").
        self.z_dynamic = False
        self.z_range: Tuple[float, float] = (0.0, 1.0)
        self._z_range_for: Optional[tuple] = None
        #: The Selection table: every gate, of every kind (intervals, 2-D
        #: Gaussians, drawn regions, painted masks).
        self.gates = GateList()
        self.selected_gate: Optional[int] = None
        #: Auto merge selections: combine overlapping or duplicate intervals per parameter.
        self.auto_merge_selections: bool = bool(self.bundle.settings.get("auto_merge_selections", True))
        self.selection_merge_mode: str = str(self.bundle.settings.get("selection_merge_mode", "intersect"))
        #: The window, when there is one: its features take part in the mask.
        self.app = None

        self.histograms: Optional[Histograms] = None
        self.density_view: str = "histogram"
        #: Where the axes a table opened on came from (:mod:`.default_view`).
        self.default_view = ""
        self._dirty = True
        self._revision = 0

    # ------------------------------------------------------------------ data
    @property
    def has_data(self) -> bool:
        return self.source is not None and not self.source.empty

    @property
    def parameter_names(self) -> List[str]:
        return list(self.source.parameter_names) if self.has_data else []

    def parameter_options(self) -> list[tuple[str, str]]:
        """Grouped, shorter labels with the original feature names as choice values."""
        from collections import Counter

        names = self.parameter_names
        short = [name.rsplit(" | ", 1)[0] for name in names]
        counts = Counter(short)
        choices = [(name, f"{parameter_category(name)[1].split(' ', 1)[0]} "
                          f"{label if counts[label] == 1 else name}")
                   for name, label in zip(names, short)]
        return sorted(choices, key=lambda choice: (parameter_category(choice[0])[0], choice[1].casefold()))

    def colormap_options(self) -> List[str]:
        from ..plotting.colormap_lut import available_colormaps

        return list(available_colormaps())

    def open(self, path: str) -> bool:
        """Read *path* and show it; ``False`` (and :attr:`error`) when it failed."""
        try:
            from ..io.loading import read

            source = read(path)
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            logging.error("Failed to load %s: %s", path, exc)
            self.error = tr("Failed to load data: {error}").format(error=exc)
            return False
        if source is None or source.empty:
            self.error = tr("No data in {path}").format(path=path)
            return False
        self.error = ""
        self.path = str(path)
        p = pathlib.Path(path)
        # The folder the data came from sits in, as the Qt window shows it:
        # the parent of an opened folder, the folder of an opened file.
        self.working_path = str(p.resolve().parent)
        self.set_source(source)
        return True

    def set_source(self, source: DataSource) -> None:
        """Show *source*: compute its equation columns, choose the axes, redraw."""
        if self.app is not None and self.source is not None:
            self.app.data_leaving()
        from ..core.excitation_mode import excitation_mode

        self.excitation_mode = excitation_mode(getattr(source, "provenance", None))
        self.manager.data_source = source          # computes the equation columns
        self.source = self.manager.data_source
        self.gates.clear()
        self.selected_gate = None
        self._apply_default_axes()
        self.invalidate()

    def clear(self) -> None:
        """The Clear button: no data, no gates, no working path."""
        if self.app is not None and self.source is not None:
            self.app.data_leaving()
        self.source = None
        self.manager = DataManager()
        self.manager.constants = dict(self.bundle.constants)
        self.manager.equations = list(self.bundle.equations or [])
        self.path = ""
        self.working_path = ""
        self.gates.clear()
        self.selected_gate = None
        for axis in (self.x, self.y, self.z):
            axis.name = ""
        self.histograms = None
        self.invalidate()

    @property
    def data_kind(self) -> str:
        """``"image"`` (a pixel table) or ``"bursts"`` -- what the default axes are kept per."""
        from .default_view import data_kind

        return data_kind(self.parameter_names)

    def _column_varies(self, name: str) -> bool:
        """Whether column *name* takes more than one finite value."""
        try:
            values = np.asarray(self.source.column_values(name), dtype=float)
        except Exception:  # noqa: BLE001 - an unreadable column is not a default
            return False
        values = values[np.isfinite(values)]
        return values.size > 1 and float(values.min()) != float(values.max())

    def _apply_default_axes(self) -> None:
        """The axes a table opens on (:func:`.default_view.choose_axes`).

        The user's saved default axes for this kind of table when they exist
        in it, else the first fitting view (phasor for images; lifetime vs
        FRET, E vs S or E vs FRET-2CDE for bursts), else the first columns
        that vary.
        """
        from .default_view import choose_axes

        names = self.parameter_names
        chosen = choose_axes(
            names, self.bundle.settings, varies=self._column_varies, excitation_mode=self.excitation_mode,
            find_saved=lambda ns, w: find_parameter(ns, w) or find_parameter(ns, w, True))
        for key, axis in (("x", self.x), ("y", self.y), ("z", self.z)):
            if chosen[key]:
                axis.name = chosen[key]
            elif axis.name not in names:
                axis.name = names[0] if names else ""
            self._setup_axis(axis, with_2d=key != "z")
        self.weight_name = chosen["weight"] or (self.weight_name if self.weight_name in names else
                                                (names[0] if names else ""))
        self.default_view = chosen["view"]
        self._fit_z_range()

    def _setup_axis(self, axis: AxisState, with_2d: bool = True) -> None:
        """Bins, range and scale for the axis's parameter: settings, else auto."""
        setup = settings_for_axis(axis.name, self.axis_settings, with_2d=with_2d)
        if setup is None:
            # No settings for this parameter: defaults, not the previous
            # parameter's bins and scale (an image's 256 pixel bins left on S
            # turned an E-S map into stripes).
            axis.bins_1d = DEFAULT_BINS_1D
            if with_2d:
                axis.bins_2d = DEFAULT_BINS_2D
            axis.log = False
            axis.lo, axis.hi = self._auto_range(axis)
            return
        axis.bins_1d = int(setup["bins_1d"])
        if with_2d and setup["bins_2d"] is not None:
            axis.bins_2d = int(setup["bins_2d"])
        axis.log = str(setup["scale"]).lower().startswith("log")
        lo, hi = setup["min"], setup["max"]
        if lo is None or hi is None:
            auto = self._auto_range(axis)
            lo = auto[0] if lo is None else lo
            hi = auto[1] if hi is None else hi
        axis.lo, axis.hi = float(lo), float(hi)

    # ------------------------------------------------------------------ axes
    def axis(self, key: str) -> AxisState:
        return {"x": self.x, "y": self.y, "z": self.z}[key]

    def index_of(self, name: str) -> int:
        try:
            return self.parameter_names.index(name)
        except ValueError:
            return -1

    def _visible_values(self, index: int) -> np.ndarray:
        """Column *index* over the rows the gates keep (the Qt ``x_values``)."""
        if not self.has_data or index < 0:
            return np.empty(0)
        values = np.asarray(self.source.column_view(index), dtype=np.float64)
        keep = self._keep_mask()
        return values if keep is None else values[keep]

    def _auto_range(self, axis: AxisState) -> Tuple[float, float]:
        lo, hi = robust_axis_range(self._visible_values(self.index_of(axis.name)), axis.scale)
        return float(lo), float(hi)

    def set_parameter(self, key: str, name: str) -> None:
        """Show parameter *name* on axis *key*, set up as the Qt window does."""
        axis = self.axis(key)
        if name == axis.name:
            return
        axis.name = name
        self._setup_axis(axis, with_2d=key != "z")
        if key == "z":
            self._fit_z_range()
        self.invalidate()

    def auto_range(self, key: str) -> None:
        """The "Auto" button: the axis ranges to where its data is."""
        axis = self.axis(key)
        axis.lo, axis.hi = self._auto_range(axis)
        if key == "z":
            self._fit_z_range(force=True)
        self.invalidate()

    def set_axis_range(self, key: str, lo: float, hi: float) -> None:
        """Set an axis range explicitly (e.g. from mouse wheel / touchpad zoom)."""
        axis = self.axis(key)
        lo, hi = float(lo), float(hi)
        if axis.log:
            lo = max(lo, 1e-12)
        if not hi > lo or not np.isfinite(lo) or not np.isfinite(hi):
            return
        axis.lo, axis.hi = lo, hi
        if key == "z":
            self._fit_z_range()
        self.invalidate()

    def set_log(self, key: str, on: bool) -> Optional[str]:
        """Turn axis *key*'s log scale on or off; returns what the user must be told.

        A log axis cannot start at or below zero. Turned on over such a range, the
        axis re-ranges to the parameter's positive values: the plot (which draws
        log only above zero) and the bins then agree, instead of a ticked box over
        an unchanged linear plot. A parameter with no positive value stays linear
        and the returned message says why.
        """
        axis = self.axis(key)
        on = bool(on)
        if on == axis.log:
            return None
        message = None
        axis.log = on
        if on and not axis.lo > 0.0:
            lo, hi = self._auto_range(axis)
            if hi > lo > 0.0:
                axis.lo, axis.hi = lo, hi
                message = tr("{name}: log scale, range set to its positive values "
                             "({lo:.4g} to {hi:.4g})").format(name=axis.name, lo=lo, hi=hi)
            else:
                axis.log = False
                message = tr("{name} has no positive values: a log scale is not "
                             "possible").format(name=axis.name)
        if key == "z":
            self._fit_z_range()
        self.invalidate()
        return message

    def remember_axis(self, key: str) -> None:
        """The "Set" button: this axis's settings become the parameter's default."""
        axis = self.axis(key)
        if not axis.name:
            return
        entry = {"n_bins_1d": float(axis.bins_1d), "min": float(axis.lo),
                 "max": float(axis.hi), "scale": axis.scale}
        if key != "z":
            entry["n_bins_2d"] = int(axis.bins_2d)
        self.axis_settings[axis.name] = entry

    def _fit_z_range(self, force: bool = False) -> None:
        """Put the z region over the whole z axis when it was set for another one."""
        token = (self.z.name, self.z.lo, self.z.hi)
        if force or self._z_range_for != token:
            self.z_range = (self.z.lo, self.z.hi)
            self._z_range_for = token

    def set_z_range(self, lo: float, hi: float) -> None:
        lo, hi = sorted((float(lo), float(hi)))
        self.z_range = (lo, hi)
        self._z_range_for = (self.z.name, self.z.lo, self.z.hi)
        if self.z_gate_active:
            self.invalidate()

    @property
    def z_gate_active(self) -> bool:
        return (self.z_gate_enabled or self.z_dynamic) and self.index_of(self.z.name) >= 0

    # ----------------------------------------------------------------- gates
    def add_rectangle(self, x_range, y_range) -> None:
        """A rectangle dragged on the map: an interval gate on x and one on y."""
        self.gates.add_rectangle(self.index_of(self.x.name), self.x.name, x_range,
                                 self.index_of(self.y.name), self.y.name, y_range,
                                 auto_merge=self.auto_merge_selections,
                                 merge_mode=getattr(self, "selection_merge_mode", "intersect"))
        self.invalidate()

    def add_interval(self, name: str, lo: float, hi: float) -> None:
        self.gates.add_interval(self.index_of(name), name, lo, hi,
                                auto_merge=self.auto_merge_selections,
                                merge_mode=getattr(self, "selection_merge_mode", "intersect"))
        self.invalidate()

    def z_select(self) -> None:
        """The z panel's "select": the z range becomes a gate."""
        if self.index_of(self.z.name) < 0:
            return
        self.add_interval(self.z.name, *self.z_range)

    def remove_gate(self, index: int) -> None:
        if self.gates.remove([index]):
            self.selected_gate = None
            self.invalidate()

    def clear_gates(self) -> None:
        self.gates.clear()
        self.selected_gate = None
        self.invalidate()

    def edit_gate(self, index: int, key: str, value: Any) -> None:
        """A cell of the gate table changed (see :meth:`GateList.edit`)."""
        if self.gates.edit(index, key, value):
            self.invalidate()

    def gate_records(self) -> List[dict]:
        """The gate table's rows, one record each, keyed by position."""
        return self.gates.records()

    # ------------------------------------------------------------ recompute
    def invalidate(self) -> None:
        """Something changed: recompute on the next :meth:`update`.

        Every recompute sets the colour limits afresh from the new map, as the
        Qt window's redraw does (its ``update_spinbox_limits``); Contrast and
        typed limits last until the next change.
        """
        self._dirty = True

    @property
    def stale(self) -> bool:
        """Whether something changed since the last :meth:`update` -- a frame that
        changed the data (a gate made on release) has drawn the old histograms,
        and the host owes the window one more frame."""
        return bool(self._dirty)

    def mask_state(self) -> MaskState:
        """Every gating term, for the data manager (the Qt ``_collect_mask_state``)."""
        indices = (self.index_of(self.x.name), self.index_of(self.y.name),
                   self.index_of(self.z.name))
        state = MaskState(
            selections=self.gates.selections(),
            axis_indices=tuple(max(i, 0) for i in indices),
            mask_inf=self.mask_inf,
            mask_nan=self.mask_nan,
            z_range=tuple(self.z_range) if self.z_gate_active else None,
        )
        # The features' terms: a cluster to isolate, the playback slice, gates
        # of their own (see ndxplorer.app.features).
        for feature in getattr(getattr(self, "app", None), "features", ()):
            for key, value in feature.mask_terms().items():
                if key == "selections":
                    state.selections = list(state.selections) + list(value)
                else:
                    setattr(state, key, value)
        return state

    def _keep_mask(self) -> Optional[np.ndarray]:
        if not self.has_data:
            return None
        self.manager.mask_state = self.mask_state()
        mask = self.manager.get_value_mask()
        return None if mask is None else ~mask

    def histogram_axes(self) -> HistogramAxes:
        def axis(state: AxisState, bins: int) -> Axis:
            return Axis(index=self.index_of(state.name), bins=bins, lo=state.lo, hi=state.hi,
                        scale=state.scale, density=state.norm)

        weight = None
        if self.weight_enabled:
            index = self.index_of(self.weight_name)
            weight = index if index >= 0 else None
        z_index = self.index_of(self.z.name)
        return HistogramAxes(
            x=axis(self.x, self.x.bins_1d), y=axis(self.y, self.y.bins_1d),
            x2=axis(self.x, self.x.bins_2d), y2=axis(self.y, self.y.bins_2d),
            z=axis(self.z, self.z.bins_1d) if z_index >= 0 else None,
            weight=weight,
        )

    def ready(self) -> bool:
        return (self.has_data and self.index_of(self.x.name) >= 0
                and self.index_of(self.y.name) >= 0)

    def update(self) -> bool:
        """Recompute the histograms if anything changed. Returns whether it did."""
        if not self._dirty:
            return False
        self._dirty = False
        if not self.ready():
            self.histograms = None
            return True
        result = compute_histograms(self.source, self.histogram_axes(), keep=self._keep_mask())
        self._revision += 1
        H, x_edges, y_edges = result["2d"]
        self.histograms = Histograms(
            x=result["x"], y=result["y"], H=np.asarray(H), x_edges=np.asarray(x_edges),
            y_edges=np.asarray(y_edges), z=result.get("z"),
            count=int(result.get("_count", 0)), revision=self._revision)
        self.vmin, self.vmax = colour_limits(self.map_counts(), self.log_counts)
        return True

    def auto_contrast(self) -> None:
        """The Contrast button."""
        self.update()
        if self.histograms is not None:
            self.vmin, self.vmax = auto_contrast_limits(self.map_counts(), self.log_counts)

    def map_counts(self) -> Optional[np.ndarray]:
        """Return counts, hexagonal bins or a binned Gaussian KDE for display.

        A Gaussian of one bin standard deviation is applied to the binned
        data. The binning and bandwidth are explicit, and no source data or
        histogram used for fitting and gating is modified.
        """
        if self.histograms is None:
            return None
        counts = self.histograms.H
        if self.density_view == "hexbin":
            key = ("hexbin", self.histograms.revision)
            if self._density_cache is None or self._density_cache[0] != key:
                from ..plotting.hexbin import hexbin_raster

                keep = self._keep_mask()
                x = np.asarray(self.source.column_values(self.x.name), dtype=float)
                y = np.asarray(self.source.column_values(self.y.name), dtype=float)
                weights = None
                if self.weight_enabled and self.index_of(self.weight_name) >= 0:
                    weights = np.asarray(self.source.column_values(self.weight_name), dtype=float)
                if keep is not None:
                    x, y = x[keep], y[keep]
                    if weights is not None:
                        weights = weights[keep]
                def normalise(values, axis):
                    lo, hi = float(axis.lo), float(axis.hi)
                    if axis.log and lo > 0 and hi > 0:
                        with np.errstate(divide="ignore", invalid="ignore"):
                            values = np.log10(values)
                        lo, hi = np.log10(lo), np.log10(hi)
                    return (values - lo) / (hi - lo) if hi > lo else np.zeros_like(values)

                raster, _ = hexbin_raster(normalise(x, self.x), normalise(y, self.y),
                                          counts.shape[1], counts.shape[0], weights)
                self._density_cache = (key, raster)
            return self._density_cache[1]
        if self.density_view != "kde":
            return counts
        key = ("kde", self.histograms.revision)
        if self._density_cache is None or self._density_cache[0] != key:
            # Separable Gaussian kernel, truncated at four standard deviations.
            # Using NumPy keeps the view available in standalone installations.
            offsets = np.arange(-4, 5, dtype=float)
            kernel = np.exp(-0.5 * offsets * offsets)
            kernel /= kernel.sum()
            values = np.asarray(counts, dtype=float)
            for axis in (0, 1):
                padding = [(0, 0), (0, 0)]
                padding[axis] = (4, 4)
                padded = np.pad(values, padding, mode="constant")
                smoothed = np.zeros_like(values)
                for index, coefficient in enumerate(kernel):
                    section = [slice(None), slice(None)]
                    section[axis] = slice(index, index + values.shape[axis])
                    smoothed += coefficient * padded[tuple(section)]
                values = smoothed
            self._density_cache = (key, values)
        return self._density_cache[1]

    def is_not_auto_ranged(self, key: str) -> bool:
        """Whether axis *key*'s range differs from its auto-fitted range."""
        if self.source is None:
            return False
        axis = self.axis(key)
        auto_lo, auto_hi = self._auto_range(axis)
        span = abs(auto_hi - auto_lo)
        tol = 1e-4 * span if span > 0 else 1e-6
        return abs(axis.lo - auto_lo) > tol or abs(axis.hi - auto_hi) > tol

    def set_range(self, key: str, lo: float, hi: float) -> None:
        """Set the axis range explicitly and recompute histograms."""
        axis = self.axis(key)
        lo, hi = float(lo), float(hi)
        if not hi > lo:
            hi = lo + 1.0
        axis.lo, axis.hi = lo, hi
        if key == "z":
            self._fit_z_range(force=True)
        self.invalidate()

    def map_counts(self) -> Optional[np.ndarray]:
        """The 2-D counts according to density_view (histogram, hexbin, kde)."""
        if self.histograms is None or not self.has_data:
            return None
        if self.density_view == "hexbin":
            from ..plotting.hexbin import hexbin_raster
            keep = self._keep_mask()
            xv = self.source.column_values(self.x.name)
            yv = self.source.column_values(self.y.name)
            if xv is None or yv is None:
                return self.histograms.H
            wv = self.source.column_values(self.weight_name) if self.weight_enabled and self.weight_name else None
            if keep is not None:
                xv = xv[keep]
                yv = yv[keep]
                if wv is not None:
                    wv = wv[keep]
            x_span = self.x.hi - self.x.lo
            y_span = self.y.hi - self.y.lo
            xn = (xv - self.x.lo) / (x_span if x_span != 0 else 1.0)
            yn = (yv - self.y.lo) / (y_span if y_span != 0 else 1.0)
            raster, _ = hexbin_raster(xn, yn, self.x.bins_2d, self.y.bins_2d, weights=wv)
            return raster
        return self.histograms.H

    def map_values(self) -> Optional[np.ndarray]:
        """What the 2-D map colours, ``(n_y, n_x)``, row 0 at the lowest y."""
        counts = self.map_counts()
        if counts is None:
            return None
        return display_counts(counts, self.log_counts)

    @property
    def count_total(self) -> int:
        return int(self.source.size) if self.has_data else 0

    @property
    def count_current(self) -> int:
        return self.histograms.count if self.histograms is not None else 0
