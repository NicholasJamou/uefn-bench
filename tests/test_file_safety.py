"""Creator changes to files touched by a previous batch must survive cleanup."""
import pytest

from test_bench import END
from test_branches import GitRig


@pytest.fixture
def project(tmp_path):
    rig = GitRig(tmp_path)
    rig.bench.cfg["linger_seconds"] = 45
    try:
        yield rig
    finally:
        rig.fake.round += 1
        rig.fake.http.shutdown()
        rig.fake.http.server_close()


def test_deleted_test_file_stays_deleted_across_batches(project):
    r = project
    first = r.submit({"pick": 1}, END)
    r.bench.tick()
    assert r.bench.result(first)["state"] == "passed"
    path = r.content / "island" / "a.verse"
    path.unlink()

    r.submit({"pick": 1}, END)
    r.bench.tick()
    r.bench.set_hold(True)
    r.bench.tick()
    assert not path.exists()


def test_plain_batch_cannot_discard_edits_to_branch_file(project):
    r = project
    r.branch("ui", {"verse/ui.verse": "NEW_UI\n"})
    first = r.ask("ui", {"expect": "live: NEW_UI"})
    r.bench.tick()
    assert r.bench.result(first)["state"] == "passed"
    path = r.content / "island" / "ui.verse"
    edited = path.read_bytes() + b"# creator change\r\n"
    path.write_bytes(edited)

    r.submit({"pick": 1}, END)
    r.bench.tick()
    r.bench.set_hold(True)
    r.bench.tick()
    assert path.read_bytes() == edited


def test_cleanup_preserves_creator_reverting_to_an_earlier_batch(project):
    r = project
    r.branch("first", {"verse/ui.verse": "NEW_UI\n"})
    r.branch("second", {"verse/ui.verse": "NEW_SIM\n"})
    path = r.content / "island" / "ui.verse"
    first = r.ask("first", {"expect": "live: NEW_UI"})
    r.bench.tick()
    assert r.bench.result(first)["state"] == "passed"
    previous = path.read_bytes()
    second = r.ask("second", {"expect": "live: NEW_SIM"})
    r.bench.tick()
    assert r.bench.result(second)["state"] == "passed"
    assert path.read_bytes() != previous

    path.write_bytes(previous)
    r.bench.set_hold(True)
    r.bench.tick()
    assert path.read_bytes() == previous
