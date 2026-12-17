"""A second process must not race the worker, even on a different port."""
import json
import os
from pathlib import Path

import pytest

from test_bench import Rig
from uefn_bench import server


def test_project_lock_rejects_aliases_and_releases_after_failure(tmp_path):
    with pytest.raises(RuntimeError):
        with server.project_lock(tmp_path):
            with pytest.raises(SystemExit, match='already'):
                with server.project_lock(tmp_path / '..' / tmp_path.name):
                    pytest.fail('concurrent access')
            raise RuntimeError('stopped')
    with server.project_lock(tmp_path):
        pass


def test_recover_restores_interrupted_write_without_running_jobs(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    cfg = dict(r.cfg, name='recovery', state_dir=str(tmp_path / 'state'), uefn_mcp=r.fake.url)
    path = tmp_path / 'bench.json'
    path.write_text(json.dumps(cfg))
    try:
        replace = os.replace
        def interrupt(src, dst):
            replace(src, dst)
            if str(dst).endswith('.verse') and r.content in Path(dst).parents:
                raise OSError('lost power')
        with monkeypatch.context() as m:
            m.setattr(os, 'replace', interrupt)
            with pytest.raises(OSError, match='lost power'):
                r.bench.project.install(r.bench.uefn)
        assert r.files() != r.before
        server.recover(str(path))
        server.recover(str(path))
        assert r.files() == r.before and not r.bench.project.installed
        assert not r.pushes()
    finally:
        r.fake.http.shutdown()
        r.fake.http.server_close()


def test_hold_survives_server_restart(tmp_path):
    r = Rig(tmp_path)
    try:
        r.bench.set_hold(True, 'creator', 'upload')
        r.new()
        r.submit({'pick': 1})
        r.bench.tick()
        assert r.bench.status()['hold']['why'] == 'upload'
        assert r.fake.calls == []
        r.bench.set_hold(False)
        r.new()
        assert r.bench.status()['hold'] is None
    finally:
        r.fake.http.shutdown()
        r.fake.http.server_close()
