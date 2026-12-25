"""Settings, View > Axis Control, File > Make Report and Help: the settings feature.

What it owns:

* Settings > Performance Settings, Load settings, Save settings > (Axis
  settings, Constants, Equations), Set default axis;
* View > Axis Control: which axes and axis titles the plots show and the
  titles' colour (``app.model.axis_display``, a
  :class:`~ndxplorer.plotting.axis_display.AxisDisplay` the plots read);
* File > Make Report: the report tool over analysis folders
  (:mod:`ndxplorer.export.report` does the work);
* Help > Help, About and Update.

Reading and writing settings is :mod:`ndxplorer.settings.bundle` and
:mod:`ndxplorer.settings.persist`, shared with the Qt window; the files are
asked for through ``app.io_service`` (the io feature's), so the same code
saves to disk on a desktop and to a download in a browser.

The dialogs are ``view.json`` specs beside this module (``settings/``), drawn
by :mod:`emtk.view_form`; only the report's image preview and progress bar
are drawn by hand.
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
from typing import Any, Callable, Dict, List, Optional

from . import Feature
from ... import __license__
from ...i18n import LANGUAGES, mark, tr

__all__ = ["SettingsFeature", "create", "HELP_TEXT", "help_text"]

logger = logging.getLogger(__name__)

SPECS = pathlib.Path(__file__).with_name("settings")
DOCS_URL = "https://github.com/Fluorescence-Tools/ndxplorer"

#: Qt menu actions of this feature's scenarios -> the app's actions.
QT_ACTIONS: Dict[str, str] = {
    "actionPerformanceSettings": "performance_settings",
    "actionLoad_settings": "load_settings",
    "actionSave_axis_settings": "save_axis_settings",
    "actionConstants": "save_constants",
    "actionEquations": "save_equations",
    "actionSet_default_axis": "set_default_axis",
    "actionAxisControl": "axis_control",
    "actionMake_Report": "make_report",
    "actionHelp": "help",
    "actionAbout": "about",
    "actionUpdate": "update_app",
}

#: Settings > Language: ``"language_<code>"`` per shipped language, and
#: ``"language_system"`` to follow the operating system again.
LANGUAGE_ACTIONS: Dict[str, str] = {f"language_{code}": code for code, _name in LANGUAGES}
LANGUAGE_ACTIONS["language_system"] = ""

#: Actions that work without data.
WITHOUT_DATA = frozenset({"settings_hub", "performance_settings", "load_settings", "save_constants",
                          "save_equations", "axis_control", "make_report", "help", "about",
                          "update_app", *LANGUAGE_ACTIONS})

#: Help > Help, a paragraph (or list item) per entry, each translated on its own.
HELP_PARAGRAPHS = (
    mark("ndXplorer shows a table of measurements -- bursts, pixels, samples -- as "
         "histograms you can gate."),
    "",
    mark("1. Open data: File > Import (a burst-analysis folder, text files, an "
         "analysis file or a ChiSurf sampling), or drop a file or folder on the window."),
    mark("2. Choose the x, y and z parameters in Plot controls; each has bins, a "
         "range (Auto), log and norm. Set stores a parameter's axis; Settings > Save "
         "settings > Axis settings writes them to a file."),
    mark("3. Drag a rectangle on the 2-D map to gate: the Selection table lists the "
         "gates, which can be inverted, disabled and edited."),
    mark("4. Parameters, Overlays, Equations and the analyses (clustering, Gaussian "
         "fit, informative projections) are in the tabs and the View menu."),
    mark("5. File > Make Report makes PNG/CSV/DOCX reports over many analysis "
         "folders from a report.yaml."),
    "",
    mark("Documentation and source: {url}"),
)


def help_text() -> str:
    """Help > Help in the active language."""
    return "\n".join(tr(p).format(url=DOCS_URL) if p else "" for p in HELP_PARAGRAPHS)


#: The help text in the source language.
HELP_TEXT = "\n".join(p.format(url=DOCS_URL) for p in HELP_PARAGRAPHS)


def load_spec(name: str) -> dict:
    """One of this feature's dialog specs, parsed."""
    with open(SPECS / f"{name}.view.json", encoding="utf-8") as handle:
        return json.load(handle)


def _versions() -> List[tuple]:
    """``(package, version)`` of ndXplorer and what it runs on."""
    import platform
    from importlib import metadata

    rows = []
    for name in ("ndxplorer", "tttrlib", "emtk", "numpy"):
        try:
            rows.append((name, metadata.version(name)))
        except metadata.PackageNotFoundError:
            module = __import__(name) if name != "ndxplorer" else None
            version = getattr(module, "__version__", None) if module else None
            rows.append((name, str(version) if version else tr("not installed")))
        except Exception:  # noqa: BLE001 - a broken distribution is not a crash
            rows.append((name, tr("unknown")))
    rows.append(("Python", platform.python_version()))
    return rows


def _in_browser() -> bool:
    try:
        from emtk.web.page import in_browser
    except ImportError:
        return False
    return bool(in_browser())


# ------------------------------------------------------------------- dialogs
class Dialog:
    """A dialog of this feature: its spec, the model its fields bind to, its box.

    Subclasses are the model; :meth:`draw` lays the spec out in a centred
    window of :attr:`width` x :attr:`height` (a scenario may resize it).
    """

    spec_name = ""
    width, height = 480.0, 200.0

    def __init__(self, feature: "SettingsFeature", title: str) -> None:
        from emtk.dialog_window import DialogWindow
        from emtk.view_form import FormState

        self.feature = feature
        self.title = title
        self.spec = load_spec(self.spec_name)
        self.form = FormState()
        self.form.custom.update(self.custom_sections())
        self.done = False
        self.frame = DialogWindow(title, size=(self.width, self.height),
                                  key=f"settings-{self.spec_name}")
        self.frame.show()

    def custom_sections(self) -> Dict[str, Callable]:
        return {}

    def enabled(self, _name: str) -> bool:
        return True

    @property
    def box(self) -> Optional[tuple]:
        """Where the dialog was drawn last (header included)."""
        return self.frame.box

    def resize(self, width: float, height: float) -> None:
        """Take a new size, centred again."""
        self.width, self.height = float(width), float(height)
        self.frame.size = (self.width, self.height)
        self.frame.pos = None

    def begin(self, window: tuple) -> None:
        """The dialog's window; its content region is open until :meth:`end`."""
        if self.frame.begin(window) == "close":
            self.dismiss()

    def end(self) -> None:
        self.frame.end()

    def dismiss(self) -> None:
        """The header's ✕ or Escape: as the dialog's own Cancel/No/OK would."""
        self.close()

    def draw(self, window: tuple) -> None:
        from emtk.view_form import draw_form

        self.begin(window)
        draw_form(self.spec, self, self.form, titles=True)
        self.end()

    def close(self) -> None:
        self.done = True


class TextWindow(Dialog):
    """A titled text with OK: Help, About, Update."""

    spec_name = "text"
    width, height = 620.0, 420.0

    def __init__(self, feature, title: str, text: str, height: float = 420.0) -> None:
        super().__init__(feature, title)
        self.text = text
        self.height = height

    def body(self) -> str:
        return self.text

    def ok(self) -> None:
        self.close()


class Confirm(Dialog):
    """A Yes/No question; ``on_yes()`` runs on Yes."""

    spec_name = "confirm"
    width, height = 460.0, 170.0

    def __init__(self, feature, title: str, text: str, on_yes: Callable[[], None]) -> None:
        super().__init__(feature, title)
        self.text = text
        self.on_yes = on_yes

    def body(self) -> str:
        return self.text

    def yes(self) -> None:
        self.close()
        self.on_yes()

    def no(self) -> None:
        self.close()


_SIDES = ("bottom", "top", "left", "right")
#: Dialog prefixes -> the plots of :class:`AxisDisplay`.
_PLOT_OF = {"x": "xmarginal", "y": "ymarginal", "z": "zmarginal", "map": "map",
            "overlay": "overlay"}
_LABELS = {"y_label_top": ("ymarginal", "top"), "y_label_right": ("ymarginal", "right"),
           "x_label_top": ("xmarginal", "top"), "z_label_bottom": ("zmarginal", "bottom"),
           "z_label_left": ("zmarginal", "left")}


class AxisControl(Dialog):
    """View > Axis Control, on a copy of the plots' :class:`AxisDisplay` until Apply."""

    spec_name = "axis_control"
    width, height = 560.0, 560.0

    def __init__(self, feature) -> None:
        object.__setattr__(self, "_ready", False)
        super().__init__(feature, tr("Axis Control"))
        self.edit = feature.display.copy()
        self.z_enable = bool(feature.app.panel.z_gate_enabled)
        self._ready = True

    # The toggles bind to ``<plot>_<side>`` and ``<axis>_label_<side>``.
    def __getattr__(self, name: str):
        plot, _, side = name.rpartition("_")
        if plot in _PLOT_OF and side in _SIDES:
            return self.edit.visible(_PLOT_OF[plot], side)
        if name in _LABELS:
            return self.edit.label_switch(*_LABELS[name])
        raise AttributeError(name)

    def __setattr__(self, name: str, value) -> None:
        if self.__dict__.get("_ready"):
            plot, _, side = name.rpartition("_")
            if plot in _PLOT_OF and side in _SIDES:
                self.edit.set_visible(_PLOT_OF[plot], side, bool(value))
                return
            if name in _LABELS:
                self.edit.set_label(*_LABELS[name], bool(value))
                return
        object.__setattr__(self, name, value)

    @property
    def enable_all_labels(self) -> bool:
        return self.edit.enable_all_labels

    @enable_all_labels.setter
    def enable_all_labels(self, value: bool) -> None:
        self.edit.set_enable_all_labels(bool(value))

    @property
    def title_color(self) -> str:
        from ...plotting.axis_display import colour_hex

        return colour_hex(self.edit.title_colour)

    @title_color.setter
    def title_color(self, value: str) -> None:
        self.edit.set_title_colour(value)

    def enabled(self, name: str) -> bool:
        if name.startswith("overlay_"):
            # The Qt overlay is a drawing surface without axes, and so is the
            # emtk one: its axis switches are there and disabled, as in Qt.
            return False
        if name in ("z_bottom", "z_left"):
            return self.z_enable
        if name in _LABELS:
            return not self.edit.enable_all_labels
        return True

    # ------------------------------------------------------------- buttons
    def apply(self) -> None:
        self.feature.display.assign(self.edit)
        panel = self.feature.app.panel
        if bool(panel.z_gate_enabled) != bool(self.z_enable):
            panel.z_gate_enabled = bool(self.z_enable)

    def ok(self) -> None:
        self.apply()
        self.close()

    def cancel(self) -> None:
        self.close()

    def save(self) -> None:
        self.apply()
        self.feature.save_label_settings()


class PerformanceDialog(Dialog):
    """Settings > Performance Settings."""

    spec_name = "performance"
    width, height = 580.0, 460.0

    def __init__(self, feature) -> None:
        super().__init__(feature, tr("Performance Settings"))
        from ...utils.performance_config import get_performance_config

        self.show(get_performance_config())

    def show(self, config) -> None:
        self.use_fast_histogram = bool(config.use_fast_histogram)
        self.parallel_histogram = bool(config.parallel_histogram)
        self.histogram_threads = int(config.histogram_threads)
        self.aggressive_caching = bool(config.aggressive_caching)
        self.general_cache_mb = int(config.general_cache_memory_mb)
        self.plot_backend = str(config.plot_backend)

    def config(self):
        from ...utils.performance_config import PerformanceConfig

        return PerformanceConfig(
            use_fast_histogram=bool(self.use_fast_histogram),
            general_cache_memory_mb=float(self.general_cache_mb),
            parallel_histogram=bool(self.parallel_histogram),
            aggressive_caching=bool(self.aggressive_caching),
            histogram_threads=int(self.histogram_threads),
            plot_backend=self.plot_backend,
        )

    def heading(self) -> str:
        return tr("Performance Configuration")

    def backend_note(self) -> str:
        return tr("Plots are drawn by emtk here; the Qt window's plot backend "
                  "({backend}) is kept in the settings for it.").format(backend=self.plot_backend)

    def settings_note(self) -> str:
        from ...utils.performance_config import default_settings_file

        path = str(default_settings_file())
        home = os.path.expanduser("~")
        if path.startswith(home):
            path = "~" + path[len(home):]
        return tr("Settings are saved to: {path}").format(path=path)

    def apply(self) -> bool:
        from ...utils.performance_config import save_performance_config

        try:
            save_performance_config(self.config())
        except (OSError, ValueError) as exc:
            self.feature.message(tr("Error"),
                                 tr("Failed to save settings: {error}").format(error=exc))
            return False
        self.feature.message(tr("Settings Applied"),
                             tr("Performance settings have been saved.") + "\n\n"
                             + tr("Some changes may require restarting ndX to take full effect."))
        return True

    def ok(self) -> None:
        if self.apply():
            self.close()

    def cancel(self) -> None:
        self.close()

    def reset(self) -> None:
        from ...utils.performance_config import PerformanceConfig

        def yes() -> None:
            self.show(PerformanceConfig())
            self.feature.message(tr("Reset"),
                                 tr("Settings reset to defaults. Apply or OK saves them."))

        self.feature.ask(tr("Reset Settings"),
                         tr("Reset all performance settings to their default values?") + "\n\n"
                         + tr("This will clear your custom configuration."), yes)


class SettingsHubDialog:
    """Two-sided Settings Hub dialog with categories and icons on the left, details on the right."""

    width, height = 820.0, 560.0

    CATEGORIES = [
        ("plot", "📊", mark("Plot & 2D Density")),
        ("selection", "🎯", mark("Selection")),
        ("axis", "📐", mark("Axis Settings")),
        ("equations", "🧮", mark("Equations")),
        ("constants", "🔢", mark("Physical Constants")),
        ("templates", "✂️", mark("Cut Templates")),
        ("output_templates", "📑", mark("Output & Report Templates")),
        ("performance", "⚡", mark("Performance")),
        ("language", "🌐", mark("Language")),
    ]

    #: What each category holds, shown on its row.
    CATEGORY_TIPS = {
        "plot": mark("How the 2D plot is drawn: plot type, colormap and default axes."),
        "selection": mark("What happens when a gate is drawn on a parameter that has one."),
        "axis": mark("Which axes and axis titles the plots show, and the titles' colour."),
        "equations": mark("The formulas of the computed columns."),
        "constants": mark("The constants the equations and overlays use."),
        "templates": mark("Sets of gates that can be applied to any table."),
        "output_templates": mark("Plot templates and the settings of File > Make Report."),
        "performance": mark("Histogram computation and caching settings, saved to the settings file."),
        "language": mark("The language of the menus, dialogs and messages."),
    }

    categories = (
        "Display",
        "Selection",
        "Cut Templates",
        "Output Templates",
        "Performance",
        "Axes",
        "Physical Constants",
        "Equations",
        "Language",
    )

    def __init__(self, feature: "SettingsFeature") -> None:
        from emtk.dialog_window import DialogWindow
        from ...utils.performance_config import get_performance_config
        from ..cut_templates import get_all_templates
        from ...export.report import load_templates

        self.feature = feature
        self.title = tr("Settings")
        self.frame = DialogWindow(self.title, size=(self.width, self.height), key="settings-hub")
        self.frame.show()
        self.done = False
        self.selected_category = "plot"
        self.category = "Display"
        self.search_filter = ""
        self.filter = ""
        self.density_view = feature.app.model.density_view
        # Performance fields
        self.perf_config = get_performance_config()
        self.use_fast_histogram = bool(self.perf_config.use_fast_histogram)
        self.parallel_histogram = bool(self.perf_config.parallel_histogram)
        self.histogram_threads = int(self.perf_config.histogram_threads)
        self.aggressive_caching = bool(self.perf_config.aggressive_caching)
        self.general_cache_mb = int(self.perf_config.general_cache_memory_mb)

        # Template editing state
        self.selected_cut_template: Optional[str] = None
        self.cut_template_yaml: str = ""
        self.new_cut_template_name: str = ""

        self.selected_output_template: Optional[str] = None
        self.output_template_yaml: str = ""
        self.new_output_template_name: str = ""

        # Axis settings state
        self.axis_edit = feature.display.copy()

        # Overlays feature access (for Equations and Parameters/Constants dock views)
        self.overlays_feature = None
        self.equations_panel = None
        self.constants_panel = None
        for other in feature.app.features:
            if getattr(other, "name", "") == "overlays":
                self.overlays_feature = other
                self.equations_panel = getattr(other, "equations", None)
                self.constants_panel = getattr(other, "constants", None)
                break

    def apply_current(self) -> None:
        if self.category == "Display" or self.selected_category == "plot":
            self.feature.app.model.density_view = self.density_view

    def close(self) -> None:
        self.done = True
        self.frame.hide()

    def dismiss(self) -> None:
        self.close()

    def draw(self, window: tuple) -> None:
        from emtk import im
        from emtk.dialog_window import DialogWindow

        if self.frame.begin(window) == "close":
            self.dismiss()
            return

        box = self.frame.content_box
        if not box:
            self.frame.end()
            return

        total_w, total_h = box[2], box[3]
        left_w = 220.0
        right_w = max(total_w - left_w - 12.0, 100.0)

        # Left pane: Category list with icons and border styling
        im.begin_child("##settings_hub_left", (left_w, total_h - 40.0), clip=True)
        _, self.search_filter = im.input_text_with_hint("##cat_search", self.search_filter, tr("Search…"))
        im.separator()

        filt = self.search_filter.strip().lower()
        for cat_id, icon, label in self.CATEGORIES:
            name_str = tr(label)
            if filt and filt not in name_str.lower() and filt not in icon:
                continue
            selected = (self.selected_category == cat_id)
            picked = im.selectable(name_str, selected=selected, size=(0, 26), icon=icon)
            im.set_item_tooltip(tr(self.CATEGORY_TIPS[cat_id]))
            if picked:
                self.selected_category = cat_id

        im.end_child()

        im.same_line(spacing=12.0)

        # Right pane: Details for selected category
        im.begin_child("##settings_hub_right", (right_w, total_h - 40.0), clip=True)
        self._draw_right_panel(cat_id=self.selected_category)
        im.end_child()

        im.separator()
        # Bottom button row
        clicked = im.button(tr("Close"), (90.0, 26.0))
        im.set_item_tooltip(tr("Close the settings. What was applied stays."))
        if clicked:
            self.close()

        self.frame.end()

    def _draw_right_panel(self, cat_id: str) -> None:
        from emtk import im

        model = self.feature.app.model
        if cat_id == "plot":
            im.text_colored(f"📊 {tr('Plot & 2D Density Settings')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            im.text(tr("2D Density Plot Type:"))
            current_mode = getattr(model, "density_mode", "histogram")
            modes = [("histogram", tr("Histogram (2D regular bins)"),
                      tr("Counts in rectangular bins: what is measured, nothing smoothed.")),
                     ("hexbin", tr("Hexbin (Honeycomb hexagonal bins)"),
                      tr("Counts in hexagonal bins.")),
                     ("kde", tr("KDE (Kernel Density Estimation)"),
                      tr("A smoothed density. Its width depends on the kernel, not only on the data.")),
                     ("surface3d", tr("3D Surface Plot"),
                      tr("The histogram drawn as a surface; the height is the count."))]
            preview = next((m[1] for m in modes if m[0] == current_mode), current_mode)
            opened = im.begin_combo("##hub_density_mode", preview)
            im.set_item_tooltip(tr("How the 2D plot shows the density of the points."))
            if opened:
                for m_id, m_label, m_tip in modes:
                    picked = im.selectable(m_label, selected=(current_mode == m_id))
                    im.set_item_tooltip(m_tip)
                    if picked:
                        model.density_mode = m_id
                        model.invalidate()
                im.end_combo()

            im.spacing()
            im.text(tr("Colormap:"))
            from ...plotting.colormap_lut import available_colormaps
            cmaps = available_colormaps()
            cur_cmap = getattr(model, "colormap", "gist_earth")
            opened = im.begin_combo("##hub_colormap", cur_cmap)
            im.set_item_tooltip(tr("The colours of the 2D plot, from few to many counts."))
            if opened:
                for cm in cmaps:
                    picked = im.selectable(cm, selected=(cur_cmap == cm))
                    im.set_item_tooltip(tr("Draw the 2D plot in the colormap {name}.").format(name=cm))
                    if picked:
                        model.colormap = cm
                        model.invalidate()
                im.end_combo()

            im.spacing()
            im.separator()
            clicked = im.button(tr("Set Current as Default Axis & Colormap"))
            im.set_item_tooltip(tr("Start with the present x, y, z, weight and colormap the next time a table of this kind is opened."))
            if clicked:
                self.feature.set_default_axis()
            if model.has_data:
                im.same_line()
                clicked = im.button(tr("Save Axis Ranges to File…"))
                im.set_item_tooltip(tr("Write range, bins and scale of the axes used so far to an axis settings file."))
                if clicked:
                    self.feature.save_axis_settings()

        elif cat_id == "selection":
            im.text_colored(f"🎯 {tr('Selection & Gating Settings')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            cur_auto_merge = getattr(model, "auto_merge_selections", True)
            changed, new_auto_merge = im.checkbox(
                tr("Auto merge selections"),
                cur_auto_merge,
            )
            im.set_item_tooltip(tr("Combine a new gate with the one its parameter already has, instead of adding a row."))
            if changed:
                model.auto_merge_selections = bool(new_auto_merge)
            im.text_disabled(tr("When enabled, drawing interval gates on the same parameter combines them instead of adding duplicate rows."))
            im.spacing()

            cur_mode = getattr(model, "selection_merge_mode", "intersect")
            im.text(tr("Merge combination logic:"))
            modes = [("intersect", tr("Restrict / Intersect (narrow bounds: max(lo), min(hi))"),
                      tr("Keep only what both gates select.")),
                     ("union", tr("Expand / Union (widen bounds: min(lo), max(hi))"),
                      tr("One gate from the lower to the upper bound of both, with the gap between them."))]
            preview = next((m[1] for m in modes if m[0] == cur_mode), cur_mode)
            opened = im.begin_combo("##merge_mode_combo", preview)
            im.set_item_tooltip(tr("How two gates on one parameter are combined."))
            if opened:
                for m_val, m_text, m_tip in modes:
                    picked = im.selectable(m_text, selected=(cur_mode == m_val))
                    im.set_item_tooltip(m_tip)
                    if picked:
                        model.selection_merge_mode = m_val
                im.end_combo()
            im.spacing()
            im.separator()
            im.text(tr("Current Active Gates:"))
            gate_count = len(model.gates) if hasattr(model, "gates") else 0
            im.text(f"  • {tr('Total active gates')}: {gate_count}")
            if hasattr(model, "gates") and len(model.gates) > 0:
                clicked = im.button(tr("Save Current Gates as New Template…"), (260.0, 26.0))
                im.set_item_tooltip(tr("Copy the interval gates to the Cut Templates page, where they get a name and are saved."))
                if clicked:
                    self.selected_category = "templates"
                    cur_gates = []
                    for g in model.gates:
                        if getattr(g, "is_interval", True):
                            cur_gates.append({
                                "name": g.name,
                                "aliases": [g.name],
                                "lower": float(g.lower),
                                "upper": float(g.upper),
                            })
                    import yaml
                    self.new_cut_template_name = "custom_cut"
                    tpl_data = {
                        "label": "My Custom Cut Template",
                        "description": "User defined cut template from current active gates",
                        "gates": cur_gates,
                    }
                    self.cut_template_yaml = yaml.safe_dump(tpl_data, sort_keys=False)

        elif cat_id == "templates":
            import yaml
            from ..cut_templates import get_all_templates, save_user_template, delete_user_template, CUT_TEMPLATES

            im.text_colored(f"✂️ {tr('Cut Templates')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            im.text(tr("Predefined & User-defined Burst Cut Templates:"))

            all_templates = get_all_templates()
            keys = list(all_templates.keys())
            if not self.selected_cut_template or self.selected_cut_template not in all_templates:
                self.selected_cut_template = keys[0] if keys else None
                if self.selected_cut_template:
                    self.cut_template_yaml = yaml.safe_dump(all_templates[self.selected_cut_template], sort_keys=False)

            cur_label = all_templates[self.selected_cut_template].get("label", self.selected_cut_template) if self.selected_cut_template else ""
            opened = im.begin_combo("##cut_template_combo", cur_label)
            im.set_item_tooltip(tr("The template shown below."))
            if opened:
                for k in keys:
                    t_label = all_templates[k].get("label", k)
                    is_built_in = (k in CUT_TEMPLATES)
                    disp = f"{t_label} (built-in)" if is_built_in else f"{t_label} (user)"
                    picked = im.selectable(disp, selected=(self.selected_cut_template == k))
                    im.set_item_tooltip(str(all_templates[k].get("description") or "")
                                        or tr("Show this template."))
                    if picked:
                        self.selected_cut_template = k
                        self.cut_template_yaml = yaml.safe_dump(all_templates[k], sort_keys=False)
                im.end_combo()

            is_builtin_sel = self.selected_cut_template in CUT_TEMPLATES
            if is_builtin_sel:
                im.text_disabled(tr("(Built-in template: save under a new key to customize)"))
            else:
                im.text_colored(tr("(User-defined template)"), (120, 200, 120, 255))

            im.spacing()
            im.text(tr("Template Specification (YAML):"))
            _, self.cut_template_yaml = im.input_text_multiline("##cut_template_yaml", self.cut_template_yaml, (0, 160))

            im.spacing()
            _, self.new_cut_template_name = im.input_text_with_hint("##new_cut_key", self.new_cut_template_name, tr("Template key (e.g. my_clean_cut)"))
            im.same_line()
            clicked = im.button(tr("Save Template"), (120.0, 24.0))
            im.set_item_tooltip(tr("Save the text above as a cut template of yours, under the key on the left."))
            if clicked:
                key_to_save = self.new_cut_template_name.strip() or (self.selected_cut_template if not is_builtin_sel else "")
                if key_to_save:
                    try:
                        parsed = yaml.safe_load(self.cut_template_yaml)
                        if isinstance(parsed, dict) and "gates" in parsed:
                            save_user_template(key_to_save, parsed)
                            self.selected_cut_template = key_to_save
                            self.feature.message(tr("Saved"), tr("Cut template '{name}' saved.").format(name=key_to_save))
                        else:
                            self.feature.message(tr("Invalid Template"), tr("Template YAML must be a dict containing a 'gates' list."))
                    except Exception as e:
                        self.feature.message(tr("Parse Error"), str(e))
                else:
                    self.feature.message(tr("Key Required"), tr("Please provide a new template key."))

            if not is_builtin_sel and self.selected_cut_template:
                im.same_line()
                clicked = im.button(tr("Delete Template"), (130.0, 24.0))
                im.set_item_tooltip(tr("Delete this cut template of yours. Built-in ones cannot be deleted."))
                if clicked:
                    delete_user_template(self.selected_cut_template)
                    self.selected_cut_template = None
                    self.feature.message(tr("Deleted"), tr("User cut template deleted."))

            if model.has_data and self.selected_cut_template:
                im.same_line()
                clicked = im.button(tr("Apply to Active Data"), (160.0, 24.0))
                im.set_item_tooltip(tr("Add the template's gates to the selection. Gates on columns the table lacks are left out and named."))
                if clicked:
                    from ..cut_templates import apply_template, missing_gates
                    added, _ = apply_template(model, self.selected_cut_template)
                    text = tr("Added {n} gates to selection.").format(n=added)
                    missing = missing_gates(model, self.selected_cut_template)
                    if missing:
                        text += " " + tr("Not applied, the table has no such column: {columns}").format(
                            columns=", ".join(missing))
                    self.feature.message(tr("Template Applied"), text)

        elif cat_id == "output_templates":
            import yaml
            from ...export.report import default_config_text, load_templates
            from ...settings import get_settings_path

            im.text_colored(f"📑 {tr('Output & Report Templates')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            im.text(tr("Configure output templates for plots and default report.yaml generation:"))

            user_templates_dir = get_settings_path() / "templates"
            user_templates_dir.mkdir(parents=True, exist_ok=True)
            all_out_templates = load_templates()
            keys = list(all_out_templates.keys())

            if not self.selected_output_template or self.selected_output_template not in all_out_templates:
                self.selected_output_template = keys[0] if keys else None
                if self.selected_output_template:
                    self.output_template_yaml = yaml.safe_dump(all_out_templates[self.selected_output_template], sort_keys=False)

            preview_label = self.selected_output_template or ""
            opened = im.begin_combo("##out_template_combo", preview_label)
            im.set_item_tooltip(tr("The plot template shown below."))
            if opened:
                for k in keys:
                    is_custom = (user_templates_dir / f"{k}.yaml").exists() or (user_templates_dir / f"{k}.json").exists()
                    disp = f"{k} (custom)" if is_custom else f"{k} (built-in)"
                    picked = im.selectable(disp, selected=(self.selected_output_template == k))
                    im.set_item_tooltip(tr("Show this template."))
                    if picked:
                        self.selected_output_template = k
                        self.output_template_yaml = yaml.safe_dump(all_out_templates[k], sort_keys=False)
                im.end_combo()

            is_custom_file = (user_templates_dir / f"{self.selected_output_template}.yaml").exists() if self.selected_output_template else False
            if is_custom_file:
                im.text_colored(tr("(Custom template in <settings>/templates)"), (120, 200, 120, 255))
            else:
                im.text_disabled(tr("(Built-in template: save to customize)"))

            im.spacing()
            im.text(tr("Template Content (YAML):"))
            _, self.output_template_yaml = im.input_text_multiline("##out_template_yaml", self.output_template_yaml, (0, 150))

            im.spacing()
            _, self.new_output_template_name = im.input_text_with_hint("##new_out_key", self.new_output_template_name, tr("Template name (e.g. 2d_publication)"))
            im.same_line()
            clicked = im.button(tr("Save Template"), (120.0, 24.0))
            im.set_item_tooltip(tr("Save the text above as a plot template of yours, under the name on the left."))
            if clicked:
                key_to_save = self.new_output_template_name.strip() or self.selected_output_template
                if key_to_save:
                    try:
                        parsed = yaml.safe_load(self.output_template_yaml)
                        if isinstance(parsed, dict) and "renderer" in parsed:
                            target_file = user_templates_dir / f"{key_to_save}.yaml"
                            with open(target_file, "w", encoding="utf-8") as f:
                                yaml.safe_dump(parsed, f, sort_keys=False)
                            self.selected_output_template = key_to_save
                            self.feature.message(tr("Saved"), tr("Output template '{name}' saved.").format(name=key_to_save))
                        else:
                            self.feature.message(tr("Invalid Template"), tr("Output template must be a dict containing a 'renderer' field."))
                    except Exception as e:
                        self.feature.message(tr("Parse Error"), str(e))
                else:
                    self.feature.message(tr("Name Required"), tr("Please specify a template name."))

            if is_custom_file and self.selected_output_template:
                im.same_line()
                clicked = im.button(tr("Delete Custom Template"), (170.0, 24.0))
                im.set_item_tooltip(tr("Delete this template's file from the settings folder."))
                if clicked:
                    target_file = user_templates_dir / f"{self.selected_output_template}.yaml"
                    if target_file.exists():
                        target_file.unlink()
                    self.selected_output_template = None
                    self.feature.message(tr("Deleted"), tr("Custom template deleted."))

            im.spacing()
            im.separator()
            im.text(tr("Default Report Configuration (report.yaml):"))
            rep_path = get_settings_path() / "report.yaml"
            rep_exists = rep_path.exists()
            if rep_exists:
                im.text_colored(tr("Found custom report.yaml in settings folder"), (120, 200, 120, 255))
            else:
                im.text_disabled(tr("Using default bundled report.yaml"))

            clicked = im.button(tr("Reset report.yaml to Default"), (200.0, 24.0))
            im.set_item_tooltip(tr("Write the default report.yaml to the settings folder. One of yours there is overwritten."))
            if clicked:
                try:
                    default_text = default_config_text(get_settings_path())
                    with open(rep_path, "w", encoding="utf-8") as f:
                        f.write(default_text)
                    self.feature.message(tr("Report Settings"), tr("report.yaml written to settings folder."))
                except Exception as e:
                    self.feature.message(tr("Error"), str(e))

        elif cat_id == "performance":
            from ...utils.performance_config import PerformanceConfig, save_performance_config

            im.text_colored(f"⚡ {tr('Performance Settings')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            _, self.use_fast_histogram = im.checkbox(tr("Use fast tttrlib histograms"), self.use_fast_histogram)
            im.set_item_tooltip(tr("Enables the caching and pre-binning around the fill. The fill itself is always tttrlib and is not affected."))
            _, self.parallel_histogram = im.checkbox(tr("Parallel histogram computation"), self.parallel_histogram)
            im.set_item_tooltip(tr("Use multiple CPU cores for histogram computation when available."))
            _, self.aggressive_caching = im.checkbox(tr("Aggressive caching in memory"), self.aggressive_caching)
            im.set_item_tooltip(tr("Cache more intermediate results for better performance at the cost of higher memory usage."))

            im.spacing()
            im.text(tr("Histogram worker threads:"))
            _, self.histogram_threads = im.slider_int("##hub_threads", self.histogram_threads, 1, 16)
            im.set_item_tooltip(tr("How many CPU cores compute histograms at the same time."))

            im.spacing()
            im.text(tr("General cache limit (MB):"))
            _, self.general_cache_mb = im.slider_int("##hub_cache_mb", self.general_cache_mb, 128, 4096)
            im.set_item_tooltip(tr("Memory limit for cached selections and computed columns."))

            im.spacing()
            im.separator()
            clicked = im.button(tr("Apply Performance Settings"), (180.0, 26.0))
            im.set_item_tooltip(tr("Save the settings"))
            if clicked:
                cfg = PerformanceConfig(
                    use_fast_histogram=self.use_fast_histogram,
                    parallel_histogram=self.parallel_histogram,
                    histogram_threads=self.histogram_threads,
                    aggressive_caching=self.aggressive_caching,
                    general_cache_memory_mb=self.general_cache_mb,
                )
                save_performance_config(cfg)
                self.feature.message(tr("Settings Applied"), tr("Performance settings saved."))

        elif cat_id == "axis":
            from ...plotting.axis_display import colour_hex

            im.text_colored(f"📐 {tr('Axis & Label Controls')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            im.text(tr("Tick the axes each plot shows. Apply redraws plots; Save writes to settings."))
            im.spacing()

            # Axis visibility toggles per plot
            plots = [
                ("X Plot", "xmarginal"),
                ("Y Plot", "ymarginal"),
                ("Z Plot", "zmarginal"),
                ("2D Plot", "map"),
            ]
            sides = ["bottom", "top", "left", "right"]

            for plot_label, plot_key in plots:
                im.text_colored(tr(plot_label), (220, 220, 220, 255))
                for side in sides:
                    vis = self.axis_edit.visible(plot_key, side)
                    chg, new_vis = im.checkbox(f"{tr(side.capitalize())}##{plot_key}_{side}", vis)
                    im.set_item_tooltip(tr("Show this axis of the plot."))
                    if chg:
                        self.axis_edit.set_visible(plot_key, side, new_vis)
                    im.same_line()
                im.new_line()
                im.spacing()

            im.separator()
            im.text_colored(tr("Axis Label Settings"), (220, 220, 220, 255))
            cur_all_labels = self.axis_edit.enable_all_labels
            chg_all, new_all = im.checkbox(tr("Enable All Labels"), cur_all_labels)
            im.set_item_tooltip(tr("Show every axis title; untick to choose them one by one"))
            if chg_all:
                self.axis_edit.set_enable_all_labels(new_all)

            # Specific labels
            lbl_configs = [
                (tr("Y Top Label"), "ymarginal", "top"),
                (tr("Y Right Label"), "ymarginal", "right"),
                (tr("X Top Label"), "xmarginal", "top"),
                (tr("Z Bottom Label"), "zmarginal", "bottom"),
                (tr("Z Left Label"), "zmarginal", "left"),
            ]
            for lbl_title, p_key, s_key in lbl_configs:
                cur_lbl = self.axis_edit.label_switch(p_key, s_key)
                chg_lbl, new_lbl = im.checkbox(f"{lbl_title}##{p_key}_{s_key}", cur_lbl)
                im.set_item_tooltip(tr("Show the parameter's name at this side of the plot."))
                if chg_lbl:
                    self.axis_edit.set_label(p_key, s_key, new_lbl)

            im.spacing()
            im.separator()
            im.text(tr("Title Color:"))
            cur_hex = colour_hex(self.axis_edit.title_colour)
            chg_c, new_hex = im.input_text("##axis_title_col", cur_hex)
            im.set_item_tooltip(tr("Colour of the axis titles as #RRGGBB."))
            if chg_c and new_hex.startswith("#") and len(new_hex) in (4, 7, 9):
                self.axis_edit.set_title_colour(new_hex)

            im.spacing()
            clicked = im.button(tr("Apply Axis Settings"), (160.0, 26.0))
            im.set_item_tooltip(tr("Redraw the plots with these axes"))
            if clicked:
                self.feature.display.copy_from(self.axis_edit)
                self.feature.app.redraw()
                self.feature.message(tr("Axis Control"), tr("Axis settings applied."))

            im.same_line()
            clicked = im.button(tr("Save Axis Settings"), (160.0, 26.0))
            im.set_item_tooltip(tr("Redraw the plots and save the axis titles and their colour to the settings folder."))
            if clicked:
                self.feature.display.copy_from(self.axis_edit)
                self.feature.app.redraw()
                self.feature.save_label_settings()

        elif cat_id == "constants":
            from emtk.view_form import draw_form
            from .overlays import load_spec

            im.text_colored(f"🔢 {tr('Physical Constants')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()

            c_panel = self.constants_panel
            if c_panel is not None:
                c_panel.poll()
                draw_form(load_spec("parameters"), c_panel, c_panel.form, titles=False)
            else:
                im.text(tr("Physical constants panel not available."))

        elif cat_id == "equations":
            from emtk.view_form import draw_form
            from .overlays import load_spec

            im.text_colored(f"🧮 {tr('Equations')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()

            eq_panel = self.equations_panel
            if eq_panel is not None:
                eq_panel.follow()
                draw_form(load_spec("equations"), eq_panel, eq_panel.form, titles=False)
            else:
                im.text(tr("Equations panel not available."))

        elif cat_id == "language":
            im.text_colored(f"🌐 {tr('Language')}", (100, 180, 255, 255))
            im.separator()
            im.spacing()
            im.text(tr("Choose application display language:"))
            im.spacing()
            cur_lang = self.feature.language_choice()
            is_sys = (cur_lang == "")
            picked = im.selectable(tr("System Language (Follow OS)"), selected=is_sys)
            im.set_item_tooltip(tr("Use the language of the operating system."))
            if picked:
                self.feature.set_language("")
            for code, name in LANGUAGES:
                picked = im.selectable(name, selected=(cur_lang == code))
                im.set_item_tooltip(tr("Show ndXplorer in {language}.").format(language=name))
                if picked:
                    self.feature.set_language(code)


class ReportTool(Dialog):
    """File > Make Report: folders, report.yaml, generated images, Generate."""

    spec_name = "report"
    width, height = 1000.0, 700.0

    def __init__(self, feature) -> None:
        super().__init__(feature, tr("ndX Report Tool"))
        from ...export.report import default_config_text
        from ...settings import get_settings_path

        self.folders: List[str] = []
        self._rows: List[dict] = []
        self._rows_token = None
        self.selected: Optional[str] = None
        self.config_text = default_config_text(get_settings_path())
        self.image_name = ""
        self._images: List[pathlib.Path] = []
        self._images_for = None
        self._preview = None
        self._preview_key = None
        #: The batch being generated: ``{"targets", "index", "results", "generator", ...}``.
        self.job: Optional[Dict[str, Any]] = None
        self.last_status = ""

    def custom_sections(self) -> Dict[str, Callable]:
        return {"report_image": self._draw_image, "report_progress": self._draw_progress}

    # ------------------------------------------------------------ folders
    def folder_rows(self) -> List[dict]:
        from ...export.report import is_folder_processed

        token = (tuple(self.folders), self.job is not None and self.job["index"],
                 self.feature.app.frames // 30)
        if token != self._rows_token:
            self._rows_token = token
            self._rows = [{"path": p, "processed": is_folder_processed(p)} for p in self.folders]
        return self._rows

    def select_folder(self, record) -> None:
        self.selected = None if record is None else str(record["path"])
        self._images_for = None

    def add_paths(self, paths) -> None:
        for path in paths:
            path = str(path)
            if path and os.path.isdir(path) and path not in self.folders:
                self.folders.append(path)
                self.selected = path
                self._images_for = None

    def add_dropped(self, paths) -> None:
        """A drop adds the analysis folders in what was dropped, as the Qt list did."""
        from ...export.report import discover_analysis_folders

        roots = [p for p in paths if os.path.isdir(str(p))]
        found = [str(p) for p in discover_analysis_folders(roots)]
        if not found:
            self.feature.message(tr("No analysis folders found"),
                                 tr("No analysis folders were found in the dropped "
                                    "directory/directories."))
            return
        self.add_paths(found)

    def folder_menu(self, record, _key, where) -> None:
        """Right click on a folder: Copy Path."""
        from emtk.widgets.menus import MenuItem

        if record is None:
            return
        path = str(record["path"])
        self.feature.app.open_menu([MenuItem(tr("Copy Path(s)"))], where[0], where[1],
                                   lambda _item: _copy(path))

    def add_folder(self) -> None:
        self.feature.app.io_service.ask_folder(tr("Select analysis folder"),
                                               lambda path: self.add_paths([path]))

    def remove_folder(self) -> None:
        if self.selected in self.folders:
            self.folders.remove(self.selected)
        self.selected = self.folders[-1] if self.folders else None
        self._images_for = None

    def clear_folders(self) -> None:
        if not self.folders:
            return

        def yes() -> None:
            self.folders = []
            self.selected = None
            self._images_for = None

        self.feature.ask(tr("Clear list"), tr("Remove all folders from the list?"), yes)

    # ------------------------------------------------------------- config
    def load_config(self) -> None:
        def chosen(paths) -> None:
            from ...export.report import ConfigError, parse_config

            path = paths[0]
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
            try:
                parse_config(text, json_text=path.lower().endswith(".json"))
            except ConfigError as exc:
                def keep() -> None:
                    self.config_text = text

                self.feature.ask(tr("Parse warning"),
                                 tr("File read, but failed to parse config (will still load "
                                    "text):\n{error}\n\nLoad as-is?").format(error=exc), keep)
                return
            self.config_text = text

        self.feature.app.io_service.ask_open(
            tr("Open config"),
            [("YAML/JSON", ["*.yaml", "*.yml", "*.json"]), (tr("All files"), ["*"])],
            chosen)

    def save_config(self) -> None:
        from ...export.report import ConfigError, config_text, parse_config

        try:
            data = parse_config(self.config_text)
        except ConfigError as exc:
            self.feature.message(tr("Save error"), str(exc))
            return

        def chosen(path: str) -> None:
            if path.lower().endswith(".json"):
                payload = json.dumps(data, indent=2)
            else:
                if not path.lower().endswith((".yaml", ".yml")):
                    path += ".yaml"
                payload = config_text(data)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(payload)

        self.feature.app.io_service.ask_save(
            tr("Save config"), [("YAML", ["*.yaml"]), ("JSON", ["*.json"])], "report.yaml",
            chosen)

    # ------------------------------------------------------------- images
    @property
    def selected_path(self) -> str:
        if not self.selected:
            return ""
        try:
            return str(pathlib.Path(self.selected).resolve())
        except OSError:
            return self.selected

    @selected_path.setter
    def selected_path(self, _value) -> None:
        pass

    def _refresh_images(self) -> None:
        from ...export.report import report_images

        token = (self.selected, self.job is not None and self.job["index"])
        if token == self._images_for:
            return
        self._images_for = token
        self._images = report_images(self.selected) if self.selected else []
        names = [p.name for p in self._images]
        if self.image_name not in names:
            self.image_name = names[0] if names else ""

    def image_options(self) -> List[str]:
        self._refresh_images()
        return [p.name for p in self._images] or [""]

    def _image_path(self) -> Optional[pathlib.Path]:
        self._refresh_images()
        return next((p for p in self._images if p.name == self.image_name), None)

    def _draw_image(self, section, model, state, width: float) -> None:
        """The chosen image, fitted into what is left of the panel."""
        import emtk

        avail = emtk.get_content_region_avail()
        height = max(float(avail[1]) - 4.0, 120.0)
        x, y = emtk.get_cursor_screen_pos()
        emtk.dummy(width, height)
        draw = emtk.get_window_draw_list()
        draw.add_rect_filled((x, y), (x + width, y + height), (34, 34, 34, 255))
        path = self._image_path()
        if path is None:
            draw.add_text((x + 8.0, y + 8.0), (200, 200, 200, 255), tr("No images found"))
            return
        picture = self._picture(path)
        if picture is None:
            draw.add_text((x + 8.0, y + 8.0), (200, 200, 200, 255),
                          tr("Cannot show {name}").format(name=path.name))
            return
        io = emtk.get_io()
        mx, my = io.mouse_pos
        if io.mouse_clicked[1] and x <= mx < x + width and y <= my < y + height:
            from emtk.widgets.menus import MenuItem

            self.feature.app.open_menu([MenuItem(tr("Copy Image Path"))], mx, my,
                                       lambda _item: _copy(str(path)))
        texture, (iw, ih) = picture
        scale = min(width / iw, height / ih)
        pw, ph = iw * scale, ih * scale
        left, top = x + (width - pw) / 2.0, y + (height - ph) / 2.0
        draw.add_image(texture, (left, top), (left + pw, top + ph))

    def _picture(self, path: pathlib.Path):
        """The PNG as a texture, read once per file version."""
        try:
            key = (str(path), path.stat().st_mtime)
        except OSError:
            return None
        if key != self._preview_key:
            from emtk.texture import Texture
            from PIL import Image

            try:
                with Image.open(path) as image:
                    image = image.convert("RGBA")
                    image.thumbnail((1200, 1200))
                    self._preview = (Texture(image.width, image.height, image.tobytes()),
                                     (image.width, image.height))
            except OSError:
                self._preview = None
            self._preview_key = key
        return self._preview

    # ---------------------------------------------------------- generating
    def status(self) -> str:
        job = self.job
        if job is None:
            return self.last_status
        total = len(job["targets"])
        if job["index"] < total:
            return tr("Generating reports... {index}/{total}: {folder}").format(
                index=job["index"] + 1, total=total, folder=job["targets"][job["index"]])
        return tr("Generating reports...")

    def _draw_progress(self, section, model, state, width: float) -> None:
        import emtk

        if self.job is None:
            return
        total = max(len(self.job["targets"]), 1)
        emtk.progress_bar(self.job["index"] / total, (width, 0.0),
                          f"{self.job['index']}/{total}")

    def enabled(self, name: str) -> bool:
        running = self.job is not None
        if name == "cancel_generation":
            return running
        if name in ("generate", "clear_reports", "add_folder", "remove_folder", "clear_folders"):
            if running:
                return False
            if name == "remove_folder":
                return self.selected in self.folders
            if name in ("generate", "clear_reports", "clear_folders"):
                return bool(self.folders)
        return True

    def generate(self) -> None:
        from ...export.report import (ConfigError, discover_analysis_folders,
                                      is_folder_processed, parse_config)

        try:
            config = parse_config(self.config_text)
        except ConfigError as exc:
            self.feature.message(tr("Invalid config"), str(exc))
            return
        if not self.folders:
            self.feature.message(tr("No folders"), tr("Please add analysis folders."))
            return
        targets = discover_analysis_folders(self.folders)
        if not targets:
            self.feature.message(tr("No analysis folders found"),
                                 tr("No valid analysis subfolders were found. Please check "
                                    "your selection."))
            return
        targets = [t for t in targets if not is_folder_processed(t)]
        if not targets:
            self.feature.message(tr("Nothing to do"),
                                 tr("All selected analysis folders already have a report. "
                                    "Nothing to generate."))
            return
        self.job = {"config": config, "targets": targets, "index": 0, "results": [],
                    "errors": [], "cancelled": False, "generator": None}

    def cancel_generation(self) -> None:
        if self.job is not None:
            self.job["cancelled"] = True

    def step(self) -> None:
        """One folder of the running batch; the window draws between folders."""
        job = self.job
        if job is None:
            return
        if job["cancelled"] or job["index"] >= len(job["targets"]):
            self._finish()
            return
        folder = job["targets"][job["index"]]
        try:
            from ...export.report import ReportGenerator, write_folder_report

            if job["generator"] is None:
                model = self.feature.app.model
                job["generator"] = ReportGenerator(settings_file=self.feature.settings_file,
                                                   axis_settings=model.axis_settings)
            report = job["generator"].build(folder, job["config"])
            job["results"].append(write_folder_report(report))
            job["errors"].extend(f"{folder}: {w}" for w in report.warnings)
        except Exception as exc:  # noqa: BLE001 - one folder's error, reported, the rest go on
            logger.exception("report for %s", folder)
            job["errors"].append(tr("Error for {folder}: {error}").format(folder=folder,
                                                                          error=exc))
        job["index"] += 1
        self._images_for = None

    def _finish(self) -> None:
        from ...export.report import combined_docx_bytes, docx_available

        job, self.job = self.job, None
        self._images_for = None
        results = job["results"]
        done = tr("Generation canceled.") if job["cancelled"] else tr("Reports generated.")
        self.last_status = done + " " + tr("{n} folder(s).").format(n=len(results))
        text = done
        if not docx_available():
            text += "\n\n" + tr("python-docx is not installed: PNGs and CSVs were written, "
                                "no DOCX.")
        if job["errors"]:
            text += "\n\n" + "\n".join(job["errors"][:8])
        self.feature.message(tr("Canceled") if job["cancelled"] else tr("Done"), text)
        if len(results) > 1 and docx_available():
            data = combined_docx_bytes(results)
            if data:
                self.feature.app.io_service.save_bytes(
                    "ndX_Batch_Report.docx", data,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    title=tr("Save Final Combined Report"), filters=[("DOCX", ["*.docx"])])

    def clear_reports(self) -> None:
        from ...export.report import clear_reports, discover_analysis_folders

        roots = [self.selected] if self.selected in self.folders else list(self.folders)
        # The listed folders and the analysis folders under them, as Generate finds them.
        targets = list(dict.fromkeys(
            [pathlib.Path(r) for r in roots] + discover_analysis_folders(roots)))
        if not roots:
            self.feature.message(tr("No folders"), tr("No analysis folders to clear."))
            return

        def yes() -> None:
            cleared = clear_reports(targets)
            self._images_for = None
            self._rows_token = None
            if cleared:
                self.feature.message(tr("Reports cleared"),
                                     tr("Cleared reports for {n} folder(s).").format(n=cleared))
            else:
                self.feature.message(tr("Nothing to clear"),
                                     tr("No report folders were found to delete."))

        count = len(targets) - len(roots) or len(roots)
        self.feature.ask(tr("Clear Reports"),
                         tr("This will permanently delete report folders for {n} analysis "
                            "folder(s). Continue?").format(n=count), yes)

    def close(self) -> None:
        if self.job is not None:
            self.job["cancelled"] = True
            return
        super().close()

    # ------------------------------------------------------------- layout
    def draw(self, window: tuple) -> None:
        """Folders on the left; report.yaml, images and Generate on the right."""
        import emtk
        from emtk.view_form import draw_sections

        self.begin(window)
        x, top, w, h = self.frame.content_box
        sections = {s["title"]: s for s in self.spec["sections"]}
        footer = 92.0 if self.job is None else 118.0
        body_h = h - footer - 6.0
        y = top
        left_w = max(260.0, w * 0.34)
        pad = 10.0
        columns = (
            ((x, top, left_w - pad, body_h), ["Analysis folders (drop here):"]),
            ((x + left_w, top, w - left_w, body_h),
             ["Report YAML (report.yaml):", "Browse generated images"]),
            ((x, y + h - footer, w, footer), ["Generate"]),
        )
        for child, titles in columns:
            emtk.begin_child(child)
            draw_sections([sections[t] for t in titles], self, self.form, titles=True)
            emtk.end_child()
        self.end()


# ------------------------------------------------------------------- feature
class SettingsFeature(Feature):
    """Settings, Axis Control, the report tool and Help."""

    name = "settings"

    def __init__(self, app) -> None:
        super().__init__(app)
        from ...plotting.axis_display import AxisDisplay

        model = app.model
        labels = model.bundle.axis_labels if model.bundle.settings.get("axis_labels") else None
        #: What the plots show of their axes (View > Axis Control).
        self.display = AxisDisplay.from_label_settings(labels)
        model.axis_display = self.display
        #: The settings file in use: the one loaded last (Settings > Load settings).
        self.settings_file = pathlib.Path(model.bundle.path)
        self.window: Optional[Dialog] = None
        self.question: Optional[Confirm] = None
        self._file_answers: List[str] = []

    # --------------------------------------------------------------- hooks
    def actions(self) -> Dict[str, Callable[[], Any]]:
        return {
            "settings_hub": self.settings_hub,
            "performance_settings": self.performance_settings,
            "load_settings": self.load_settings,
            "save_axis_settings": self.save_axis_settings,
            "save_constants": self.save_constants,
            "save_equations": self.save_equations,
            "set_default_axis": self.set_default_axis,
            "axis_control": self.axis_control,
            "make_report": self.make_report,
            "help": self.help,
            "about": self.about,
            "update_app": self.update_app,
            **{action: (lambda code=code: self.set_language(code))
               for action, code in LANGUAGE_ACTIONS.items()},
        }

    def fields(self) -> Dict[str, tuple]:
        """``language_is_<code>`` (and ``language_is_system``): the Language menu's ticks."""
        return {f"{action.replace('language_', 'language_is_', 1)}":
                (lambda code=code: self.language_choice() == code, lambda _value: None)
                for action, code in LANGUAGE_ACTIONS.items()}

    def menu_entries(self) -> List[tuple]:
        """Settings menu entries (none: Settings relocated to File > Settings dialog)."""
        return []

    def available(self, action: str) -> Optional[bool]:
        if action not in self.actions():
            return None
        if action in WITHOUT_DATA:
            return True
        return self.app.model.has_data

    def animating(self) -> bool:
        return isinstance(self.window, ReportTool) and self.window.job is not None

    def draw_windows(self) -> bool:
        box = self.app.box
        window = self.window
        if window is not None:
            # A folder per frame; a question of the tool's own pauses the batch.
            if isinstance(window, ReportTool) and window.job is not None \
                    and self.question is None:
                window.step()
            window.draw(box)
            if window.done and self.window is window:
                self.window = None
        if self.question is not None:
            self.question.draw(box)
            if self.question.done:
                self.question = None
        return self.window is not None or self.question is not None

    def files_dropped(self, paths) -> bool:
        if isinstance(self.window, ReportTool) and self.window.job is None:
            self.window.add_dropped(paths)
            return True
        return False

    # ------------------------------------------------------------- helpers
    def message(self, title: str, text: str) -> None:
        self.app.message = (title, text)

    def ask(self, title: str, text: str, on_yes: Callable[[], None]) -> None:
        self.question = Confirm(self, title, text, on_yes)

    # ------------------------------------------------------------ Language
    @staticmethod
    def language_choice() -> str:
        """The language picked in Settings > Language; ``""`` follows the system."""
        from ...i18n import saved_language

        return saved_language()

    def set_language(self, code: str) -> None:
        """Settings > Language: remember *code* and show ndX in it from the next frame."""
        from ...i18n import save_language

        try:
            save_language(code)
        except OSError as exc:
            self.message(tr("Language"),
                         tr("Could not save the language: {error}").format(error=exc))

    def _io(self):
        return self.app.io_service

    def _axis_names(self) -> List[str]:
        model = self.app.model
        return [a.name for a in (model.x, model.y, model.z) if a.name]

    def _settings_dir(self) -> pathlib.Path:
        from ...settings import get_settings_path

        return get_settings_path()

    # ------------------------------------------------------------ Settings
    def open_settings(self) -> None:
        self.settings_hub()

    def settings_hub(self) -> None:
        """Settings > Settings...: Two-sided Settings Hub dialog with categories."""
        self.window = SettingsHubDialog(self)

    def performance_settings(self) -> None:
        self.window = PerformanceDialog(self)

    def load_settings(self) -> None:
        """Settings > Load settings: a ``*.settings.json`` and the files it names."""
        self._io().ask_open(tr("ndX settings file"),
                            [(tr("ndX settings"), ["*.settings.json"]),
                             (tr("All files"), ["*"])],
                            lambda paths: self.apply_settings(paths[0]))

    def apply_settings(self, path) -> None:
        """Take a settings file: colormap, axis settings, labels, equations, constants."""
        from ...plotting.colormap_lut import available_colormaps
        from ...settings.bundle import read_settings

        model = self.app.model
        bundle = read_settings(path)
        model.bundle.settings.update(bundle.settings)
        model.bundle.path = bundle.path
        self.settings_file = pathlib.Path(bundle.path)
        colormap = bundle.settings.get("colormap")
        if colormap and colormap in available_colormaps():
            model.colormap = str(colormap)
        model.axis_settings.update(bundle.axis_settings)
        if bundle.settings.get("axis_labels"):
            self.display.update_label_settings(bundle.axis_labels or {})
        if bundle.equations_path is not None:
            model.bundle.equations = bundle.equations
            model.bundle.equations_path = bundle.equations_path
            model.manager.equations = list(bundle.equations)
        model.bundle.constants.update(bundle.constants)
        # A plain dict: whoever keeps the constants live (the Parameters tab's
        # group) takes the values over from it on its next frame.
        constants = dict(model.manager.constants or {})
        constants.update(bundle.constants)
        model.manager.constants = constants
        if model.has_data:
            model.manager.compute_columns()
            model.source = model.manager.data_source
            model.invalidate()
            self.app.data_changed()

    def save_axis_settings(self) -> None:
        """Settings > Save settings > Axis settings: the axes in use, into an ``*.axis.json``."""
        from ...settings.persist import write_axis_settings

        model = self.app.model
        for key in ("x", "y", "z"):
            model.remember_axis(key)
        names = self._axis_names()
        self._io().ask_save(tr("Axis settings file"), [(tr("Axis file"), ["*.axis.json"])],
                            "mfd.axis.json",
                            lambda path: write_axis_settings(path, model.axis_settings, names))

    def _owner(self, attr: str, method: str):
        """``feature.<attr>.<method>`` of the feature that keeps that panel, or ``None``."""
        for other in self.app.features:
            panel = getattr(other, attr, None)
            if other is not self and callable(getattr(panel, method, None)):
                return getattr(panel, method)
        return None

    def save_constants(self) -> None:
        """Settings > Save settings > Constants: ``mfd.constants.json`` in the settings folder.

        The Parameters tab's own Save when it is there (values, bounds and
        fixed flags), as the Qt entry did; the values otherwise.
        """
        from ...settings.persist import constants_payload, read_json, write_constants

        owner = self._owner("constants", "save_parameters")
        if owner is not None:
            owner()
            return
        name = self.app.model.bundle.settings.get("constants") or "mfd.constants.json"
        path = self._settings_dir() / name
        values = dict(self.app.model.manager.constants)
        try:
            write_constants(path, constants_payload(values, read_json(path)))
        except OSError as exc:
            self.message(tr("Save constants"),
                         tr("Could not write {path}:\n{error}").format(path=path, error=exc))
            return
        self.message(tr("Save constants"), tr("Constants saved to {path}.").format(path=path))

    def save_equations(self) -> None:
        """Settings > Save settings > Equations: the equations into a YAML (Qt: not connected)."""
        from ...settings.persist import write_equations

        owner = self._owner("equations", "save_equations_file")
        if owner is not None:
            owner()
            return
        equations = list(self.app.model.manager.equations or [])
        name = self.app.model.bundle.settings.get("equations") or "mfd.equations.yaml"
        self._io().ask_save(tr("Equations file"), [(tr("Equations"), ["*.yaml", "*.yml"])],
                            pathlib.Path(name).name,
                            lambda path: write_equations(path, equations))

    def set_default_axis(self) -> None:
        """Settings > Set default axis: x, y, z, weight and colormap into the settings file,
        for the kind of table open (bursts and images keep separate defaults). Also stores
        the current axis ranges/bins into model.axis_settings and persists them."""
        from ...settings.persist import write_default_axes, write_axis_settings

        model = self.app.model
        kind = model.data_kind if model.has_data else "bursts"
        if kind == "bursts" and getattr(model, "excitation_mode", None):
            kind = f"bursts_{model.excitation_mode}"
        try:
            data = write_default_axes(self.settings_file, model.x.name, model.y.name,
                                      model.z.name, weight=model.weight_name or None,
                                      colormap=model.colormap,
                                      fallback=model.bundle.settings,
                                      kind=kind)
            # Also remember and persist the current axis ranges for x, y, z
            if model.has_data:
                for key in ("x", "y", "z"):
                    model.remember_axis(key)
                axis_file = self._settings_dir() / (model.bundle.settings.get("axis_settings") or "mfd.axis.json")
                write_axis_settings(axis_file, model.axis_settings, self._axis_names())
        except OSError as exc:
            self.message(tr("Set default axis"),
                         tr("Failed to save default axis settings:\n{error}").format(error=exc))
            return
        model.bundle.settings.update(data)
        self.message(tr("Set default axis"), tr("Default axis settings have been updated."))

    def save_label_settings(self) -> None:
        """Axis Control's Save: the axis titles and colour into the settings folder."""
        from ...plotting.axis_display import write_label_settings

        name = self.app.model.bundle.settings.get("axis_labels") or "axis_labels.yaml"
        path = self._settings_dir() / name
        try:
            write_label_settings(path, self.display.label_settings)
        except OSError as exc:
            self.message(tr("Axis Control"),
                         tr("Error saving axis label settings.\nDetails: {error}").format(
                             error=exc))
            return
        self.message(tr("Axis Control"),
                     tr("Axis label and font settings saved and applied successfully."))

    # --------------------------------------------------------------- View
    def axis_control(self) -> None:
        self.window = AxisControl(self)

    # --------------------------------------------------------------- File
    def make_report(self) -> None:
        self.window = ReportTool(self)

    # --------------------------------------------------------------- Help
    def help(self) -> None:
        self.window = TextWindow(self, tr("ndXplorer Help"), help_text(), height=440.0)

    def about(self) -> None:
        rows = "\n".join(f"{name}: {version}" for name, version in _versions())
        text = (tr("ndXplorer -- interactive exploration of multidimensional data "
                   "(single-molecule fluorescence, sampling, any table).")
                + f"\n\n{rows}\n\n"
                + tr("Author: Thomas-Otavio Peulen. License: {license}.").format(license=__license__)
                + f"\n{DOCS_URL}")
        self.window = TextWindow(self, tr("About ndXplorer"), text, height=380.0)

    def update_app(self) -> None:
        version = dict(_versions()).get("ndxplorer", tr("unknown"))
        if _in_browser():
            how = tr("In the browser the page loads the newest published build: reload the page.")
        else:
            how = (tr("Update with the package manager that installed ndXplorer:") + "\n"
                   "  conda update -c tpeulen ndxplorer\n"
                   "  pip install --upgrade ndxplorer\n"
                   + tr("Then restart ndXplorer."))
        self.window = TextWindow(self, tr("Update"),
                                 tr("Installed: ndXplorer {version}").format(version=version)
                                 + f"\n\n{how}", height=260.0)

    # ------------------------------------------------------------- capture
    def capture_actions(self) -> Dict[str, str]:
        return dict(QT_ACTIONS)

    def capture_ops(self) -> Dict[str, Callable]:
        return {"resize_dialog": self._op_resize, "click": self._op_click,
                "file_answer": self._op_file_answer}

    def capture_targets(self) -> Dict[str, Callable]:
        return {"dialog": self._dialog_box, "dialog:Report": self._report_box}

    def _dialog_box(self, _replay) -> Optional[tuple]:
        if self.app.message is not None:
            return None
        if self.question is not None:
            return self.question.box
        if self.app.io_service.busy:
            return None
        return self.window.box if self.window is not None else None

    def _report_box(self, _replay) -> Optional[tuple]:
        return self.window.box if isinstance(self.window, ReportTool) else None

    def _op_resize(self, replay, step: dict):
        """``resize_dialog``: the Qt dialog had to be enlarged to show every control;
        these dialogs are sized to hold theirs, so the step changes nothing."""
        if self.window is None:
            return False
        replay.settle()
        return True

    def _op_file_answer(self, replay, step: dict):
        """``file_answer``: the answer to the next file dialog this feature opens."""
        if self.window is None:
            return False
        self._file_answers.append(replay.dataset(step["path"]))
        self._answer_pending()
        return True

    def _answer_pending(self) -> None:
        service = self.app.io_service
        if self._file_answers and service.busy:
            service.answer(self._file_answers.pop(0))

    def _op_click(self, replay, step: dict):
        """``click`` on a button of this feature's dialog, found by its label."""
        import re

        match = re.fullmatch(r"button\('([^']+)'\)", step.get("widget", ""))
        window = self.window
        if match is None or window is None:
            return False
        label = match.group(1)
        for section in _buttons(window.spec):
            if section.get("label") == label:
                action = section["action"]
                replay.settle()
                rect = window.form.rects.get(action)
                if rect is not None:
                    replay.click_rect(rect)
                else:
                    getattr(window, action)()
                self._answer_pending()
                replay.settle(3)
                return True
        return False


def _copy(text: str) -> None:
    """Put *text* on the clipboard (the system's, or the page's in a browser)."""
    from emtk import clipboard

    clipboard.copy(text)


def _buttons(spec) -> List[dict]:
    """Every button of a spec, depth first."""
    found = []
    for section in spec.get("sections") or []:
        if section.get("type") == "button_row":
            found.extend(section.get("buttons") or [])
        found.extend(_buttons(section))
    return found


def create(app) -> SettingsFeature:
    return SettingsFeature(app)
