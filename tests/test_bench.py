import json, os, sys, threading, time, urllib.error, urllib.request
import pytest
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [os.path.dirname(HERE), HERE]
from fake_uefn import FakeUefn
from uefn_bench import server
from uefn_bench.bench import Bench, validate
from uefn_bench.uefn import Uefn

GUARDED = 'x := class(creative_device):\r\n    OnBegin<override>()<suspends>:void =\r\n        if (not Enabled?):\r\n            return\r\n        Go()\r\n'
END = {'wait': 'TEST end', 'timeout': 5}


class Rig:
    def __init__(self, tmp):
        self.content = tmp / 'Content'; (self.content / 'island').mkdir(parents=True)
        for f in ('a.verse', 'b.verse'): (self.content / 'island' / f).write_bytes(GUARDED.encode())
        (self.content / 'level.umap').write_bytes(b'level'); (tmp / 'own.verse').write_text('# reset'); (tmp / 'abc-123.uplugin').write_text('{}')
        self.fake, self.using, self.tmp = FakeUefn(str(self.content)), False, tmp
        self.cfg = {'content_dir': str(self.content), 'verse_dir': 'island', 'ready': 'bays wired', 'jump_gap': 0.02, 'settle_seconds': 0.1, 'round_timeout': 3,
                    'linger_seconds': 0, 'verse_files': [str(tmp / 'own.verse')],
                    'tests': [{'pick': 1, 'file': 'a.verse', 'device': 'test_a', 'class': 'a_device', 'set': {'Bay': {'actor': 'bay0_controller'}, 'Enabled': True}},
                              {'pick': 2, 'file': 'b.verse', 'device': 'test_b', 'class': 'b_device'}]}
        self.before = self.files(); self.new()
    def new(self): self.bench = Bench(self.cfg, str(self.tmp / 'state'), Uefn(self.fake.url), lambda q: self.using)
    def files(self): return {str(p.relative_to(self.content)): p.read_bytes() for p in self.content.rglob('*') if p.is_file()}
    def submit(self, *steps, name='t'): return self.bench.submit({'name': name, 'agent': 'x', 'steps': list(steps)})['id']
    def drain(self, n=20):
        for _ in range(n):
            if self.bench.tick() and not self.bench._queued() and not self.bench.project.installed and not self.bench.session_dirty: return
    def pushes(self): return [a.get('bVerseOnly') for n, a in self.fake.calls if n == 'PushChanges']


@pytest.fixture
def rig(tmp_path): return Rig(tmp_path)


def test_checks_share_one_push_each_on_a_fresh_save_and_the_project_comes_back(rig):
    ids = [rig.submit({'pick': 1}, END, {'expect': 'save was fresh'}, {'never': 'dirty'}, {'number': r'hp ([\d.]+)', 'want': 103, 'within': .01}) for _ in range(3)]
    rig.bench.tick()
    assert [rig.bench.result(i)['state'] for i in ids] == ['passed'] * 3
    assert rig.pushes() == [False] and rig.fake.level['test_a']['values']['Enabled'] is False
    assert b'BenchPicked(GetPlayspace(), 1)\r\n' in rig.files()[os.path.join('island', 'a.verse')]
    rig.drain()
    assert rig.files() == rig.before and list(rig.fake.level) == ['bay0_controller'] and rig.fake.pushed == ['bay0_controller']
    assert 'as it was' in rig.bench.status()['last_clean']


def test_failures_say_which_step_and_errors_are_not_failures(rig):
    a = rig.submit({'pick': 1}, END, {'number': r'hp ([\d.]+)', 'want': 200, 'within': .01}); b = rig.submit({'wait': 'never comes', 'timeout': 0})
    c = rig.submit({'pick': 1}, END, {'never': 'hp'}); rig.bench.tick()
    r = rig.bench.result(a); assert r['state'] == 'failed' and 'step 3: got 103.5, want 200' in r['why'] and any('TEST hp' in l for l in r['log'])
    assert 'step 1' in rig.bench.result(b)['why'] and rig.bench.result(c)['state'] == 'failed'


def test_the_game_waits_for_slow_pictures_and_late_ones_fail(rig):
    rig.fake.picture_delay = 0.3
    ok = rig.submit({'pick': 2}, {'pictures_until': 'TEST end', 'timeout': 10}); rig.bench.tick()
    r = rig.bench.result(ok); assert r['state'] == 'passed', r['why']
    assert [os.path.basename(p) for p in r['pictures']] == ['hud.png', 'menu_tab.png'] and all(os.path.exists(p) for p in r['pictures'])
    rig.fake.picture_delay = 2
    late = rig.submit({'pick': 2}, {'pictures_until': 'TEST end', 'timeout': 10}); rig.bench.tick()
    r = rig.bench.result(late); assert r['state'] == 'failed' and 'moved on before picture "hud"' in r['why']


def test_waits_while_someone_plays_and_stops_between_checks(rig):
    rig.using = True; a = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert rig.bench.result(a)['waiting'] == 'someone is using Fortnite' and rig.fake.calls == []
    rig.using = False; b = rig.submit({'pick': 1}, END)
    rig.fake.on_press = lambda k: setattr(rig, 'using', len([1 for n, _ in rig.fake.calls if n == 'ApplyInput']) > 2)
    rig.bench.tick(); assert [rig.bench.result(i)['state'] for i in (a, b)] == ['passed', 'queued']


def test_hold_takes_test_code_out_so_an_upload_is_safe(rig):
    rig.submit({'pick': 1}, END); rig.cfg['linger_seconds'] = rig.bench.cfg['linger_seconds'] = 999
    rig.bench.tick(); assert rig.bench.status()['test_parts_in_project']
    rig.bench.set_hold(True, 'sam', 'uploading'); n = len(rig.pushes()); later = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert rig.files() == rig.before and not rig.bench.status()['test_parts_in_project'] and len(rig.pushes()) == n
    assert 'sam: uploading' in rig.bench.result(later)['waiting']
    rig.bench.set_hold(False); rig.bench.tick(); assert rig.bench.result(later)['state'] == 'passed'


def test_build_errors_go_back_and_nothing_is_pushed(rig):
    p = rig.content / 'island' / 'c.verse'; p.write_text('BROKEN'); a = rig.submit({'pick': 1}, END); rig.bench.tick()
    r = rig.bench.result(a); assert r['state'] == 'error' and 'c.verse:5 [3506]' in r['why'] and rig.pushes() == [] and not rig.bench.project.installed
    p.unlink(); (rig.tmp / 'own.verse').write_text('BROKEN'); b = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert 'with the bench installed' in rig.bench.result(b)['why'] and rig.files() == rig.before


def test_verse_only_push_when_only_verse_changed(rig):
    rig.bench.cfg['linger_seconds'] = 999
    rig.submit({'pick': 1}, END); rig.bench.tick(); (rig.content / 'island' / 'z.verse').write_text('# new')
    rig.submit({'pick': 1}, END); rig.bench.tick(); rig.submit({'pick': 1}, END); rig.bench.tick()
    assert rig.pushes() == [False, True]


def test_old_session_is_replaced_and_a_missing_one_is_not_started(rig):
    log = rig.tmp / 'ed.log'; log.write_text('[2020.01.01-00.00.00:000][  1]LogValkyrieActivityTracker: Session -> Start Activity: Matchmaking - x\n')
    rig.bench.cfg['editor_log'] = str(log); a = rig.submit({'pick': 1}, END); rig.bench.tick()
    names = [n for n, _ in rig.fake.calls]; assert names.index('StopSession') < names.index('StartSession') and 'PushChanges' not in names
    assert rig.bench.result(a)['state'] == 'passed'
    rig.fake.status = 'UpdatingContent'; b = rig.submit({'pick': 1}, END); rig.bench.tick(); assert 'busy' in rig.bench.result(b)['waiting']; rig.fake.status = ''; rig.bench.tick()
    rig.fake.connected = False; b = rig.submit({'pick': 1}, END); rig.bench.tick(); assert 'press Launch Session' in rig.bench.result(b)['waiting']
    rig.fake.connected, rig.fake.client = True, False; rig.bench.tick(); assert "isn't in the edit session" in rig.bench.result(b)['waiting']


def test_restart_after_a_crash_reruns_the_check_and_cleans_up(rig):
    a = rig.submit({'pick': 1}, END); rig.bench.project.install(rig.bench.uefn); rig.bench.jobs[a]['state'] = 'running'; rig.bench._save(rig.bench.jobs[a])
    rig.new(); assert rig.bench.status()['test_parts_in_project']; rig.drain()
    assert rig.bench.result(a)['state'] == 'passed' and rig.files() == rig.before


def test_never_deletes_the_projects_own_things(rig):
    rig.fake.level['test_a'] = 'mine'; a = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert 'already in the level: test_a' in rig.bench.result(a)['why'] and rig.fake.level['test_a'] == 'mine' and rig.files() == rig.before
    del rig.fake.level['test_a']; rig.bench.cfg['linger_seconds'] = 999; rig.submit({'pick': 1}, END); rig.bench.tick()
    (rig.content / 'island' / 'a.verse').write_text('edited meanwhile'); rig.bench.set_hold(True); rig.bench.tick()
    assert (rig.content / 'island' / 'a.verse').read_text() == 'edited meanwhile' and 'island/a.verse' in rig.bench.status()['last_clean']


def test_failed_push_is_an_error_and_slow_editor_is_retried(rig):
    rig.fake.slow = 1; rig.fake.fail = {'PushChanges': 1}
    a = rig.submit({'pick': 1}, END); rig.bench.tick(); assert 'PushChanges failed' in rig.bench.result(a)['why']
    b = rig.submit({'pick': 1}, END); rig.bench.tick(); assert rig.bench.result(b)['state'] == 'passed', rig.bench.result(b)['why']


def test_dropped_key_presses_never_run_the_wrong_test(rig):
    real, n = rig.fake.answer, [0]
    def drop(name, a):                                              # the reset's first jump, then one of the three that pick test 2
        if name == 'ApplyInput': n[0] += 1; rig.fake.lose = 1 if n[0] in (1, 3) else 0
        return real(name, a)
    rig.fake.answer = drop; a = rig.submit({'pick': 2}, {'pictures_until': 'TEST end', 'timeout': 10}); rig.bench.tick()
    r = rig.bench.result(a); assert r['state'] == 'passed' and len(r['pictures']) == 2, r['why']
    assert [e['message'] for e in rig.fake.entries if 'heard' in e['message']][:4] == ['BENCH heard 1', 'BENCH heard 2', 'BENCH heard 1', 'BENCH heard 3']


def test_bad_checks_are_refused_with_reasons():
    bad = validate({'name': '', 'steps': [{'pick': 9}, {'press': 'SpaceBar'}, {'wait': '('}, {'number': 'x', 'want': 1}, {}, {'sleep': 5000}]}, [1])
    assert len(bad) == 7 and 'no test 9' in bad[1]


def test_mcp_server(rig):
    http = server.Server(('127.0.0.1', 0), server.handler(rig.bench)); stop = threading.Event()
    for t in (http.serve_forever, lambda: rig.bench.run_forever(stop)): threading.Thread(target=t, daemon=True).start()
    def post(m, p=None, **h):
        r = urllib.request.Request(f'http://127.0.0.1:{http.server_port}/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': m, 'params': p or {}}).encode(), h)
        return json.loads(urllib.request.urlopen(r).read())['result']
    use = lambda n, **a: json.loads(post('tools/call', {'name': n, 'arguments': a})['content'][0]['text'])
    assert post('initialize')['serverInfo']['name'] == 'uefn-bench' and len(post('tools/list')['tools']) == 4
    id = use('submit_check', name='n', steps=[{'pick': 1}, END])['id']; assert use('get_result', id=id, wait_seconds=20)['state'] == 'passed'
    with pytest.raises(urllib.error.HTTPError) as e: post('ping', Origin='https://evil.example')
    assert e.value.code == 403; stop.set()
