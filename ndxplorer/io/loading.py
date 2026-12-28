"""Opening data, without a window: which reader, which dialog, and what then.

Both GUIs open files the same way, and this module is that way:

* :data:`IMPORTERS` -- the File > Import entries as data: what the file
  dialog is called, whether it asks for files or a folder, its filters, and the
  title of the merge question;
* :func:`kind_for_paths` -- the dispatch a drop and ``--file`` use (a
  ``.cs.pto`` is a ChiSurf project, read by :mod:`.project_reader`);
* :func:`reader_for` / :func:`read` / :func:`load` -- the reader for a kind,
  and the load the app runs on its worker (read, then compute the equation
  columns);
* :data:`MERGE_CHOICES` / :func:`merge` -- the merge question and what each
  answer does to the table on screen;
* :func:`working_path_for` / :func:`window_title` -- what the window shows
  about what was opened.

The emtk app (``ndxplorer.app.features.io``) draws the dialogs and runs the
load on a worker; it decides nothing this module decides.
"""

from __future__ import annotations

import functools
import pathlib
import numpy as np
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

from ..i18n import mark
from ..logging_config import logging

__all__ = [
    "IMPORTERS",
    "Importer",
    "MERGE_CHOICES",
    "MERGE_PROMPT",
    "filter_string",
    "kind_for_paths",
    "split_member_address",
    "load",
    "merge",
    "merge_choice",
    "read",
    "reader_for",
    "window_title",
    "working_path_for",
]

Paths = Union[str, pathlib.Path, Sequence[Union[str, pathlib.Path]]]


@dataclass(frozen=True)
class Importer:
    """One way in: a File > Import entry.

    Attributes
    ----------
    kind : str
        What :func:`reader_for` dispatches on.
    title : str
        The file dialog's caption.
    mode : str
        ``"open"`` (files) or ``"folder"``.
    filters : tuple
        ``((label, (patterns...)), ...)``; see :func:`filter_string`.
    merge_title : str
        The caption of the merge question asked when data is already loaded.
    multiple : bool
        Whether several files can be chosen at once.
    """

    kind: str
    title: str
    mode: str
    filters: Tuple[Tuple[str, Tuple[str, ...]], ...]
    merge_title: str
    multiple: bool = False


#: The importers, by kind. The captions and filters are the Qt window's.
IMPORTERS: Dict[str, Importer] = {
    importer.kind: importer
    for importer in (
        Importer("csv", mark("Comma separated value files"), "open",
                 ((mark("Text files"), ("*.csv", "*.dat", "*.er4", "*.txt")),
                  (mark("All files"), ("*.*",))),
                 mark("Open CSV Files"), multiple=True),
        Importer("burst_dir", mark("Burst analysis folder"), "folder", (),
                 mark("Open SmFRET Files")),
        Importer("mfd_hdf5", mark("MFD HDF5 files"), "open",
                 ((mark("HDF5 files"), ("*.h5", "*.hdf5")), (mark("ZIP files"), ("*.zip",)),
                  (mark("All Files"), ("*.*",))),
                 mark("Open MFD HDF5 Files"), multiple=True),
        Importer("cs_sampling", mark("Open sampling folder"), "folder", (),
                 mark("Open Sampling Files")),
        Importer("er4", mark("ChiSurf sampling files"), "open",
                 ((mark("Sampling files"), ("*.er4",)), (mark("All files"), ("*.*",))),
                 mark("Open Sampling Files"), multiple=True),
        Importer("pto", mark("PTO Measurement Containers"), "open",
                 ((mark("PTO files"), ("*.pto",)), (mark("All Files"), ("*.*",))),
                 mark("Open PTO Container")),
        Importer("bcif", mark("BinaryCIF burst tables"), "open",
                 ((mark("BinaryCIF files"), ("*.bcif",)),), mark("Open BinaryCIF")),
        Importer("cs_project", mark("ChiSurf project"), "open",
                 ((mark("ChiSurf projects"), ("*.cs.pto",)),), mark("Open ChiSurf Project")),
    )
}

#: The merge question, as the Qt window asks it.
MERGE_PROMPT = mark("How do you want to merge the new data?")

#: ``(merge mode or None for replace, label)``, in the order they are offered;
#: the first is the default.
MERGE_CHOICES: Tuple[Tuple[Optional[str], str], ...] = (
    (None, mark("Replace existing data")),
    ("columns", mark("Append as columns (add new columns, rows must match)")),
    ("rows", mark("Append as rows (add new rows of existing columns)")),
)


def merge_choice(index: int) -> Tuple[bool, str]:
    """``(append, merge_mode)`` for the *index*-th of :data:`MERGE_CHOICES`."""
    mode = MERGE_CHOICES[int(index)][0]
    return (mode is not None, mode or "columns")


def filter_string(filters) -> str:
    """The filters as a Qt filter string: ``"Text files (*.csv *.dat);;All files (*.*)"``."""
    return ";;".join(f"{label} ({' '.join(patterns)})" for label, patterns in filters)


def _as_list(paths: Paths) -> List[str]:
    if paths is None or isinstance(paths, bool):
        return []
    if isinstance(paths, (str, pathlib.Path)):
        return [str(paths)]
    return [str(p) for p in paths]


def split_member_address(path) -> Tuple[Optional[pathlib.Path], str]:
    """Split an address into a member of a container: ``m000.pto/<run>`` -> (``m000.pto``,
    ``<run>``); ``p.cs.pto/m000.pto/<run>`` -> (``p.cs.pto``, ``m000.pto/<run>``).

    The container is the shortest leading part that is an existing ``.pto`` file (what ChiSurf
    hands over for a burst run). ``(None, "")`` when *path* is not inside a container.
    """
    p = pathlib.Path(str(path))
    parts = p.parts
    for i in range(1, len(parts)):
        head = pathlib.Path(*parts[:i])
        if head.suffix.lower() == ".pto" and head.is_file():
            return head, "/".join(parts[i:])
    return None, ""


def kind_for_paths(paths: Paths) -> str:
    """The importer a drop or ``--file`` uses for *paths*.

    A folder with a ``parameters.json`` is a sampling folder, any other folder
    a burst-analysis folder; then by the first file's extension: ``.er4``
    sampling, ``.h5``/``.hdf5``/``.zip`` an analysis file, ``.cs.pto`` a
    ChiSurf project (its stored sampling chains), ``.pto`` a measurement
    container, and anything else a text table (``.csv``, ``.dat``, ``.txt``, a
    single ``.bur``).
    """
    items = _as_list(paths)
    if not items:
        return "csv"
    first = pathlib.Path(items[0])
    if first.is_dir():
        return "cs_sampling" if (first / "parameters.json").exists() else "burst_dir"
    suffix = first.suffix.lower()
    if suffix == ".er4":
        return "er4"
    if suffix in (".h5", ".hdf5", ".zip"):
        return "mfd_hdf5"
    if [s.lower() for s in first.suffixes[-2:]] == [".cs", ".pto"]:
        return "cs_project"
    if suffix == ".pto":
        return "pto"
    if suffix == ".bcif":
        return "bcif"
    return "csv"


def reader_for(kind: Optional[str], paths: Paths,
               merge_mode: str = "columns",
               store: Optional[str] = None) -> Tuple[Callable, object]:
    """``(reader, argument)``: the reader for *kind* and what to hand it.

    A folder chosen for a burst analysis that turns out to hold a
    ``parameters.json`` is read as the sampling folder it is. A text import
    that picked ``.er4`` files reads them as sampling chains, and so are HDF5
    files that are ChiSurf's sampling chains, whatever their *kind*. A ChiSurf
    project reads its stored table *store* (the only one when ``None``).
    """
    from . import reader

    items = _as_list(paths)
    kind = kind or kind_for_paths(items)
    if kind in ("burst_dir", "cs_sampling", "sampling_folder") and items:
        folder = pathlib.Path(items[0])
        if kind != "burst_dir" or (folder.is_dir() and (folder / "parameters.json").exists()):
            return reader.read_sampling_folder, str(folder)
        return reader.read_burst_analysis, str(folder)
    if kind == "er4":
        return reader.read_csv_sampling, items
    if kind == "mfd_hdf5" and items and all(map(reader.is_sampling_chain_hdf5, items)):
        # Chains of one posterior: stacked with *chain* and *draw*, never put side by side.
        return reader.read_csv_sampling, items
    if kind == "mfd_hdf5":
        return functools.partial(reader.read_mfd_hdf5, merge_mode=merge_mode), items
    if kind == "cs_project":
        from .project_reader import read_store

        return functools.partial(read_store, store=store), items[0]
    if kind == "pto":
        from .pto_reader import read_container

        # *store* names one of the container's tables when it holds several
        # (``pto_reader.list_tables``); none means the newest.
        return functools.partial(read_container, table=store), items[0]
    if kind == "bcif":
        return _read_burst_bcif, items[0]
    if any(p.lower().endswith(".er4") for p in items):
        return reader.read_csv_sampling, items
    return reader.read_csv, items


def _read_burst_bcif(path):
    """Read the dictionary-defined burst table and retain its provenance."""
    from chisurf.plugins.core.formats.fluorescence.burst_bcif import read_burst_bcif
    from ..core.data_source import DataSource

    store, provenance = read_burst_bcif(path)
    source = DataSource(store)
    # T4L files contain the dictionary item names, while ChiSurf's own
    # calculations currently use the dictionary's declared column labels.
    for canonical, label in (("file", "First File"), ("last_file", "Last File"),
                             ("first_photon", "First Photon"), ("last_photon", "Last Photon"),
                             ("duration_ms", "Duration (ms)"), ("n_photons", "Number of Photons")):
        if canonical in source.parameter_names and label not in source.parameter_names:
            source.rename_column(canonical, label)
    if "First File" in source.parameter_names and "Last File" not in source.parameter_names:
        source.set_column("Last File", source.column_items(source.parameter_names.index("First File")))
    if provenance.get("operation_type") == "burst_selection":
        source.provenance = {"artifacts": {"burst_table": {
            "operation_type": "burst_selection", "settings": provenance.get("settings") or {}}},
            "record": provenance}
    else:
        source.provenance = {"record": provenance}
    return source


def current_names(source) -> List[str]:
    """Rename *source*'s columns written before the current names, in place.

    The one read-side rename of older tables
    (:func:`ndxplorer.core.detector_names.current_name`): ``Tau (green)`` ->
    ``Tau (G|G)``, ``Green Count Rate (KHz)`` -> ``G|G Count Rate (KHz)``,
    ``S prompt green (kHz) | 0-2048`` -> ``S prompt G|G (kHz) | 0:2048``. A
    name already taken is left as it is. Returns the renamed columns' new names.
    """
    from ..core.detector_names import current_name

    names = list(source.parameter_names)
    taken = set(names)
    renamed = []
    for name in names:
        new = current_name(name)
        if new != name and new not in taken and source.rename_column(name, new):
            taken.add(new)
            renamed.append(new)
    return renamed


def read(paths: Paths, kind: Optional[str] = None, merge_mode: str = "columns",
         store: Optional[str] = None):
    """Read *paths* with the reader for *kind*; the raw table, no equation columns."""
    data_reader, argument = reader_for(kind, paths, merge_mode, store)
    source = data_reader(argument)
    if source is not None and hasattr(source, "rename_column"):
        current_names(source)
    if source is not None and hasattr(source, "source_paths"):
        # Remembered on the table itself: "Send selection to" must find the
        # measurement files a bare ``First File`` name stands for, and the
        # process's working directory is not where they are.
        source.source_paths = [str(pathlib.Path(p).expanduser().resolve())
                               for p in _as_list(paths)]
        if len(source.source_paths) == 1:
            source.row_source_paths = np.full(source.size, source.source_paths[0], dtype=object)
            provenance = getattr(source, "provenance", None) or {}
            source.source_provenances = {source.source_paths[0]: provenance}
            run = provenance.get("run")
            if run:
                source.source_runs = {source.source_paths[0]: str(pathlib.Path(source.source_paths[0]) / str(run))}
    return source


def load(paths: Paths, kind: Optional[str] = None, merge_mode: str = "columns",
         equations=None, constants=None, store: Optional[str] = None):
    """Read *paths* and compute the equation columns: a whole load.

    This is what the Qt window runs on its worker thread and what the emtk
    app runs on its own: the expensive part, with nothing on screen touched.

    Parameters
    ----------
    paths : str or sequence of str
        What was chosen.
    kind : str, optional
        The importer (:data:`IMPORTERS`); :func:`kind_for_paths` otherwise.
    merge_mode : str
        How several analysis files combine (``read_mfd_hdf5``).
    equations, constants
        The window's; the equation columns are computed when given.
    store : str, optional
        Which stored table of a ChiSurf project (``kind="cs_project"``) or of a
        measurement container (``kind="pto"``).

    Returns
    -------
    DataSource
        Possibly empty (a folder with nothing readable in it).
    """
    source = read(paths, kind, merge_mode, store)
    if source is not None and not source.empty and (equations or constants):
        from ..core.excitation_mode import equations_for_mode, excitation_mode

        logging.info("Computing columns for %s rows", source.size)
        mode = excitation_mode(getattr(source, "provenance", None))
        source.compute_columns(constants=constants or {}, equations=equations_for_mode(equations, mode))
    return source


def merge(current, new, mode: str, warn: Optional[Callable[[str, str], None]] = None) -> bool:
    """Put *new* into *current* as the merge question's answer says.

    ``"columns"`` adds the new table's columns (the rows must match),
    ``"rows"`` appends its rows of the shared columns. *warn(title, text)* is
    told why something was left out or the merge refused.

    Returns
    -------
    bool
        Whether *current* changed (or holds *new* when it was empty).
    """
    if current is None or current.empty:
        return False
    return bool(current.merge(new, mode=mode, warn=warn))


def working_path_for(paths: Paths) -> str:
    """The working path after opening *paths*: the folder the first one is in.

    A burst-analysis folder's working path is the folder holding it -- the
    Qt window's rule, so a Browse after an open starts beside the data.
    """
    items = _as_list(paths)
    if not items:
        return ""
    return str(pathlib.Path(items[0]).parent)


def window_title(paths: Paths) -> str:
    """``"ndX - <name>"`` (``" (+n)"`` for more): what the window is titled after an open."""
    items = _as_list(paths)
    if not items:
        return "ndX"
    title = f"ndX - {pathlib.Path(items[0]).name}"
    if len(items) > 1:
        title += f" (+{len(items) - 1})"
    return title
