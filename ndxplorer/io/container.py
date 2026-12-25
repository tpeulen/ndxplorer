"""A `.pto` measurement container, opened with tttrlib alone.

The container is tttrlib's (`tttrlib.PtoFile`) and so is its PTO.MFDB reading:
typed mmCIF tags (`tttrlib.pto_tag`), lineage (`pto_parents`), verified
payloads (`pto_read_blob`), described writes (`pto_add_blob`), the one-writer
lock (`PtoWriteLock`) and the legacy `.bur` interleave
(`deinterleave_burst_rows`). ChiSurf's `Measurement` uses the same functions,
so ndX reading a container and ChiSurf reading it agree, and ndX needs neither
ChiSurf nor IMP to open one -- in the desktop app or in the browser.

This module only adds the open/commit/close/lock bracket and the few lookups
every ndX reader of a container repeats.
"""

from __future__ import annotations

import contextlib
import time
from typing import Iterator, List, Optional

import tttrlib

from ..i18n import tr

__all__ = ["open_container", "objects_named", "read_store", "software"]


#: How long (s) a read waits for whoever is writing the container.
WRITER_TIMEOUT = 30.0


def _open_after_writer(path, timeout: float) -> "tttrlib.PtoFile":
    """*path* opened for reading once nobody holds its writer lock.

    Opened under the lock, so that no writer can start a commit half way
    through the open.
    """
    deadline = time.monotonic() + timeout
    while True:
        lock = tttrlib.PtoWriteLock(str(path))
        try:
            lock.acquire()
        except tttrlib.PtoLockedError as exc:
            if time.monotonic() > deadline:
                raise OSError(tr("could not open {path}: {error}").format(
                    path=path, error=exc)) from None
            time.sleep(0.05)
            continue
        try:
            handle = tttrlib.PtoFile()
            if handle.open(str(path), False):
                return handle
            error = handle.error()
        finally:
            lock.release()
        raise OSError(tr("could not open {path}: {error}").format(path=path, error=error))


@contextlib.contextmanager
def open_container(path, writable: bool = False) -> Iterator["tttrlib.PtoFile"]:
    """Open *path*; commit on a clean exit when *writable*; always close.

    A writable open takes the container's writer lock first, so ndX saving a
    calibration and ChiSurf writing an analysis cannot overwrite each other. A
    read takes no lock, so it can meet a writer half way through a commit and
    find the file damaged: it then waits for that writer
    (:data:`WRITER_TIMEOUT`) and reads again. A file that still cannot be opened
    is what the error says it is.

    Raises
    ------
    OSError
        When the file is not a container or cannot be opened.
    tttrlib.PtoLockedError
        When another process is writing it (a writable open).
    """
    lock = tttrlib.PtoWriteLock(str(path)).acquire() if writable else None
    handle = tttrlib.PtoFile()
    try:
        if not handle.open(str(path), bool(writable)):
            if writable:
                raise OSError(tr("could not open {path}: {error}").format(path=path,
                                                                      error=handle.error()))
            handle = _open_after_writer(path, WRITER_TIMEOUT)
        yield handle
        if writable and not handle.commit():
            raise OSError(tr("could not commit {path}: {error}").format(path=path,
                                                                    error=handle.error()))
    finally:
        if handle.is_open():
            handle.close()
        if lock is not None:
            lock.release()


def objects_named(handle, name: str, kind: str = "") -> List:
    """The objects called *name* (of *kind*, when given), in container order."""
    return [obj for obj in handle.objects()
            if obj.name == name and (not kind or obj.kind == kind)]


def read_store(handle, uid: int) -> Optional["tttrlib.DataStore"]:
    """Object *uid* as a table, or ``None`` when it is not a readable store."""
    try:
        return tttrlib.pto_store(handle, int(uid))
    except Exception:  # noqa: BLE001 - a JSON blob, a photon stream, ...
        return None


def software() -> str:
    """``"ndxplorer <version>"``: what a write records as its software."""
    try:
        from importlib.metadata import version

        return f"ndxplorer {version('ndxplorer')}"
    except Exception:  # noqa: BLE001 - not installed as a distribution
        return "ndxplorer"

