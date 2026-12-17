"""Recovery, upload and isolation regressions found in v0.1.0."""
import threading

import pytest

from test_bench import END, Rig
from uefn_bench.uefn import UefnError


@pytest.fixture
def island(tmp_path):
    rig = Rig(tmp_path)
    try:
        yield rig
    finally:
        rig.fake.round += 1
        rig.fake.http.shutdown()
        rig.fake.http.server_close()


def test_interrupted_placement_preserves_existing_device(island, monkeypatch):
    r = island
    r.fake.level["test_a"] = "original actor"
    original = r.bench.uefn.python

    def disconnect_before_placement(code):
        if "AddToSceneFromAsset" in code:
            raise UefnError("connection interrupted before placement")
        return original(code)

    monkeypatch.setattr(r.bench.uefn, "python", disconnect_before_placement)
    job = r.submit({"pick": 1}, END)
    r.bench.tick()
    assert r.bench.result(job)["state"] == "error"
    r.new()  # restart and let the bench recover from its on-disk state
    r.drain()
    assert r.fake.level.get("test_a") == "original actor"


def test_upload_hold_during_initial_build_prevents_later_writes(island, monkeypatch):
    r = island
    original = r.bench.uefn.build
    status_at_hold = []

    def hold_during_build():
        if not status_at_hold:
            r.bench.set_hold(True, "creator", "uploading")
            status_at_hold.append(r.bench.status()["test_parts_in_project"])
        return original()

    monkeypatch.setattr(r.bench.uefn, "build", hold_during_build)
    r.submit({"pick": 1}, END)
    r.bench.tick()
    assert not r.pushes(), "bench pushed after hold"
    assert r.bench.result(next(iter(r.bench.jobs)))["state"] == "queued"
    r.bench.tick()
    assert r.files() == r.before
    assert not r.bench.status()["test_parts_in_project"]
    r.bench.set_hold(False)
    r.bench.tick()
    assert r.pushes() == [False]


def test_second_batch_preserves_edits_made_during_linger(island):
    r = island
    r.bench.cfg["linger_seconds"] = 45
    r.submit({"pick": 1}, END)
    r.bench.tick()
    file = r.content / "island" / "a.verse"
    edit = b"# recent creator edit"
    file.write_bytes(file.read_bytes() + edit)
    second = r.submit({"pick": 1}, END)
    r.bench.tick()
    assert r.bench.result(second)["state"] == "error"
    r.bench.set_hold(True)
    r.bench.tick()
    assert edit in file.read_bytes(), r.bench.status()["last_clean"]


def test_retry_after_dropped_jump_starts_with_clean_save(island, monkeypatch):
    r = island
    original_answer = r.fake.answer
    original_test = r.fake.test
    wrong_done = threading.Event()
    presses = 0
    observed = []

    def drop_one_jump(name, args):
        nonlocal presses
        if name == "ApplyInput":
            presses += 1
            if presses == 3:  # reset, then two of test 2's three jumps arrive
                r.fake.lose = 1
        if name == "StopGame" and presses == 4:
            wrong_done.wait(1)
        return original_answer(name, args)

    def observe_save(number, current_round):
        if number == 2:
            observed.append(r.fake.save)
        original_test(number, current_round)
        if number == 1:
            wrong_done.set()

    monkeypatch.setattr(r.fake, "answer", drop_one_jump)
    monkeypatch.setattr(r.fake, "test", observe_save)
    job = r.submit({"pick": 2}, {"pictures_until": "TEST end", "timeout": 10})
    r.bench.tick()
    result = r.bench.result(job)
    assert result["state"] == "passed", result["why"]
    assert observed == ["fresh"], "test 2 passed with a save left by test 1"


def test_recovery_after_lost_placement_reply(island, monkeypatch):
    r = island
    execute = r.bench.uefn.python

    def lose_reply(code):
        result = execute(code)
        if "AddToSceneFromAsset" in code:
            raise UefnError("lost reply after placement")
        return result

    monkeypatch.setattr(r.bench.uefn, "python", lose_reply)
    r.submit({"pick": 1}, END)
    r.bench.tick()
    assert "test_a" in r.fake.level
    r.new()
    r.drain()
    assert list(r.fake.level) == ["bay0_controller"]
    assert r.files() == r.before


def test_replacement_with_same_label_survives_cleanup(island):
    r = island
    r.bench.project.install(r.bench.uefn)
    r.fake.level["test_a"] = "unrelated replacement"
    r.bench.set_hold(True)
    r.bench.tick()
    assert r.fake.level.get("test_a") == "unrelated replacement"


def test_hold_after_devices_placed_blocks_push(island, monkeypatch):
    r = island
    execute = r.bench.uefn.python

    def hold_after_placement(code):
        result = execute(code)
        if "AddToSceneFromAsset" in code:
            assert r.bench.set_hold(True)["test_parts_in_project"]
        return result

    monkeypatch.setattr(r.bench.uefn, "python", hold_after_placement)
    job = r.submit({"pick": 1}, END)
    r.bench.tick()
    r.bench.tick()
    assert r.bench.result(job)["state"] == "queued"
    assert r.pushes() == []
    assert r.files() == r.before
