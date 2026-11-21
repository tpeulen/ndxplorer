"""The one parameter table of the app: records, edits and the right-click menu.

The Parameters tab, the Gaussian Fit tab, every overlay curve and the curve-fit
dialog show :class:`~ndxplorer.core.parameters.Parameter` objects the same way:
a ``data_table`` section declared once (``views/parameter_table.view.json``)
over a :class:`ParameterTable`. A feature's spec says
``{"type": "parameter_table", "table": "<attribute>"}`` and :func:`expand`
puts the section there, its model names prefixed with the attribute
(``"gaussian_table.rows"``), so one form can hold several tables.

What every table does:

* columns sized to their contents; a shortened cell shows its whole text as a
  tooltip;
* **Lo**/**Hi** show a bound, or ``−∞``/``∞`` where there is none -- a bound
  exists exactly where it is finite, so there is no separate *Bounds* switch;
  typing a number sets that side, ``∞``/``inf``/nothing removes it;
* **Fixed** is a check box; **Value** takes ``-`` and the typographic ``−``;
* **Link** is shown only while some parameter of the table is linked;
* right-click: *Copy*, *Paste*, *Link…* and *Unlink*;
* a **vector** (a parameter with one value per population,
  :meth:`~ndxplorer.core.parameters.Parameter.set_vector`) is an expandable
  row -- ``gamma [2]`` with its values summed up -- whose children are its
  global value and one row per population, each with its own value, fixed
  flag, bounds and link. The parent row's *Fixed* holds or frees every
  element; its menu is *Copy values*, *Paste values*, *Populations…* and
  *Make scalar*, and a scalar's menu adds *Make vector…*.

Toolkit-free: the menu is the app's, the link dialog the overlays feature's.
"""

from __future__ import annotations

import copy
import json
import math
import pathlib
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

__all__ = [
    "LOW",
    "HIGH",
    "ParameterTable",
    "bound_text",
    "copy_text",
    "clipboard_text",
    "edit_parameter",
    "expand",
    "is_unbounded_text",
    "parameter_record",
    "parent_key",
    "parse_number",
    "parse_populations",
    "plain_label",
    "vector_records",
]

from ..core.vector_constants import parse_populations  # noqa: E402,F401 - re-exported

#: What an unbounded side shows.
LOW, HIGH = "−∞", "∞"

_TEMPLATE = pathlib.Path(__file__).with_name("views") / "parameter_table.view.json"
_SECTION: Dict[str, Any] = {}
#: The app's clipboard for numbers (the system's has no paste here).
_CLIPBOARD = [""]


# ------------------------------------------------------------------- the spec
def _template() -> dict:
    if not _SECTION:
        with open(_TEMPLATE, "r", encoding="utf-8") as handle:
            _SECTION.update(json.load(handle)["section"])
    return copy.deepcopy(_SECTION)


#: The template's options that name something of the model.
_NAMES = ("source", "columns_source", "edited_call", "editable_call", "context_call",
          "selected_call", "delete_call", "expanded_attr", "step_call")

#: Keys owned by the parameter-table preprocessor and curve-form filtering.
#: The shared table's option vocabulary remains in its toolkit reader.
from emtk.view_form import COMMON_KEYS, TABLE_KEYS
from ..core.overlay_curves import KINDS
from ..i18n import tr

PARAMETER_TABLE_KEYS = COMMON_KEYS | TABLE_KEYS | frozenset({
    "table", "hidden_when", "visible_when", "title", *KINDS,
})
CURVE_SECTION_KEYS = frozenset(KINDS)
__all__ += ["PARAMETER_TABLE_KEYS", "CURVE_SECTION_KEYS"]


def section(table: str, **overrides: Any) -> dict:
    """The data_table section for the :class:`ParameterTable` at attribute *table*."""
    out = _template()
    options = out["options"]
    for key in _NAMES:
        options[key] = f"{table}.{options[key]}"
    for key, value in overrides.items():
        if key in ("hidden_when", "title", "visible_when"):
            out[key] = value
        else:
            options[key] = value
    return out


def expand(spec: dict) -> dict:
    """*spec* with every ``{"type": "parameter_table", ...}`` made the shared section."""
    def walk(sections):
        out = []
        for item in sections or ():
            if isinstance(item, dict) and item.get("type") == "parameter_table":
                extra = {k: v for k, v in item.items() if k not in ("type", "table")}
                out.append(section(str(item["table"]), **extra))
                continue
            if isinstance(item, dict) and isinstance(item.get("sections"), list):
                item = dict(item, sections=walk(item["sections"]))
            out.append(item)
        return out

    return dict(spec, sections=walk(spec.get("sections")))


def base_columns() -> List[dict]:
    return _template()["options"]["columns"]


# ------------------------------------------------------------------ the cells
def parse_number(text: Any) -> Optional[float]:
    """A typed number (``-``, ``−``, ``∞``, ``inf``), or ``None``."""
    from emtk.widgets.data_table import parse_number as parse

    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    try:
        return parse(str(text))
    except (TypeError, ValueError):
        return None


def is_unbounded_text(value: Any) -> bool:
    """Whether a typed bound means "no bound": empty, ``∞``, ``inf``, ``none``."""
    if isinstance(value, float):
        return math.isinf(value)
    text = str(value if value is not None else "").strip().lower().lstrip("+-−")
    return text in ("", "∞", "inf", "infinity", "none")


def bound_text(parameter: Any) -> Tuple[str, str]:
    """``(lo, hi)`` as the table shows them: the bound, or ``−∞``/``∞``."""
    if parameter is None or not bool(getattr(parameter, "bounds_on", False)):
        return LOW, HIGH
    lo, hi = float(parameter.lb), float(parameter.ub)
    return (f"{lo:.6g}" if math.isfinite(lo) else LOW), (f"{hi:.6g}" if math.isfinite(hi) else HIGH)


def plain_label(text: str) -> str:
    """``&sigma;<sub>x,1</sub>`` -> ``σx,1``: rich text as a table cell shows it."""
    import html

    return html.unescape(re.sub(r"</?sub>|</?sup>", "", str(text)))


def parameter_record(parameter: Any, key: Optional[str] = None, name: Optional[str] = None,
                     parent: str = "", note: str = "") -> dict:
    """One row: name, value, fixed, Lo/Hi, link; ``param`` names the parameter."""
    from ..core.parameter_registry import tooltip_of_parameter

    lo, hi = bound_text(parameter)
    link = getattr(parameter, "link", None) if getattr(parameter, "is_linked", False) else None
    pname = str(parameter.name)
    full_note = tooltip_of_parameter(pname, custom_note=note)
    return {
        "key": pname if key is None else key,
        "param": pname,
        "name": pname if name is None else name,
        "value": float(parameter.value),
        "fixed": bool(parameter.fixed),
        "lo": lo,
        "hi": hi,
        "link": str(getattr(link, "name", "")) if link is not None else "",
        "parent": parent,
        "note": full_note,
    }


def parent_key(name: str) -> str:
    """The row key of vector *name*'s parent row (never a parameter's name)."""
    return f"{name}[]"


def vector_records(parameter: Any, name: str) -> List[dict]:
    """A vector's rows: the parent (``name [n]``, the values summed up), then
    its global value and one row per population."""
    from ..core.vector_constants import DEFAULT_COLUMN, summary_text

    elements = parameter.elements
    state = parameter.vector_state()
    column = str(state.get("column") or DEFAULT_COLUMN)
    key = parent_key(parameter.name)
    rows = [{
        "key": key, "param": "", "vector": parameter.name,
        "name": f"{name} [{len(elements)}]",
        "value": summary_text([float(e.value) for e in elements]),
        "fixed": all(bool(e.fixed) for e in elements),
        "lo": "", "hi": "", "link": "", "parent": "",
        "note": (tr("{name}: one value per population, picked per burst by the column "
                    "'{column}' or mixed by the assignment probabilities. Right-click for "
                    "the vector's menu.") if state.get("probabilities") else
                 tr("{name}: one value per population, picked per burst by the column "
                    "'{column}'. Right-click for the vector's menu.")).format(
                     name=parameter.name, column=column),
    }, parameter_record(parameter, name="(global)", parent=key,
                        note=tr("{name}: the value of a burst in no population.").format(
                            name=parameter.name))]
    for element in elements:
        error = element.uncertainty()
        note = tr("{name}: population {label}").format(name=element.name, label=element.label)
        if error is not None:
            note += f", {float(element.value):.4g} ± {float(error):.2g}"
        rows.append(parameter_record(element, name=element.label, parent=key, note=note))
    return rows


def edit_parameter(parameter: Any, key: str, value: Any) -> bool:
    """Write one cell into *parameter*; ``False`` when refused (a typo, a link)."""
    if key == "value":
        number = parse_number(value)
        if number is None or not math.isfinite(number) or getattr(parameter, "is_linked", False):
            return False
        parameter.value = number
        return True
    if key == "fixed":
        parameter.fixed = bool(value)
        return True
    if key not in ("lo", "hi"):
        return False
    bounded = bool(parameter.bounds_on)
    if is_unbounded_text(value) or (parse_number(value) is not None
                                    and math.isinf(parse_number(value))):
        if not bounded:
            return True
        if key == "lo":
            parameter.lb = float("-inf")
        else:
            parameter.ub = float("inf")
        parameter.bounds_on = math.isfinite(float(parameter.ub if key == "lo" else parameter.lb))
        return True
    number = parse_number(value)
    if number is None:
        return False
    if not bounded:
        # The side not typed has no bound yet, whatever was stored for it.
        parameter.lb, parameter.ub = float("-inf"), float("inf")
    if key == "lo":
        parameter.lb = number
    else:
        parameter.ub = number
    parameter.bounds_on = True
    return True


# ---------------------------------------------------------------- clipboard
def copy_text(text: str) -> None:
    """Copy *text*: to the app's clipboard, and the system's where there is one."""
    _CLIPBOARD[0] = str(text)
    try:
        from emtk import clipboard

        clipboard.copy(_CLIPBOARD[0])
    except Exception:  # noqa: BLE001 - the app's own copy still pastes
        pass


def clipboard_text() -> str:
    return _CLIPBOARD[0]


class _TableRows(list):
    revision: int = 0


# -------------------------------------------------------------------- tables
class ParameterTable:
    """The model of one parameter table (see the module).

    Parameters
    ----------
    app : NdxApp
        For the context menu and the link dialog.
    parameters : callable
        ``() -> [Parameter, ...]``, read every frame.
    changed : callable, optional
        Called after the user changed a parameter here.
    label : callable, optional
        ``parameter -> str``: the *Name* shown (default: the plain label, else the name).
    name_tooltip : str, optional
        The *Name* column's tooltip.
    on_select, on_delete : callable, optional
        ``(parameter or None)`` when a row is selected, and on Delete.
    note : callable, optional
        ``parameter -> str``: the row's tooltip (where its value came from).
    """

    def __init__(self, app: Any, parameters: Callable[[], Sequence[Any]], *,
                 changed: Optional[Callable[[], None]] = None,
                 label: Optional[Callable[[Any], str]] = None, name_tooltip: str = "",
                 on_select: Optional[Callable[[Any], None]] = None,
                 on_delete: Optional[Callable[[Any], None]] = None,
                 note: Optional[Callable[[Any], str]] = None,
                 grouped: bool = False) -> None:
        self.app = app
        self.note = note or (lambda p: "")
        self.parameters = parameters
        self._changed = changed
        self.label = label or (lambda p: plain_label(getattr(p, "label_text", "") or p.name))
        self.name_tooltip = str(name_tooltip)
        self.on_select = on_select
        self.on_delete = on_delete
        self.grouped = bool(grouped)
        #: Row keys the table shows open (a tree's parents); the table shares it.
        from ..core.parameter_registry import PARAMETER_GROUPS
        self.expanded: set = {f"group:{g}" for g in PARAMETER_GROUPS} if self.grouped else set()
        self.revision: int = 0
        self._rows: List[dict] = _TableRows()
        self._token: Any = None

    # -- what the spec reads ------------------------------------------------------
    def records(self) -> List[dict]:
        """The rows, built afresh: a scalar is one row, a vector a tree."""
        from ..core.parameter_registry import PARAMETER_GROUPS, get_parameter_info
        params = list(self.parameters())
        if not self.grouped:
            rows: List[dict] = []
            for p in params:
                if getattr(p, "is_vector", False):
                    rows.extend(vector_records(p, self.label(p)))
                else:
                    rows.append(parameter_record(p, name=self.label(p), note=str(self.note(p) or "")))
            return rows

        rows = []
        grouped_params: Dict[str, List[Any]] = {g: [] for g in PARAMETER_GROUPS}
        for p in params:
            g = get_parameter_info(p.name).group
            if g not in grouped_params:
                grouped_params["Custom Parameters"].append(p)
            else:
                grouped_params[g].append(p)

        for g in PARAMETER_GROUPS:
            group_list = grouped_params.get(g, [])
            if not group_list:
                continue
            group_key = f"group:{g}"
            all_fixed = len(group_list) > 0 and all(
                all(bool(el.fixed) for el in p.elements) if getattr(p, "is_vector", False) else bool(p.fixed)
                for p in group_list
            )
            rows.append({
                "key": group_key,
                "param": "",
                "vector": "",
                "name": g,
                "value": "",
                "fixed": all_fixed,
                "lo": "",
                "hi": "",
                "link": "",
                "parent": "",
                "note": tr("Parameter group: {group}").format(group=g),
            })
            for p in group_list:
                if getattr(p, "is_vector", False):
                    vrows = vector_records(p, self.label(p))
                    vrows[0]["parent"] = group_key
                    rows.extend(vrows)
                else:
                    rows.append(parameter_record(p, name=self.label(p), parent=group_key,
                                                 note=str(self.note(p) or "")))
        return rows

    def rows(self) -> List[dict]:
        """:meth:`records`, as the same list while their content is the same.

        A data table rebinds on a new list, which would reset its order and an
        open edit every frame.
        """
        rows = self.records()
        token = tuple(tuple(sorted(r.items(), key=lambda kv: kv[0])) for r in rows)
        if token != self._token:
            self.revision += 1
            self._token = token
            self._rows = _TableRows(rows)
            self._rows.revision = self.revision
        return self._rows

    def columns(self) -> List[dict]:
        """The shared columns; *Link* only while some parameter is linked."""
        columns = base_columns()
        if self.name_tooltip:
            columns[0]["tooltip"] = self.name_tooltip
        if any(r.get("link") for r in self.rows()):
            return columns
        return [c for c in columns if c["key"] != "link"]

    def _flat(self) -> List[Any]:
        return [q for p in self.parameters()
                for q in (p.flat() if hasattr(p, "flat") else [p])]

    def parameter(self, record: Any) -> Any:
        """The parameter a row stands for (``None`` for a row that is not one)."""
        if not isinstance(record, dict) or not record.get("param"):
            return None
        name = record["param"]
        return next((p for p in self._flat() if p.name == name), None)

    def vector(self, record: Any) -> Any:
        """The vector a parent row stands for (``None`` for any other row)."""
        if not isinstance(record, dict) or not record.get("vector"):
            return None
        name = record["vector"]
        return next((p for p in self.parameters() if p.name == name), None)

    def cell_editable(self, record: Any, key: str) -> bool:
        if not isinstance(record, dict):
            return False
        if str(record.get("key", "")).startswith("group:"):
            return key == "fixed"         # holds or frees every parameter in the group
        if self.vector(record) is not None:
            return key == "fixed"         # holds or frees every element
        parameter = self.parameter(record)
        if parameter is None:
            return False
        return not (key == "value" and getattr(parameter, "is_linked", False))

    def edit(self, record: Any, key: str, value: Any) -> None:
<<<<<<< ours
        if isinstance(record, dict) and str(record.get("key", "")).startswith("group:"):
            if key == "fixed":
                from ..core.parameter_registry import get_parameter_info
                gname = record.get("name", "")
                for p in self.parameters():
                    match = (get_parameter_info(p.name).group == gname)
=======
        if not isinstance(record, dict):
            return
        if str(record.get("key", "")).startswith("group:"):
            if key == "fixed":
                from ..core.parameter_registry import PARAMETER_GROUPS, get_parameter_info
                group_name = str(record["key"])[len("group:"):]
                for p in self.parameters():
                    g = get_parameter_info(p.name).group
                    match = (g == group_name) or (group_name == "Custom Parameters" and g not in PARAMETER_GROUPS)
>>>>>>> theirs
                    if match:
                        if getattr(p, "is_vector", False):
                            for element in p.elements:
                                element.fixed = bool(value)
                        else:
                            p.fixed = bool(value)
                self.changed()
            return
        vector = self.vector(record)
        if vector is not None:
            if key == "fixed":
                for element in vector.elements:
                    element.fixed = bool(value)
                self.changed()
            return
        parameter = self.parameter(record)
        if parameter is not None and edit_parameter(parameter, key, value):
            self.changed()

    def step(self, record: Any, key: str, direction: int, modifiers: int = 0,
             current_text: str = "") -> Optional[str]:
        """Step/nudge parameter value on Up/Down arrow key while editing."""
        if not isinstance(record, dict) or key not in ("value", "lo", "hi"):
            return None
        if str(record.get("key", "")).startswith("group:"):
            return None
        parameter = self.parameter(record)
        if parameter is None or (key == "value" and getattr(parameter, "is_linked", False)):
            return None

        from ..core.parameter_registry import get_parameter_info
        info = get_parameter_info(parameter.name)
        step_val = info.step

        from emtk.events import SHIFT_MODIFIER, ALT_MODIFIER
        if modifiers & SHIFT_MODIFIER:
            step_val *= 10.0
        elif modifiers & ALT_MODIFIER:
            step_val *= 0.1

        cur = None
        if current_text:
            parsed = parse_number(current_text)
            if parsed is not None and math.isfinite(parsed):
                cur = parsed
        if cur is None:
            if key == "value":
                cur = float(parameter.value)
            elif key == "lo":
                cur = float(parameter.lb) if getattr(parameter, "bounds_on", False) and math.isfinite(float(parameter.lb)) else 0.0
            else:
                cur = float(parameter.ub) if getattr(parameter, "bounds_on", False) and math.isfinite(float(parameter.ub)) else 1.0

        new_val = cur + direction * step_val

        if key == "value":
            if info.lb is not None and math.isfinite(info.lb):
                new_val = max(info.lb, new_val)
            if info.ub is not None and math.isfinite(info.ub):
                new_val = min(info.ub, new_val)
            if getattr(parameter, "bounds_on", False):
                if math.isfinite(float(parameter.lb)):
                    new_val = max(float(parameter.lb), new_val)
                if math.isfinite(float(parameter.ub)):
                    new_val = min(float(parameter.ub), new_val)
            new_val = float(f"{new_val:.6g}")
            parameter.value = new_val
        elif key == "lo":
            new_val = float(f"{new_val:.6g}")
            parameter.lb = new_val
            parameter.bounds_on = True
        elif key == "hi":
            new_val = float(f"{new_val:.6g}")
            parameter.ub = new_val
            parameter.bounds_on = True

        self.changed()
        return f"{new_val:.6g}"

    def select(self, record: Any) -> None:
        if self.on_select is not None:
            self.on_select(self.parameter(record))

    def delete(self, record: Any) -> None:
        parameter = self.parameter(record)
        if self.on_delete is not None and parameter is not None:
            self.on_delete(parameter)

    def changed(self) -> None:
        self.revision += 1
        if isinstance(self._rows, _TableRows):
            self._rows.revision = self.revision
        if self._changed is not None:
            self._changed()

    # -- the menu -------------------------------------------------------------------
    def menu_entries(self, record: Any, key: str) -> List[Tuple[str, Callable[[], Any]]]:
        """Copy, Paste, Link…, Unlink; a vector's own menu; *Make vector…* on a scalar."""
        if not isinstance(record, dict) or str(record.get("key", "")).startswith("group:"):
            return []
        vector = self.vector(record)
        if vector is not None:
            entries = [(tr("Copy values"), lambda: copy_text(
                           "\t".join(repr(float(e.value)) for e in vector.elements))),
                       (tr("Paste values"), lambda: self.paste_vector(vector))]
            if self._vector_dialog() is not None:
                entries.append((tr("Populations…"), lambda: self._vector_dialog()(vector, self)))
            entries.append((tr("Make scalar"), lambda: self.make_scalar(vector)))
            return entries
        parameter = self.parameter(record)
        if parameter is None:
            return []
        entries = [(tr("Copy"), lambda: copy_text(repr(float(parameter.value)))),
                   (tr("Paste"), lambda: self.paste(parameter))]
        if self._linker() is not None:
            entries.append((tr("Link…"), lambda: self._linker()(parameter, self)))
        if getattr(parameter, "is_linked", False):
            entries.append((tr("Unlink"), lambda: self.unlink(parameter)))
        if not record.get("parent") and hasattr(parameter, "set_vector") \
                and self._vector_dialog() is not None:
            entries.append((tr("Make vector…"), lambda: self._vector_dialog()(parameter, self)))
        return entries

    def menu(self, record: Any, key: str, where) -> None:
        entries = self.menu_entries(record, key)
        if entries:
            open_menu(self.app, entries, where)

    def paste(self, parameter: Any) -> None:
        number = parse_number(clipboard_text())
        if number is not None and math.isfinite(number) \
                and not getattr(parameter, "is_linked", False):
            parameter.value = number
            self.changed()

    def unlink(self, parameter: Any) -> None:
        parameter.link = None
        self.changed()

    # -- vectors ----------------------------------------------------------------
    def column_options(self) -> List[str]:
        """The burst columns a vector can pick its populations by."""
        from ..core.vector_constants import DEFAULT_COLUMN

        model = getattr(self.app, "model", None)
        names = list(model.parameter_names) if getattr(model, "has_data", False) else []
        return [DEFAULT_COLUMN] + [n for n in names if n != DEFAULT_COLUMN]

    def set_populations(self, parameter: Any, populations: Sequence[str],
                        column: Optional[str] = None) -> None:
        """Make *parameter* a vector over *populations* (or change them), and open it.

        A population it already has keeps its element; a new one starts at the
        global value.
        """
        parameter.set_populations(populations, column=column)
        self.expanded.add(parent_key(parameter.name))
        self.changed()

    def make_scalar(self, parameter: Any) -> None:
        """A vector becomes its global value: the elements go."""
        parameter.to_scalar()
        self.changed()

    def paste_vector(self, parameter: Any) -> None:
        """Paste one number per population (tabs, commas or spaces between)."""
        numbers = [parse_number(t) for t in clipboard_text().replace(",", " ").split()]
        elements = parameter.elements
        if len(numbers) != len(elements) or any(n is None or not math.isfinite(n)
                                                for n in numbers):
            self.app.message = (tr("Paste values"),
                                tr("{name} has {n} populations; the clipboard holds "
                                   "{count} number(s).").format(
                                    name=parameter.name, n=len(elements), count=len(numbers)))
            return
        for element, number in zip(elements, numbers):
            if not element.is_linked:
                element.value = number
        self.changed()

    def _vector_dialog(self) -> Optional[Callable[[Any, "ParameterTable"], None]]:
        """The overlays feature's *Populations* dialog, when that feature is loaded."""
        for feature in getattr(self.app, "features", ()):
            opener = getattr(feature, "open_populations", None)
            if callable(opener):
                return opener
        return None

    def _linker(self) -> Optional[Callable[[Any, "ParameterTable"], None]]:
        """The overlays feature's link dialog, when that feature is loaded."""
        for feature in getattr(self.app, "features", ()):
            opener = getattr(feature, "open_link", None)
            if callable(opener):
                return opener
        return None


def open_menu(app: Any, entries: Sequence[Tuple[str, Callable[[], Any]]], where) -> None:
    """A context menu of ``(label, action)`` rows at *where*, opened by the app."""
    from emtk.widgets.menus import MenuItem

    items = [MenuItem(label) for label, _ in entries]
    actions = {id(item): action for item, (_, action) in zip(items, entries)}
    app.open_menu(items, float(where[0]), float(where[1]), lambda item: actions[id(item)]())
