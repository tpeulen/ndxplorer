"""The ndXplorer window, as one emtk control.

:class:`NdxApp` draws the whole window through whatever painter it is handed
and takes input through the control contract every emtk host speaks
(``press``/``drag``/``release``/``hover``/``scroll``/``key``, and the richer
``pointer_*``/``wheel`` hooks :class:`emtk.app.ControlSurface` prefers). It
imports no toolkit: the same object runs in a native window
(:mod:`emtk.native`), a Tk window (:mod:`emtk.tk_host`), a browser page
(:mod:`emtk.web`) and a headless capture (:mod:`ndxplorer.app.capture`).

The layout starts as the Qt window's: the menu bar; on the left the *Plot
controls* dock (its panels a ``view.json`` drawn by :mod:`emtk.view_form`) with
the features' tabs beside it; on the right the *Plot* dock -- a toolbar (the
working path, the colours, the point counts and the actions), the x marginal
over the 2-D histogram and the y marginal beside it; the status bar along the
bottom. Every dock
is a sticky window (:mod:`.docks`, :mod:`emtk.docking`): the user can float
it, snap it, drop it back into a region, close it and reopen it from View.

What is hand-drawn is what a spec cannot say: the plots (:mod:`.plots`) and
the menu bar's placement.
"""

from __future__ import annotations

import itertools
import json
import pathlib
import weakref
from typing import Any, Callable, Dict, Optional

from . import plots, theme
from .menus import build_menu_bar, menu_specs, refresh as refresh_menus
from .model import ExplorerModel
from .view_model import PanelModel
from ..i18n import tr

__all__ = ["NdxApp", "make_app", "load_spec", "live_apps", "default_window_size"]

#: The apps not yet closed, by creation order (what a host's push reaches).
_LIVE: "weakref.WeakValueDictionary[int, NdxApp]" = weakref.WeakValueDictionary()
_LIVE_SEQ = itertools.count()


def live_apps() -> list:
    """The ndX apps of this process that are not closed, oldest first.

    What a host pushes tabulated lines to (:meth:`NdxApp.add_overlay_lines`):
    ChiSurf's FRET-line tool reaches every open ndX window, however it was
    opened, through this list.
    """
    return [app for _k, app in sorted(_LIVE.items())]

VIEWS = pathlib.Path(__file__).with_name("views")

#: Height of the menu bar, in logical pixels.
MENU_H = 24.0
#: Height of the status bar along the window's bottom edge, in logical pixels.
#: It is always there, so the docks above it never jump when a message comes.
STATUS_H = 22.0
#: Left inset of the status text, and the gap kept before the axis readout.
STATUS_PAD = 6.0


#: The narrowest corner that holds its controls (two buttons side by side),
#: and how far they keep from its left edge.
CORNER_MIN_W = 110.0
CORNER_INSET = 4.0


def _toolbar_with_corner(header: dict, corner: dict) -> dict:
    """The toolbar spec with the corner's controls appended, each group
    starting a piece of its own where the line may wrap."""
    import copy

    spec = copy.deepcopy(header)
    row = spec["sections"][0]
    extra = []
    for section in copy.deepcopy(corner["sections"]):
        items = section.get("sections") if section.get("type") == "row" else [section]
        for i, item in enumerate(items):
            if i == 0:
                item["wrap_before"] = True
            extra.append(item)
    row["sections"] = list(row["sections"]) + extra
    row["n_col"] = len(row["sections"])
    return spec


def load_spec(name: str) -> dict:
    """One of the app's view specs, parsed."""
    path = pathlib.Path(__file__).with_name("window.view.json") if name == "window" else VIEWS / f"{name}.view.json"
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def default_window_size() -> tuple[int, int]:
    """Read the authored viewer dimensions as bounded logical pixels.

    Returns
    -------
    tuple[int, int]
        Initial width and height, before the host applies user geometry or
        available-screen limits.

    Raises
    ------
    ValueError
        The declaration does not contain integer dimensions between 120 and 8192.
    """
    window = load_spec("window").get("window")
    if (not isinstance(window, dict) or set(window) != {"width", "height"}
            or any(type(window[key]) is not int or not 120 <= window[key] <= 8192
                   for key in ("width", "height"))):
        raise ValueError("window requires integer width and height between 120 and 8192")
    return window["width"], window["height"]


class NdxApp:
    """The ndXplorer window: menus, the plot-control dock and the plots.

    Parameters
    ----------
    model : ExplorerModel, optional
        The state to show; a fresh one reading the default settings otherwise.
    settings_file : str, optional
        Passed to a fresh model.
    on_exit : callable, optional
        What File > Exit does; the host's window close.
    features : list of str, optional
        The feature modules to load; all of :data:`~ndxplorer.app.features.FEATURES`
        by default, ``[]`` for the core alone (its tests).
    layout_store : emtk.docking.LayoutStore, optional
        Where the window layout is read from and saved to
        (:func:`.docks.layout_store`, the settings folder). ``None`` keeps it
        for this run only -- what tests want, so they never touch the user's.
    session_autosave : bool, optional
        Keep the analysis view in the opened measurement when the window
        leaves it or closes (:mod:`.features.session`). Only the user's app
        (:func:`make_app`, :func:`.launch.run`) turns it on: a test, a capture
        or a script opening a real measurement must never write into it
        unasked. File > Save session writes either way.
    """

    def __init__(self, model: Optional[ExplorerModel] = None, settings_file=None,
                 on_exit: Optional[Callable[[], None]] = None,
                 features: Optional[list] = None, layout_store=None,
                 session_autosave: bool = False) -> None:
        import emtk
        from emtk.view_form import FormState

        self.window_size = default_window_size()
        self.model = model if model is not None else ExplorerModel(settings_file)
        _LIVE[next(_LIVE_SEQ)] = self
        self.on_exit = on_exit
        self.session_autosave = bool(session_autosave)
        self.panel = PanelModel(self.model, actions={
            "exit": self.exit,
            "toggle_plot_controls": self.toggle_plot_controls,
            "toggle_plot": self.toggle_plot,
            "reset_layout": self.reset_layout,
        })
        self.io = emtk.IO()
        self.storage: Dict[Any, Any] = {}
        self.specs = {name: load_spec(name) for name in ("plot_controls", "plot_header",
                                                       "plot_corner")}
        #: The toolbar with the corner's controls at its end: drawn when the
        #: marginals are too small to hold the corner.
        self.specs["plot_toolbar_full"] = _toolbar_with_corner(self.specs["plot_header"],
                                                               self.specs["plot_corner"])
        self.forms = {name: FormState() for name in self.specs}
        self.forms["plot_controls"].custom["z_plot"] = self._draw_z_plot
        self.plots = plots.PlotArea(self.model)
        self.model.app = self
        from . import docks

        #: The docks, every one a window (:mod:`.docks`): features add theirs below.
        self.docks = docks.build(self, layout_store)
        for name, title in (("show_plot_controls", docks.PLOT_CONTROLS),
                            ("show_plot", docks.PLOT)):
            self.panel.fields[name] = self._visibility_field(title)
        #: The Plot window's parts, as last drawn (:func:`.docks.plot_boxes`).
        self.plot_boxes: Dict[str, tuple] = {}
        #: Height the toolbar took last frame, and ``(width, height)``: the
        #: height the corner's controls took when last drawn at that width.
        self._header_h = 0.0
        self._corner_need = (0.0, 0.0)
        #: Whether the corner's controls are on the toolbar (marginals too small).
        self.corner_in_toolbar = False
        #: Marginal sizes while a bar between a marginal and the map is dragged.
        self._marginal_drag: Dict[str, float] = {}
        #: The z marginal's height while its bottom edge is dragged.
        self._z_drag: Optional[float] = None
        self._z_grab: Optional[float] = None
        self._layout_due = False
        from .features import load_features

        #: The feature modules (:mod:`ndxplorer.app.features`), created for this window.
        self.features = load_features(self, features)
        for feature in self.features:
            self.panel.actions.update(feature.actions())
            self.panel.fields.update(feature.fields())
            for form in self.forms.values():
                form.custom.update(feature.custom_sections())
        docks.add_feature_windows(self)
        self.panel.availability = self._feature_available
        #: emtk's language generation the menus and dock titles were built in.
        self._language_generation = None
        self._follow_language()
        self._menu_box = (0.0, 0.0, 1.0, MENU_H)
        self.popup = None
        self.box = (0.0, 0.0, 1.0, 1.0)
        self.frames = 0
        #: ``(title, text)`` of a message box on screen, or ``None``.
        self.message = None
        #: The ChiSurf RPC client (``--chisurf-rpc``), or ``None``: what "Send
        #: selection to" talks to. (Phasor geometry needs no ChiSurf: it is
        #: overlay curves and equations.)
        self.chisurf_rpc = None
        #: The newest "Send selection to" reply (``{"target", "result", ...}``).
        self.last_send = None
        #: What opens a send's result as data: set by a host that can (called
        #: with ``(target, reply)``; returns a status line, or ``None`` when it
        #: did not take it). ``None`` here: the result is shown in a message box.
        self.send_result_opener: Optional[Callable[[str, dict], Optional[str]]] = None
        #: What File > Import > From MMFDB runs: set by a host that has an MMFDB
        #: client (ChiSurf's ndX window); ``None`` keeps the entry disabled.
        self.mmfdb_opener: Optional[Callable[[], None]] = None
        #: What Save > Burst IDs reports to once the ``.bst`` files are written:
        #: set by a host that keeps provenance (ChiSurf's window opened on an
        #: MMFDB product records the selection there). Called with
        #: ``{"folder", "files", "gate", "mask", "n_rows", "n_selected"}``;
        #: returns a status line or ``None``. ``None`` here: nothing is recorded.
        self.burst_ids_recorder: Optional[Callable[[dict], Optional[str]]] = None
        #: One line of non-modal feedback (Qt's status bar), in the status bar
        #: along the bottom; set it with :meth:`show_status`. It starts with what
        #: the shipped defaults added to the user's older settings.
        self.status = self._defaults_added()
        #: Where the status bar was drawn last frame, ``(x, y, w, h)``.
        self.status_box = None

    def _defaults_added(self) -> str:
        """"Added 2 new constants from the defaults: f_rep, harmonic", or ``""``."""
        from ..core.overlay_curves import predefined_equations_with_added
        from ..settings.defaults import describe_added

        added = dict(getattr(self.model.bundle, "added", {}) or {})
        try:
            curves = predefined_equations_with_added()[1]
        except Exception:  # noqa: BLE001 - only the report is lost
            curves = []
        if curves:
            added["curves"] = curves
        return describe_added(added, short=True)

    # ------------------------------------------------------------ features
    def _feature_available(self, action: str):
        """What the feature that owns *action* says about it, or ``None``."""
        for feature in self.features:
            answer = feature.available(action)
            if answer is not None:
                return bool(answer)
        return None

    def _feature_menu_entries(self) -> list:
        return [entry for feature in self.features for entry in feature.menu_entries()]

    def _visibility_field(self, title: str) -> tuple:
        """A ``(getter, setter)`` field for whether the window *title* is shown."""
        def set_(value) -> None:
            if value:
                self.docks.focus(title)
            else:
                self.docks.hide(title)

        return (lambda: self.docks.is_visible(title), set_)

    def data_changed(self) -> None:
        """Tell the features the table was replaced or merged."""
        for feature in self.features:
            try:
                feature.on_data_changed()
            except Exception:  # noqa: BLE001 - logged, the window goes on
                import logging

                logging.getLogger(__name__).exception("%s.on_data_changed", feature.name)

    def data_leaving(self) -> None:
        """Tell the features the table is about to be replaced (its state can
        still be read now: the session feature keeps it in its measurement)."""
        self._each_feature("on_data_leaving")

    def _each_feature(self, hook: str) -> None:
        for feature in self.features:
            try:
                getattr(feature, hook)()
            except Exception:  # noqa: BLE001 - logged, the window goes on
                import logging

                logging.getLogger(__name__).exception("%s.%s", feature.name, hook)

    # ---------------------------------------------------- lines from a host
    def add_overlay_lines(self, lines, source: str = "") -> list:
        """Draw tabulated lines another tool computed (a host's push).

        Parameters
        ----------
        lines : sequence of dict
            A LineSet, ``{"name", "x", "y", "style": {"color"}}`` per line:
            what :class:`ndxplorer.rpc.lines.FretLines` /
            :class:`~ndxplorer.rpc.lines.PhasorLines` return, and what
            ChiSurf's FRET-line tool pushes. Each becomes a *data* curve of
            the Overlays tab: named, coloured, removable, kept in the session.
        source : str
            Who sent them (shown with the curve and in the status line).

        Returns
        -------
        list of str
            The curve titles; a name already there is updated in place.
        """
        from ..core.overlay_curves import data_spec
        from .overlay_axes import resolve_axis

        lines = list(lines or ())
        prepared = []
        names = {}
        for line in lines:
            spec = data_spec(line.get("x", []), line.get("y", []), source)
            prepared.append(dict(line, x=spec["x"], y=spec["y"]))
            axes = line.get("axes")
            if not axes:
                continue
            computed = getattr(self.model.source, "computed_columns", {})
            resolved = {key: resolve_axis(self.model.parameter_names, axes.get(key, ""), computed)
                        for key in ("x", "y")}
            if not all(resolved.values()) or resolved["x"] == resolved["y"]:
                raise ValueError(f"Cannot use overlay axes {axes!r}: select explicit, distinct "
                                 "column names present in the table.")
            if names and names != resolved:
                raise ValueError("Cannot mix different overlay axes in one push.")
            names = resolved
        for key, name in names.items():
            assert name is not None
            self.model.set_parameter(key, name)
        prepared = [dict(line, axes=dict(names)) if names else line for line in prepared]
        return self._feature("overlays").add_lines(prepared, source)

    def remove_overlay_line(self, title: str) -> bool:
        """Remove the overlay curve *title*; whether there was one."""
        return self._feature("overlays").remove_line(title)

    def _feature(self, name: str):
        for feature in self.features:
            if feature.name == name:
                return feature
        raise LookupError(f"ndX has no {name!r} feature")

    # ------------------------------------------------------------- actions
    def _checked(self, attr: str) -> bool:
        return bool(getattr(self.panel, attr, False))

    def open_path(self, path: str) -> bool:
        """Open a file or folder, as ``--file`` and a drop do.

        A file that cannot be read says why in a message box ("Data Load
        Error", as the Qt window's), and the data on screen stays.
        """
        from ..io.loading import kind_for_paths, split_member_address

        container, member = split_member_address(path)
        io_feature = self._feature("io") if container is not None else None
        if io_feature is not None:
            # A burst run inside a container (``m000.pto/<run>``, what ChiSurf hands over), or
            # inside a project's embedded analysis container (``p.cs.pto/m000.pto/<run>``).
            if kind_for_paths(str(container)) == "cs_project":
                io_feature.load([str(container)], "cs_project", store=member, source_address=path)
                return True
            from ..io.pto_reader import list_tables

            names = [t["name"] for t in list_tables(container) if t["run"] == member.strip("/")]
            io_feature.load([str(container)], "pto", store=names[-1] if names else None,
                            source_address=path)
            return True
        if kind_for_paths(path) == "pto":
            # A container holds one burst table per search setting: the io
            # feature asks which when there is more than one (StoreChoice).
            io_feature = self._feature("io")
            if io_feature is not None:
                io_feature.open_pto(str(path))
                return True
        if kind_for_paths(path) == "cs_project":
            # A project may hold several stored tables: the io feature asks
            # which (StoreChoice) and loads it in the background.
            io_feature = self._feature("io")
            if io_feature is not None:
                io_feature.open_project(str(path))
                return True
        ok = self.model.open(path)
        if not ok:
            self.message = (tr("Data Load Error"), self.model.error)
        else:
            self.data_changed()
        return ok

    def toggle_plot_controls(self) -> None:
        """View > Plot controls: show the window (on top), or put it away."""
        from .docks import PLOT_CONTROLS

        self.docks.toggle(PLOT_CONTROLS)

    def toggle_plot(self) -> None:
        """View > Plot: show the plot window (on top), or put it away."""
        from .docks import PLOT

        self.docks.toggle(PLOT)

    def reset_layout(self) -> None:
        """View > Reset window layout: every window back where it started."""
        self.docks.reset()

    def exit(self) -> None:
        if self.on_exit is not None:
            self.on_exit()

    def close(self) -> None:
        """The window closes: the features finish (the session feature keeps the
        analysis view in its measurement). Hosts call it; a second call does
        nothing."""
        if getattr(self, "_closed", False):
            return
        self._closed = True
        for key, app in list(_LIVE.items()):
            if app is self:
                _LIVE.pop(key, None)
        self._each_feature("on_close")

    def _follow_language(self) -> None:
        """Rebuild the menus and retitle the docks when emtk's language changed.

        Both hold text made once, so a switch (Settings > Language, or the host
        switching its own) shows on the next frame without a restart. A dock's
        key is its English title; the title shown is its translation.
        """
        from emtk import i18n

        generation = i18n.generation()
        if generation == self._language_generation:
            return
        self._language_generation = generation
        extra = self._feature_menu_entries()
        self._menu_specs = menu_specs(extra)
        self.menubar = build_menu_bar(self.panel.available, self._checked, extra=extra)
        for key, window in self.docks.windows.items():
            window.title = tr(key)

    # ------------------------------------------------------------- drawing
    def draw(self, painter, x: float, y: float, w: float, h: float) -> None:
        """Draw one frame of the window into *painter*.

        Inside ndX's translation domain: a label emtk translates for ndX (a
        view.json form, a dock title) resolves in ndX's catalogue first, even
        when a host's catalogue holds the same English.
        """
        from emtk.i18n import use_domain

        from ..i18n import DOMAIN

        with use_domain(DOMAIN):
            self._draw_frame(painter, x, y, w, h)

    def _draw_frame(self, painter, x: float, y: float, w: float, h: float) -> None:
        import emtk

        self.box = (x, y, w, h)
        self.model.update()
        self._follow_language()
        refresh_menus(self.menubar, self.panel.available, self._checked, self._menu_specs)
        painter.fill_rect(x, y, w, h, theme.window_colour())
        self.plots.begin_frame()
        with emtk.frame(painter, (x, y, w, h), io=self.io, storage=self.storage) as ctx:
            body_h = max(h - MENU_H - STATUS_H, 1.0)
            emtk.begin("##ndx", (x, y + MENU_H, w, body_h))
            modal = self.message is not None or getattr(self, "_feature_modal", False)
            if modal:
                emtk.begin_disabled(True)
            self.docks.draw((x, y + MENU_H, w, body_h))
            if modal:
                emtk.end_disabled()
            emtk.end()
            self._feature_modal = False
            for feature in self.features:
                if feature.draw_windows():
                    self._feature_modal = True
            if self.message is not None:
                self._draw_message(x, y, w, h)
            # Inside the frame, so what emtk draws over it at the frame's end
            # -- a choice's list, a context menu -- lies over these too.
            self._draw_chrome(painter, x, y, w, h)
            self._keep_menu()
        self._spend_edges()
        self.frames += 1
        # A frame can change what it shows: a rectangle released on the map
        # becomes gates, and this frame drew the histograms from before them.
        # A host draws on demand, so without asking it the window would show
        # the old counts until the pointer next moved.
        self._frame_due = (bool(getattr(ctx, "frame_requested", False)) or self.model.stale
                           or self._layout_due)
        self._layout_due = False

    def _draw_chrome(self, painter, x, y, w, h) -> None:
        """The menu bar along the top and the status bar along the bottom."""
        self._menu_box = (x, y, w, MENU_H)
        self.menubar.set_viewport(x + w, y + h)
        self.menubar.draw(painter, *self._menu_box)
        self._draw_status(painter, x, y + h - STATUS_H, w, STATUS_H)

    def _draw_status(self, painter, x, y, w, h) -> None:
        """The status bar: the message left-aligned, the axis readout at the right.

        The message is cut at its end with "…" when it does not fit; the
        readout (the axes and the point under the pointer on the map) keeps its
        room first, since it changes as the pointer moves and is short.
        """
        from emtk import style
        from emtk.painter import ALIGN_LEFT, ALIGN_VCENTER

        self.status_box = (x, y, w, h)
        painter.fill_rect(x, y, w, h, style.MENU_BAR_BG)
        painter.fill_rect(x, y, w, 1.0, style.BORDER)
        right = x + w - STATUS_PAD
        readout = self.axis_readout()
        if readout:
            rw = painter.text_width(readout)
            if rw < w * 0.6:
                painter.text(right - rw, y, rw + 1.0, h, ALIGN_LEFT | ALIGN_VCENTER, readout,
                             style.TEXT_DISABLED)
                right -= rw + 4.0 * STATUS_PAD
        room = right - (x + STATUS_PAD)
        text = self.status
        if not text or room < 20.0:
            return
        text = _elide_end(painter, text, room)
        painter.text(x + STATUS_PAD, y, painter.text_width(text) + 1.0, h,
                     ALIGN_LEFT | ALIGN_VCENTER, text, style.TEXT)

    def axis_readout(self) -> str:
        """"E 0.42 · S 0.55" for the point under the pointer on the map, else the axes.

        Empty without data.
        """
        model = self.model
        if not model.has_data:
            return ""
        try:
            x_name, y_name = model.axis("x").name, model.axis("y").name
        except Exception:  # noqa: BLE001 - no readout is better than no window
            return ""
        hover = getattr(self.plots, "hover", None)
        if hover is not None:
            return f"{x_name} {hover[0]:.4g} · {y_name} {hover[1]:.4g}"
        return f"{x_name} × {y_name}"

    def _keep_menu(self) -> None:
        """Keep the context menu (:meth:`open_menu`) up; what it picks runs
        at the end of the frame the click landed in."""
        if self.popup is not None and not self.popup[0].open:
            self.popup = None
        if self.popup is None:
            return
        from emtk import overlays

        popup, on_choose = self.popup
        overlays.popup("ndx.menu", popup, on_pick=on_choose)

    def _spend_edges(self) -> None:
        """One-frame input edges are used up by the frame that saw them."""
        io = self.io
        for i in range(3):
            io.mouse_clicked[i] = False
            io.mouse_released[i] = False
            io.mouse_double_clicked[i] = False
        io.mouse_wheel = 0.0
        io.key, io.text, io.key_events = 0, "", []

    def _draw_plot_controls(self, _box) -> None:
        """The Plot controls window: the ``plot_controls`` spec."""
        from emtk.view_form import draw_form

        draw_form(self.specs["plot_controls"], self.panel, self.forms["plot_controls"],
                  titles=False)

    def _draw_plot(self, box) -> None:
        """The Plot window: the toolbar, the corner between the marginals, the
        plots and the bars that resize the marginals.

        The corner holds the counts, the inf/NaN masks and the window's
        actions. When the user drags the marginals too small for them, they
        go to the end of the toolbar instead (:attr:`corner_in_toolbar`).
        """
        import emtk
        from emtk.view_form import draw_form

        from .docks import XMARGINAL_KEY, YMARGINAL_KEY, plot_boxes

        docks = self.docks
        sizes = {
            "xmarginal_h": self._marginal_drag.get("xmarginal_h",
                                                   docks.extra(XMARGINAL_KEY)),
            "ymarginal_w": self._marginal_drag.get("ymarginal_w",
                                                   docks.extra(YMARGINAL_KEY)),
        }
        row_h = max(emtk.get_frame_height(), self._header_h)
        boxes = self.plot_boxes = plot_boxes(box, row_h, **sizes)
        corner = boxes["corner"]
        # The height the controls took at this width, when they were drawn at
        # it; at another width they are tried again.
        at_w, need_h = self._corner_need
        in_toolbar = corner[2] < CORNER_MIN_W or (abs(at_w - corner[2]) < 1.0
                                                   and corner[3] < need_h)
        for form in (self.forms["plot_header"], self.forms["plot_corner"]):
            form.rects.clear()
        emtk.begin_child(boxes["header"])
        draw_form(self.specs["plot_toolbar_full" if in_toolbar else "plot_header"], self.panel,
                  self.forms["plot_header"], titles=False)
        emtk.end_child()
        if not in_toolbar:
            # inset: the x marginal's last tick label reaches past its edge
            emtk.begin_child((corner[0] + CORNER_INSET, corner[1],
                              corner[2] - CORNER_INSET, corner[3]))
            draw_form(self.specs["plot_corner"], self.panel, self.forms["plot_corner"],
                      titles=False)
            emtk.end_child()
            self._corner_need = (corner[2], self._form_height("plot_corner", corner[1]) + 2.0)
        # The toolbar wraps in a narrow window, and the corner's controls may
        # not fit the corner: the next frame gives them the room they took,
        # and one is asked for now.
        header_h = self._form_height("plot_header", boxes["header"][1])
        moved = in_toolbar != self.corner_in_toolbar or (
            not in_toolbar and self._corner_need[1] > corner[3] + 0.5)
        self.corner_in_toolbar = in_toolbar
        if abs(header_h - self._header_h) > 0.5 or moved:
            again = plot_boxes(box, max(emtk.get_frame_height(), header_h), **sizes)
            # a frame is due only when the layout it gives differs
            self._layout_due = again != boxes or moved
            self._header_h = header_h
        self._draw_marginal_bars(boxes)
        self.plots.draw(boxes)

    def control_rect(self, name: str):
        """Where the toolbar or corner control *name* was drawn last frame, or ``None``."""
        for form in ("plot_corner", "plot_header"):
            rect = self.forms[form].rects.get(name)
            if rect is not None:
                return rect
        return None

    def _form_height(self, name: str, top: float) -> float:
        """How far below *top* the form *name* drew its controls last frame."""
        rects = self.forms[name].rects.values()
        return max((r[1] + r[3] - top for r in rects), default=0.0)

    def _draw_marginal_bars(self, boxes: dict) -> None:
        """The bars between the marginals and the map: drag one to resize its
        marginal. The size is kept with the window layout when it is let go."""
        import emtk

        from .docks import SPLIT, XMARGINAL_KEY, YMARGINAL_KEY

        io = emtk.get_io()
        grid_top = boxes["xmarginal"][1]
        right = boxes["ymarginal"][0] + boxes["ymarginal"][2]
        draw = emtk.get_window_draw_list()
        dragging = False
        for key, size_key, bar in (("hsplit", "xmarginal_h", boxes["hsplit"]),
                                   ("vsplit", "ymarginal_w", boxes["vsplit"])):
            emtk.set_cursor_screen_pos((bar[0], bar[1]))
            emtk.invisible_button(f"##ndx.{key}", (max(bar[2], 1.0), max(bar[3], 1.0)))
            active = emtk.is_item_active()
            if key == "hsplit":
                emtk.set_item_tooltip(tr("Drag to resize the x marginal."))
            else:
                emtk.set_item_tooltip(tr("Drag to resize the y marginal."))
            if active:
                dragging = True
                mx, my = io.mouse_pos
                self._marginal_drag[size_key] = (my - grid_top - SPLIT / 2.0 if key == "hsplit"
                                                 else right - mx - SPLIT / 2.0)
            if active or emtk.is_item_hovered():
                colour = emtk.get_color_u32(emtk.Col.SEPARATOR_ACTIVE if active
                                            else emtk.Col.SEPARATOR_HOVERED)
                draw.add_rect_filled((bar[0], bar[1]), (bar[0] + bar[2], bar[1] + bar[3]), colour)
        if self._marginal_drag and not dragging:
            # let go: keep the sizes the layout gave (clamped) with the layout
            self.docks.set_extra(XMARGINAL_KEY, round(boxes["xmarginal"][3], 1))
            self.docks.set_extra(YMARGINAL_KEY, round(boxes["ymarginal"][2], 1))
            self._marginal_drag = {}
            self._layout_due = True

    def z_marginal_height(self, section: Optional[dict] = None) -> float:
        """The z marginal's height: where its bottom edge was dragged to, else the spec's."""
        from .docks import ZMARGINAL_H, ZMARGINAL_KEY, ZMARGINAL_MAX, ZMARGINAL_MIN

        if self._z_drag is not None:
            height = self._z_drag
        else:
            default = float(((section or {}).get("options") or {}).get("height", ZMARGINAL_H))
            try:
                height = float(self.docks.extra(ZMARGINAL_KEY, default))
            except (TypeError, ValueError):
                height = default
        return float(min(ZMARGINAL_MAX, max(ZMARGINAL_MIN, height)))

    def _draw_z_plot(self, section, model, state, width: float) -> None:
        """The z marginal, and under it a grip: drag its bottom edge to resize it.

        The height is kept with the window layout when the grip is let go, as
        the plot marginals' sizes are.
        """
        import emtk

        from .docks import SPLIT, ZMARGINAL_KEY

        height = self.z_marginal_height(section)
        top = emtk.get_cursor_screen_pos()[1]
        self.plots.draw_z(width, height)
        x, y = emtk.get_cursor_screen_pos()
        emtk.invisible_button("##ndx.zsplit", (max(width, 1.0), SPLIT + 2.0))
        state.rects["zsplit"] = (x, y, max(width, 1.0), SPLIT + 2.0)
        emtk.set_item_tooltip(tr("Drag to resize the z marginal."))
        active = emtk.is_item_active()
        if active:
            mouse_y = emtk.get_io().mouse_pos[1]
            if self._z_grab is None:
                # where on the grip it was taken: the edge does not jump to the pointer
                self._z_grab = mouse_y - top - height
            self._z_drag = mouse_y - top - self._z_grab
        if active or emtk.is_item_hovered():
            colour = emtk.get_color_u32(emtk.Col.SEPARATOR_ACTIVE if active
                                        else emtk.Col.SEPARATOR_HOVERED)
            emtk.get_window_draw_list().add_rect_filled(
                (x, y + 1.0), (x + width, y + 1.0 + SPLIT), colour)
        if not active and self._z_drag is not None:
            # let go: keep the (clamped) height with the layout
            kept = self.z_marginal_height(section)
            self._z_drag = self._z_grab = None
            self.docks.set_extra(ZMARGINAL_KEY, round(kept, 1))

    def _draw_message(self, x, y, w, h) -> None:
        """A message box: the title, the text, OK."""
        import emtk
        from emtk.backdrop import draw_modal_backdrop

        title, text = self.message
        dw, dh = min(520.0, w - 40.0), 150.0
        box = (x + (w - dw) / 2.0, y + (h - dh) / 2.0, dw, dh)
        self.message_box = box
        # Modal: the window behind is washed and blurred (emtk's backdrop, the user's
        # setting), the box itself is opaque.
        draw_modal_backdrop(emtk.get_current_context().p, x, y, w, h)
        emtk.begin(f"{title}##message", box)
        emtk.text(title)
        emtk.separator()
        emtk.text_wrapped(text)
        emtk.set_cursor_screen_pos((box[0] + dw - 100.0, box[1] + dh - 32.0))
        if emtk.button(tr("OK"), (90.0, 0.0)):
            self.message = None
        emtk.end()

    # --------------------------------------------------------------- input
    def _box(self):
        return self.box

    def _press_overlays(self, px: float, py: float) -> bool:
        """The menu bar takes a press first: its menus hang over the window.

        A press it takes never reaches the tables, so a cell being typed into
        is committed here, as a click anywhere else commits it.
        """
        result = self.menubar.press(px, py, *self._menu_box)
        if result.consumed or result.item is not None:
            self._commit_table_edits()
        if result.item is not None:
            action = getattr(result.item, "action", "")
            self.menubar.close()
            self.run_action(action)
            return True
        return bool(result.consumed)

    def _commit_table_edits(self) -> None:
        for form in list(self.forms.values()):
            for binding in list(getattr(form, "tables", {}).values()):
                if binding.control.editing is not None:
                    binding.control.commit_edit()

    def show_status(self, text: str) -> None:
        """Say *text* in the status bar, until the next one.

        The bar runs along the window's bottom edge; a text too long for it is
        cut at its end with "…".

        Non-modal feedback ("Copied 2-D histogram"); a box the user must
        dismiss is :attr:`message`.
        """
        self.status = str(text or "")

    def open_menu(self, entries, x: float, y: float, on_choose, title: str = "") -> None:
        """A context menu at ``(x, y)``: *entries* are emtk menu entries
        (``MenuItem``, ``Menu`` for a submenu, ``None`` for a rule); choosing
        an item -- from a submenu too -- calls ``on_choose(item)``. A press
        anywhere else (either button) or Escape closes it. emtk draws it over
        the window (:func:`emtk.overlays.popup`): kept inside it, scrolled
        when it is taller, with the keyboard."""
        from emtk.widgets.menus import Popup

        popup = Popup(list(entries), title=title)
        popup.open_at(float(x), float(y))
        self.popup = (popup, on_choose)

    def run_action(self, action: str) -> bool:
        """Run a menu or button action by name; ``False`` when unavailable."""
        if not self.panel.available(action):
            return False
        fn = getattr(self.panel, action, None)
        if callable(fn):
            fn()
            return True
        return False

    def _apply_modifiers(self, modifiers: int) -> None:
        from emtk.events import CONTROL_MODIFIER, SHIFT_MODIFIER, ALT_MODIFIER, META_MODIFIER
        m = int(modifiers)
        self.io.key_ctrl = bool(m & CONTROL_MODIFIER)
        self.io.key_shift = bool(m & SHIFT_MODIFIER)
        self.io.key_alt = bool(m & ALT_MODIFIER)
        self.io.key_super = bool(m & META_MODIFIER)

    def pointer_press(self, x, y, button, modifiers=0, clicks=1) -> None:
        from emtk.overlays import holding

        # While a list or context menu is up the press is the frame's: it
        # picks from it or closes it (emtk.overlays).
        if (button == 1 and not holding(self.storage)
                and self._press_overlays(float(x), float(y))):
            return
        index = {1: 0, 2: 1, 4: 2}.get(int(button), -1)
        io = self.io
        self._apply_modifiers(modifiers)
        io.mouse_pos = (float(x), float(y))
        if index < 0:
            return
        io.mouse_down[index] = True
        io.mouse_clicked[index] = True
        io.mouse_double_clicked[index] = int(clicks) >= 2
        io.mouse_clicked_pos[index] = (float(x), float(y))

    def pointer_move(self, x, y, buttons=0, modifiers=0) -> None:
        self._apply_modifiers(modifiers)
        self.io.mouse_pos = (float(x), float(y))

    def pointer_release(self, x, y, button, modifiers=0) -> None:
        index = {1: 0, 2: 1, 4: 2}.get(int(button), -1)
        self._apply_modifiers(modifiers)
        self.io.mouse_pos = (float(x), float(y))
        if index >= 0 and self.io.mouse_down[index]:
            self.io.mouse_down[index] = False
            self.io.mouse_released[index] = True

    def wheel(self, x, y, steps, modifiers=0) -> None:
        self.io.mouse_pos = (float(x), float(y))
        self._apply_modifiers(modifiers)
        if isinstance(steps, (tuple, list)):
            sv = steps[0] if len(steps) > 0 else 0.0
            sh = steps[1] if len(steps) > 1 else 0.0
            self.io.mouse_wheel += float(sv)
            if hasattr(self.io, "mouse_wheel_h"):
                self.io.mouse_wheel_h += float(sh)
        else:
            self.io.mouse_wheel += float(steps)
        req = getattr(self, "request_frame", None)
        if callable(req):
            req()

    def on_wheel(self, x, y, steps, modifiers=0) -> bool:
        self.wheel(x, y, steps, modifiers)
        return True

    # The classic control contract (tk_host, qt_host): left button only.
    def press(self, px, py, *_box, **_kw) -> None:
        clicks = _box[5] if len(_box) > 5 else _kw.get("clicks", 1)
        self.pointer_press(px, py, 1, 0, clicks)

    def drag(self, px, py, *_box) -> None:
        self.pointer_move(px, py, 1)

    def hover(self, px, py, *_box) -> None:
        self.pointer_move(px, py, 0)

    def release(self, *_a, **_kw) -> None:
        self.pointer_release(*self.io.mouse_pos, 1)

    def scroll(self, rows: int) -> int:
        self.io.mouse_wheel += -float(rows) / 3.0
        req = getattr(self, "request_frame", None)
        if callable(req):
            req()
        return 0

    def shortcut_action(self, key: int, modifiers: int) -> Optional[str]:
        """The menu action whose shortcut (``"Ctrl+O"``) is *key* with *modifiers*.

        ``Ctrl`` is emtk's control modifier -- Command on macOS, as in Qt.
        """
        from emtk.events import ALT_MODIFIER, CONTROL_MODIFIER, SHIFT_MODIFIER

        from .menus import iter_entries, merged_menus

        wanted = int(modifiers) & (CONTROL_MODIFIER | SHIFT_MODIFIER | ALT_MODIFIER)
        for _path, entry in iter_entries(merged_menus(self._feature_menu_entries())):
            parts = [part.strip().lower() for part in entry.get("shortcut", "").split("+")]
            if not parts or not parts[-1]:
                continue
            mods = ((CONTROL_MODIFIER if "ctrl" in parts else 0)
                    | (SHIFT_MODIFIER if "shift" in parts else 0)
                    | (ALT_MODIFIER if "alt" in parts else 0))
            name = parts[-1]
            code = ord(name.upper()) if len(name) == 1 else None
            if mods and mods == wanted and code == int(key):
                return entry["action"]
        return None

    def key(self, key: int, text: str = "", modifiers: int = 0) -> bool:
        action = self.shortcut_action(key, modifiers) if modifiers else None
        if action is not None and self.run_action(action):
            return True
        from emtk.keys import typed_text
        from emtk.events import ALT_MODIFIER, CONTROL_MODIFIER, META_MODIFIER, SHIFT_MODIFIER

        io = self.io
        io.key = int(key)
        # Appended: several keys can arrive before the frame that spends them
        # (a host draws on demand; a page's frame is slow) -- see _spend_edges.
        # A shortcut's letter (Cmd+A arrives with text "a") types nothing.
        io.text += "".join(c for c in typed_text(text, modifiers) if c >= " " and c != "\x7f")
        # the ordered queue text fields read: select all, copy, paste, undo ...
        io.key_events.append((int(key), str(text or ""), int(modifiers)))
        io.key_ctrl = bool(modifiers & CONTROL_MODIFIER)
        io.key_shift = bool(modifiers & SHIFT_MODIFIER)
        io.key_alt = bool(modifiers & ALT_MODIFIER)
        io.key_super = bool(modifiers & META_MODIFIER)
        return True

    def files_dropped(self, paths) -> None:
        """A file or folder dropped on the window opens, as in the Qt window.

        A feature whose window takes drops (the report tool's folder list)
        answers first: ``files_dropped(paths)`` returning ``True`` keeps it.
        """
        if not paths:
            return
        for feature in self.features:
            hook = getattr(feature, "files_dropped", None)
            if callable(hook) and hook(list(paths)):
                return
        self.open_path(str(paths[0]))

    @property
    def window_title(self) -> str:
        """"ndX", plus the file name once data is loaded -- read by the host
        after each frame (:func:`emtk.app.window_title`), as the Qt window does."""
        from ..io.loading import window_title

        return window_title(self.model.path if self.model.has_data else [])

    def poll(self) -> None:
        """Collect finished background work without drawing a frame.

        A host that does not draw this window (its tab is behind another, it is
        minimised) calls this instead, so a file opened before the window was hidden
        finishes loading then -- not when the window is next shown.
        """
        for feature in self.features:
            feature.poll()
        self.model.update()

    def animating(self) -> bool:
        """Whether the host should keep drawing without input: a feature is
        playing back or streaming results -- or the last frame changed the data
        (or an emtk widget asked for a frame) and one more is due."""
        if getattr(self, "_frame_due", False):
            return True
        return any(feature.animating() for feature in self.features)


def _elide_end(painter, text: str, room: float) -> str:
    """*text*, cut at its end with "…" to fit *room* pixels of *painter*."""
    if painter.text_width(text) <= room:
        return text
    lo, hi = 0, len(text)
    while lo < hi:  # the longest prefix that fits with the ellipsis
        mid = (lo + hi + 1) // 2
        if painter.text_width(text[:mid].rstrip() + "…") <= room:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip(" ·,;:") + "…"


def make_app() -> NdxApp:
    """The factory :mod:`emtk.native` and :mod:`emtk.web` start (``ndxplorer.app.frame:make_app``).

    The window layout is remembered between runs (:func:`.docks.layout_store`).
    A standalone start, so it picks the language (:func:`ndxplorer.i18n.select_language`);
    a host that embeds ndX constructs :class:`NdxApp` itself and keeps its own.
    """
    from ..i18n import select_language
    from .docks import layout_store

    select_language()
    return NdxApp(layout_store=layout_store(), session_autosave=True)
