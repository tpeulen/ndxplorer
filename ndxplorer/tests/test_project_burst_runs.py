"""A ChiSurf project embeds each photon dataset's analysis container (``project.cs.pto/<name>.pto``);
its burst runs are stores of the project, read by the burst-analysis reader."""
import numpy as np
import pytest
import tttrlib

from ndxplorer.io import project_reader
from ndxplorer.io.pto_reader import read_run


def _table(**columns):
    store = tttrlib.DataStore()
    for name, values in columns.items():
        store.add(name, np.asarray(values, dtype=float))
    return store


def _add(handle, name, store, *, operation, parents=(), settings=None):
    uid = tttrlib.pto_add_store(handle, "burst_table", name, store)
    tttrlib.pto_describe(handle, uid, data_format="dstore", row_grain="burst",
                         operation_type=operation, parameters=settings,
                         run=tttrlib.pto_settings_hash(settings), derived_from=parents,
                         software="test 1")
    return uid


def _analysis_container(path):
    """Two runs of one measurement with the same number of bursts, a 2CDE of the first only."""
    handle = tttrlib.PtoFile()
    assert handle.create(str(path), "test")
    photons = handle.add("tttr_photon_stream", "spc", "m000.spc", b"raw")
    first = _add(handle, "runA#1/bi4_bur/m000.bur",
                 _table(**{"Number of Photons": [50, 70]}),
                 operation="burst_selection", parents=[photons], settings={"L": 60})
    _add(handle, "runA#1/2cde fret", _table(**{"FRET-2CDE": [9.0, 31.0]}),
         operation="burst_2cde", parents=[first],
         settings={"stream_algorithm_version": 2})  # as the 2CDE tool records it
    _add(handle, "runB#2/bi4_bur/m000.bur", _table(**{"Number of Photons": [40, 80]}),
         operation="burst_selection", parents=[photons], settings={"L": 30})
    assert handle.commit()
    handle.close()
    return path


@pytest.fixture()
def project(tmp_path):
    """A ``.cs.pto`` laid out as ChiSurf's project writer lays it out, with the container embedded."""
    inner = _analysis_container(tmp_path / "m000.pto")
    path = tmp_path / "p.cs.pto"
    handle = tttrlib.PtoFile()
    assert handle.create(str(path), "project")
    assert handle.add("chisurf.project", "json", "project", b"{}")
    assert handle.add_file("measurement", "pto", "m000.pto", str(inner))
    assert handle.commit()
    handle.close()
    inner.unlink()  # only the embedded copy is left
    return path


def test_a_companion_with_a_parent_joins_only_its_run(tmp_path):
    inner = _analysis_container(tmp_path / "m000.pto")
    store, _ = read_run(inner, table="runA#1/bi4_bur/m000.bur")
    assert "FRET-2CDE" in [str(n) for n in store.column_names()]
    store, _ = read_run(inner, table="runB#2/bi4_bur/m000.bur")
    assert "FRET-2CDE" not in [str(n) for n in store.column_names()]  # same rows, other run


def test_the_runs_of_an_embedded_container_are_stores_of_the_project(project):
    runs = [s for s in project_reader.list_stores(project) if s["kind"] == "bursts"]
    assert [(s["name"], s["rows"]) for s in runs] == [("m000.pto/runA#1", 2), ("m000.pto/runB#2", 2)]
    source = project_reader.read_store(project, "m000.pto/runA#1")
    assert source.size == 2 and source.has_column("FRET-2CDE")
    assert not project_reader.read_store(project, "m000.pto/runB#2").has_column("FRET-2CDE")


def test_a_run_address_names_its_container_and_member(tmp_path, project):
    """What ChiSurf hands ndX for a burst run: the container, and the run inside it."""
    from ndxplorer.io.loading import reader_for, split_member_address

    (tmp_path / "solo").mkdir()
    inner = _analysis_container(tmp_path / "solo" / "m000.pto")
    assert split_member_address(f"{inner}/runA#1") == (inner, "runA#1")
    assert split_member_address(f"{project}/m000.pto/runB#2") == (project, "m000.pto/runB#2")
    assert split_member_address(tmp_path / "plain.csv") == (None, "")
    read, path = reader_for("pto", [str(inner)], store="runA#1/bi4_bur/m000.bur")
    assert read(path).has_column("FRET-2CDE")
