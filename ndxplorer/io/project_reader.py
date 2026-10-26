"""Read the tables a ChiSurf project (``.cs.pto``) carries, without ChiSurf.

A ChiSurf project is a PTO container: one ``chisurf.project`` object (the
project state) and a set of ``chisurf.project-entry`` objects -- named byte
entries the project embeds. A fit's sampling run is kept as such entries, named
``sampling/<fit uid>/chain.er4`` (the draws, one row per draw, as the
tab-separated table ChiSurf's sampler writes beside a run) and
``sampling/<fit uid>/diagnostics.json`` (its convergence report).

The chain tables are *stores* this module lists and reads: plain text, so
tttrlib's container reader and its CSV reader are all that is needed.

A project also embeds each photon dataset's **analysis container**
(``project.cs.pto/<name>.pto``): a measurement container holding that
dataset's burst runs and every per-burst table computed from them. Its runs are
stores too, named ``<name>.pto/<run>``, and are read by the burst-analysis
reader (:mod:`ndxplorer.io.pto_reader`) -- the same read as a ``.pto`` opened on
its own.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import tempfile
from typing import Dict, Iterator, List, Optional, Union

from ndxplorer.core.data_source import DataSource
from ndxplorer.i18n import tr

__all__ = ["ENTRY_KIND", "SUFFIX", "is_project", "list_stores", "nested_reads", "read_store"]

#: The PTO object kind of a project's embedded entries (ChiSurf's
#: ``chisurf.core.project.pto``).
ENTRY_KIND = "chisurf.project-entry"

#: What a ChiSurf project is called on disk.
SUFFIX = (".cs", ".pto")

#: The extension of an embedded measurement (analysis) container.
_CONTAINER_SUFFIX = ".pto"

#: Entry names of the stores: sampling chains.
_STORE_PREFIX = "sampling/"
_STORE_SUFFIX = ".er4"

PathLike = Union[str, pathlib.Path]


def is_project(path: PathLike) -> bool:
    """Whether *path* names a ChiSurf project (``*.cs.pto``)."""
    suffixes = [s.lower() for s in pathlib.Path(path).suffixes[-2:]]
    return suffixes == list(SUFFIX)


def _entries(path: PathLike) -> Dict[str, bytes]:
    """The project's store entries, by name: what :func:`list_stores` lists.

    The same container calls ChiSurf's own reader makes; only entries of
    :data:`ENTRY_KIND` naming a sampling chain are read.
    """
    import tttrlib

    source = pathlib.Path(path)
    if not source.is_file():
        raise FileNotFoundError(tr("No such project: {path}").format(path=source))
    handle = tttrlib.PtoFile()
    if not handle.open(str(source)):
        raise OSError(tr("Could not open {path}: {error}").format(path=source,
                                                              error=handle.error()))
    try:
        found: Dict[str, bytes] = {}
        for obj in handle.objects():
            name = str(obj.name)
            if (obj.kind == ENTRY_KIND and name.startswith(_STORE_PREFIX)
                    and name.endswith(_STORE_SUFFIX)):
                found[name] = bytes(handle.read(obj.uid))
        return found
    finally:
        handle.close()


def _store(data: bytes):
    """A chain entry's bytes as a ``tttrlib.DataStore`` (tttrlib reads files)."""
    import tttrlib

    handle, scratch = tempfile.mkstemp(suffix=_STORE_SUFFIX)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        return tttrlib.read_csv(scratch, delimiter="\t", has_header=True)
    finally:
        os.unlink(scratch)


def _embedded_containers(path: PathLike) -> List[str]:
    """The names of the measurement containers the project embeds (``<name>.pto``)."""
    import tttrlib

    handle = tttrlib.PtoFile()
    if not handle.open(str(path)):
        raise OSError(tr("Could not open {path}: {error}").format(path=path,
                                                              error=handle.error()))
    try:
        return [str(obj.name) for obj in handle.objects()
                if str(obj.name).lower().endswith(_CONTAINER_SUFFIX) and int(obj.size) > 0
                and obj.kind != ENTRY_KIND]
    finally:
        handle.close()


def nested_reads() -> bool:
    """Whether tttrlib reads a member of a container in place (``project.cs.pto/m000.pto``)."""
    import tttrlib

    return hasattr(tttrlib, "split_address")


@contextlib.contextmanager
def _container_file(path: PathLike, name: str) -> Iterator[pathlib.Path]:
    """The embedded container *name* of the project *path*, as something the burst reader opens."""
    if nested_reads():
        yield pathlib.Path(f"{path}/{name}")
        return
    # FALLBACK (2026-10-26): tttrlib 0.27 has no nested addresses, so the member is
    # extracted to a temporary file and read there. Delete this branch with the relock
    # onto a tttrlib that has tttrlib.split_address.
    import tttrlib

    handle = tttrlib.PtoFile()
    if not handle.open(str(path)):
        raise OSError(tr("Could not open {path}: {error}").format(path=path,
                                                              error=handle.error()))
    scratch = pathlib.Path(tempfile.mkdtemp(prefix="ndx-project-"))
    target = scratch / pathlib.PurePosixPath(name).name
    try:
        uid = next((o.uid for o in handle.objects() if str(o.name) == name), None)
        if uid is None or not handle.extract(uid, str(target)):
            raise FileNotFoundError(tr("{name} holds no {member}").format(
                name=pathlib.Path(path).name, member=name))
        handle.close()
        yield target
    finally:
        if handle.is_open():
            handle.close()
        target.unlink(missing_ok=True)
        scratch.rmdir()


def _runs(path: PathLike) -> List[dict]:
    """The burst runs of the project's embedded containers, as stores (``<name>.pto/<run>``)."""
    from ndxplorer.io.pto_reader import list_tables

    out = []
    for name in _embedded_containers(path):
        with _container_file(path, name) as container:
            for table in list_tables(container):
                out.append({
                    "name": f"{name}/{table['run']}" if table["run"] else name,
                    "rows": table["rows"],
                    "columns": table["columns"],
                    "kind": "bursts",
                    "container": name,
                    "table": table["name"],
                })
    return out


def list_stores(path: PathLike) -> List[dict]:
    """The tables a project carries: each stored sampling chain, and each burst run of an
    embedded analysis container.

    Parameters
    ----------
    path : str or pathlib.Path
        A ``.cs.pto`` file.

    Returns
    -------
    list of dict
        ``{"name", "rows", "columns", "kind"}`` per store: a chain (``kind`` "chain": the entry
        name, the number of draws, its parameters), then a burst run (``kind`` "bursts":
        ``<container>/<run>``, its bursts and the columns of its burst table).
    """
    stores = []
    for name, data in sorted(_entries(path).items()):
        store = _store(data)
        stores.append({
            "name": name,
            "rows": int(store.n_rows()),
            "columns": [str(store.column(i).name()) for i in range(store.n_columns())],
            "kind": "chain",
        })
    return stores + _runs(path)


def read_store(path: PathLike, store: Optional[str] = None) -> DataSource:
    """Read one stored table of a project as a data source.

    Parameters
    ----------
    path : str or pathlib.Path
        A ``.cs.pto`` file.
    store : str, optional
        The store's name (:func:`list_stores`): a chain entry, or ``<container>/<run>`` for a
        burst run of an embedded analysis container; may be left out when the project holds
        exactly one.

    Returns
    -------
    DataSource
        A chain: one row per draw, with ``chain`` and ``draw`` columns. A burst run: one row per
        burst with its companions, as :func:`ndxplorer.io.pto_reader.read_container` reads it.

    Raises
    ------
    ValueError
        When the project holds no store, *store* is not one of them, or *store*
        is left out and there are several (the message lists them).
    """
    entries = _entries(path)
    runs = {run["name"]: run for run in _runs(path)}
    names = sorted(entries) + list(runs)
    if not names:
        raise ValueError(tr("{name} holds no stored sampling chain").format(
            name=pathlib.Path(path).name))
    if store is None:
        if len(names) > 1:
            raise ValueError(tr("Several stored tables; choose one of: {names}").format(
                names=", ".join(names)))
        store = names[0]
    if store in runs:
        from ndxplorer.io.pto_reader import read_container

        run = runs[store]
        with _container_file(path, run["container"]) as container:
            return read_container(container, table=run["table"])
    if store not in entries:
        raise ValueError(tr("No stored table {name}; the project holds: {names}").format(
            name=repr(store), names=", ".join(names)))
    return DataSource(_store(entries[store]))
