"""The panels' model: what the ``view.json`` specs read, write and call.

AutoForm binds a spec to flat attributes and methods -- ``x_bins_1d``,
``auto_x``, ``enabled(name)``. :class:`PanelModel` is that surface over
:class:`~ndxplorer.app.model.ExplorerModel`, whose state is grouped (three
:class:`~ndxplorer.app.model.AxisState` objects, a gate list). Every write goes
through the explorer model, which marks itself for a recompute.

An action or field that no feature provides is drawn disabled rather than
left out.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from .model import ExplorerModel

__all__ = ["PanelModel", "NEVER_USABLE"]

#: Fields that exist in a spec for the row's shape but never apply: the z axis
#: has no 2-D bins. (An action or field no feature provides is disabled anyway.)
NEVER_USABLE = frozenset({"z_bins_2d"})

#: What a field a feature owns shows until the feature is there (the Qt
#: window's initial values): the cluster spin box reads -1, "all clusters".
FIELD_DEFAULTS = {"selected_cluster": -1, "cluster_colours": False}

#: What stays usable without data: opening something, and leaving.
WITHOUT_DATA = frozenset({"open_text", "open_analysis_folder", "open_analysis_file",
                          "open_sampling", "open_cs_project", "browse", "working_path", "colormap", "exit",
                          "toggle_plot_controls", "toggle_plot", "reset_layout"})


def _axis_property(key: str, field: str, cast: Callable[[Any], Any]):
    def get(self):
        return getattr(self.model.axis(key), field)

    def set_(self, value):
        axis = self.model.axis(key)
        value = cast(value)
        if getattr(axis, field) == value:
            return
        setattr(axis, field, value)
        if key == "z" and field in ("lo", "hi"):
            self.model._fit_z_range()
        self.model.invalidate()

    return property(get, set_)


def _log_property(key: str):
    """The log check box of axis *key*: :meth:`ExplorerModel.set_log`, told in the status bar."""

    def get(self):
        return self.model.axis(key).log

    def set_(self, value):
        message = self.model.set_log(key, bool(value))
        app = getattr(self.model, "app", None)
        if message and app is not None and hasattr(app, "show_status"):
            app.show_status(message)

    return property(get, set_)


class PanelModel:
    """AutoForm's view of an :class:`ExplorerModel`.

    Parameters
    ----------
    model : ExplorerModel
    actions : dict, optional
        Extra actions the host provides (``browse`` opens its file dialog,
        ``exit`` closes its window), by name.
    """

    def __init__(self, model: ExplorerModel, actions: Optional[Dict[str, Callable]] = None) -> None:
        self.model = model
        self.actions: Dict[str, Callable] = dict(actions or {})
        #: ``{attribute: (getter, setter)}`` the features own (see ``features``).
        self.fields: Dict[str, tuple] = {}
        #: ``availability(action) -> bool | None``: what a feature says first.
        self.availability: Optional[Callable[[str], Optional[bool]]] = None

    # ------------------------------------------------------------- enabling
    def available(self, name: str) -> bool:
        """Whether *name* (a field, a button, a menu action) can be used now.

        A feature that provides *name* answers first; an action that no one
        provides is drawn disabled.
        """
        if self.availability is not None and (name in self.actions or name in self.fields):
            answer = self.availability(name)
            if answer is not None:
                return answer
        if name in self.actions or name in self.fields:
            return name in WITHOUT_DATA or self.model.has_data
        if name in NEVER_USABLE:
            return False
        if not hasattr(type(self), name):
            return False                     # nobody provides it: shown, disabled
        return name in WITHOUT_DATA or self.model.has_data

    def enabled(self, name: str) -> bool:
        """AutoForm's hook: a field or action that cannot be used is drawn disabled."""
        if name in self.actions or name in self.fields:
            return self.available(name)
        if name == "weight_name":
            # the weight parameter counts only while "weight" is ticked
            return self.model.has_data and self.model.weight_enabled
        if name.startswith(("x_", "y_", "z_", "weight")) or name in NEVER_USABLE:
            if name in NEVER_USABLE:
                return False
            return self.model.has_data
        return self.available(name)

    # ----------------------------------------------------------------- axes
    def parameter_options(self) -> list[tuple[str, str]]:
        return self.model.parameter_options()

    def colormap_options(self) -> List[str]:
        return self.model.colormap_options()

    def density_view_options(self):
        return [("histogram", "Histogram"), ("hexbin", "Hexbin (Honeycomb)"),
                ("kde", "Gaussian KDE (binned)"), ("surface3d", "3D histogram surface")]

    @property
    def density_view(self) -> str:
        return getattr(self.model, "density_view", "histogram")

    @density_view.setter
    def density_view(self, value: str) -> None:
        if value not in ("histogram", "hexbin", "kde", "surface3d") or value == getattr(self.model, "density_view", "histogram"):
            return
        self.model.density_view = value
        if self.model.histograms is not None:
            from ..core.histograms import colour_limits
            self.model.vmin, self.model.vmax = colour_limits(
                self.model.map_counts(), self.model.log_counts)
        self.model.invalidate()

    @property
    def x_name(self) -> str:
        return self.model.x.name

    @x_name.setter
    def x_name(self, name: str) -> None:
        self.model.set_parameter("x", str(name))

    @property
    def y_name(self) -> str:
        return self.model.y.name

    @y_name.setter
    def y_name(self, name: str) -> None:
        self.model.set_parameter("y", str(name))

    @property
    def z_name(self) -> str:
        return self.model.z.name

    @z_name.setter
    def z_name(self, name: str) -> None:
        self.model.set_parameter("z", str(name))

    x_bins_1d = _axis_property("x", "bins_1d", lambda v: max(1, int(v)))
    x_bins_2d = _axis_property("x", "bins_2d", lambda v: max(1, int(v)))
    y_bins_1d = _axis_property("y", "bins_1d", lambda v: max(1, int(v)))
    y_bins_2d = _axis_property("y", "bins_2d", lambda v: max(1, int(v)))
    z_bins_1d = _axis_property("z", "bins_1d", lambda v: max(1, int(v)))
    z_bins_2d = _axis_property("z", "bins_2d", lambda v: int(v))
    x_log = _log_property("x")
    y_log = _log_property("y")
    z_log = _log_property("z")
    x_norm = _axis_property("x", "norm", bool)
    y_norm = _axis_property("y", "norm", bool)
    z_norm = _axis_property("z", "norm", bool)
    x_auto_scale = _axis_property("x", "auto_scale", bool)
    y_auto_scale = _axis_property("y", "auto_scale", bool)
    z_auto_scale = _axis_property("z", "auto_scale", bool)
    x_min = _axis_property("x", "lo", float)
    x_max = _axis_property("x", "hi", float)
    y_min = _axis_property("y", "lo", float)
    y_max = _axis_property("y", "hi", float)
    z_min = _axis_property("z", "lo", float)
    z_max = _axis_property("z", "hi", float)

    def auto_x(self) -> None:
        self.model.auto_range("x")

    def auto_y(self) -> None:
        self.model.auto_range("y")

    def auto_z(self) -> None:
        self.model.auto_range("z")

    def set_x_axis(self) -> None:
        self.model.remember_axis("x")

    def set_y_axis(self) -> None:
        self.model.remember_axis("y")

    def set_z_axis(self) -> None:
        self.model.remember_axis("z")

    # --------------------------------------------------------------- weight
    @property
    def weight_enabled(self) -> bool:
        return self.model.weight_enabled

    @weight_enabled.setter
    def weight_enabled(self, value: bool) -> None:
        if bool(value) != self.model.weight_enabled:
            self.model.weight_enabled = bool(value)
            self.model.invalidate()

    @property
    def weight_name(self) -> str:
        return self.model.weight_name

    @weight_name.setter
    def weight_name(self, value: str) -> None:
        if value != self.model.weight_name:
            self.model.weight_name = str(value)
            if self.model.weight_enabled:
                self.model.invalidate()

    # -------------------------------------------------------------------- z
    @property
    def z_gate_enabled(self) -> bool:
        return self.model.z_gate_enabled or self.model.z_dynamic

    @z_gate_enabled.setter
    def z_gate_enabled(self, value: bool) -> None:
        self.model.z_gate_enabled = bool(value)
        self.model.z_dynamic = bool(value)

    @property
    def z_dynamic(self) -> bool:
        return self.model.z_dynamic or self.model.z_gate_enabled

    @z_dynamic.setter
    def z_dynamic(self, value: bool) -> None:
        self.model.z_dynamic = bool(value)
        self.model.z_gate_enabled = bool(value)
        self.model.invalidate()

    @property
    def z_dynamic(self) -> bool:
        return self.model.z_dynamic

    @z_dynamic.setter
    def z_dynamic(self, value: bool) -> None:
        self.model.z_dynamic = bool(value)
        self.model.invalidate()

    def z_select(self) -> None:
        """The z panel's "select": the z range becomes a gate, then every
        feature hears of it (``Feature.on_z_select``)."""
        self.model.z_select()
        app = getattr(self.model, "app", None)
        for feature in getattr(app, "features", ()):
            feature.on_z_select()

    # ---------------------------------------------------------------- gates
    def gate_rows(self) -> List[dict]:
        rows = self.model.gate_records()
        # The table is refreshed when the source object changes: hand it a new
        # list only when the gates did.
        token = tuple(tuple(sorted(r.items())) for r in rows)
        if getattr(self, "_gate_token", None) != token:
            self._gate_token = token
            self._gate_rows = rows
        return self._gate_rows

    def edit_gate(self, record, key: str, value) -> None:
        self.model.edit_gate(int(record["row"]), key, value)

    def delete_gate(self, record) -> None:
        self.model.remove_gate(int(record["row"]))

    def select_gate(self, record) -> None:
        self.model.selected_gate = None if record is None else int(record["row"])

    def clear_gates(self) -> None:
        self.model.clear_gates()

    # ------------------------------------------------------- colour and mask
    @property
    def colormap(self) -> str:
        return self.model.colormap

    @colormap.setter
    def colormap(self, name: str) -> None:
        self.model.colormap = str(name)

    @property
    def log_counts(self) -> bool:
        return self.model.log_counts

    @log_counts.setter
    def log_counts(self, value: bool) -> None:
        self.model.log_counts = bool(value)
        self.model.invalidate()

    @property
    def vmin(self) -> float:
        return self.model.vmin

    @vmin.setter
    def vmin(self, value: float) -> None:
        self.model.vmin = float(value)

    @property
    def vmax(self) -> float:
        return self.model.vmax

    @vmax.setter
    def vmax(self, value: float) -> None:
        self.model.vmax = float(value)

    @property
    def mask_inf(self) -> bool:
        return self.model.mask_inf

    @mask_inf.setter
    def mask_inf(self, value: bool) -> None:
        self.model.mask_inf = bool(value)
        self.model.invalidate()

    @property
    def mask_nan(self) -> bool:
        return self.model.mask_nan

    @mask_nan.setter
    def mask_nan(self, value: bool) -> None:
        self.model.mask_nan = bool(value)
        self.model.invalidate()

    @property
    def count_current(self) -> int:
        return self.model.count_current if self.model.has_data else ""

    @count_current.setter
    def count_current(self, _value) -> None:
        pass

    @property
    def count_total(self) -> int:
        return self.model.count_total if self.model.has_data else ""

    @count_total.setter
    def count_total(self, _value) -> None:
        pass

    def update_plots(self) -> None:
        self.model.invalidate()

    def auto_contrast(self) -> None:
        self.model.auto_contrast()

    def clear_plot(self) -> None:
        self.model.clear()

    # ------------------------------------------------------------- the path
    @property
    def working_path(self) -> str:
        return self.model.working_path

    @working_path.setter
    def working_path(self, value: str) -> None:
        self.model.working_path = str(value)

    # ------------------------------------------------ actions the host owns
    def __getattr__(self, name: str):
        fields = self.__dict__.get("fields", {})
        if name in fields:
            return fields[name][0]()
        if name in FIELD_DEFAULTS:
            return FIELD_DEFAULTS[name]
        actions = self.__dict__.get("actions", {})
        if name in actions:
            return actions[name]
        raise AttributeError(name)

    def __setattr__(self, name: str, value) -> None:
        fields = self.__dict__.get("fields")
        if fields and name in fields:
            fields[name][1](value)
            return
        object.__setattr__(self, name, value)
