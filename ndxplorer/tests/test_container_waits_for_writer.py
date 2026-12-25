"""A container read while another program writes into it.

Burst Analysis saving into the measurement ndX has open: for the time of the
commit the file reads as damaged. A read waits for the writer and opens again.
"""
from __future__ import annotations

import threading
import time

import pytest

tttrlib = pytest.importorskip("tttrlib")

from ndxplorer.io import container as c  # noqa: E402


@pytest.fixture
def measurement(tmp_path):
    """A container with one JSON object, and its bytes."""
    path = tmp_path / "m.pto"
    handle = tttrlib.PtoFile()
    assert handle.create(str(path)), handle.error()
    tttrlib.pto_add_blob(handle, "calibration_data", "json", "kept", b'{"a": 1}' * 500,
                         operation_type="calibration", mime_type="application/json")
    assert handle.commit(), handle.error()
    handle.close()
    return path, path.read_bytes()


def _names(path):
    with c.open_container(path) as handle:
        return [obj.name for obj in handle.objects()]


def test_a_read_waits_for_the_writer(measurement):
    path, whole = measurement
    assert "kept" in _names(path)
    lock = tttrlib.PtoWriteLock(str(path)).acquire()
    path.write_bytes(whole[: len(whole) // 2])  # half way through the write

    def finish():
        time.sleep(0.4)
        path.write_bytes(whole)
        lock.release()

    writer = threading.Thread(target=finish)
    started = time.monotonic()
    writer.start()
    try:
        assert "kept" in _names(path)
        assert time.monotonic() - started >= 0.35
    finally:
        writer.join()


def test_a_writer_that_does_not_finish_is_named(measurement, monkeypatch):
    path, whole = measurement
    monkeypatch.setattr(c, "WRITER_TIMEOUT", 0.2)
    lock = tttrlib.PtoWriteLock(str(path)).acquire()
    try:
        path.write_bytes(whole[: len(whole) // 2])
        with pytest.raises(OSError, match="open for writing by"):
            _names(path)
    finally:
        lock.release()


def test_a_damaged_file_is_refused_at_once(measurement):
    path, whole = measurement
    path.write_bytes(whole[: len(whole) // 2])
    started = time.monotonic()
    with pytest.raises(OSError, match="could not open"):
        _names(path)
    assert time.monotonic() - started < 5.0


def test_a_read_of_a_whole_file_does_not_wait(measurement):
    """A writer that has not started its commit is no reason to wait."""
    path, _ = measurement
    lock = tttrlib.PtoWriteLock(str(path)).acquire()
    try:
        started = time.monotonic()
        assert "kept" in _names(path)
        assert time.monotonic() - started < 5.0
    finally:
        lock.release()
