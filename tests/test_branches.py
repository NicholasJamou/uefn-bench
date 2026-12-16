import os, subprocess
import pytest
from test_bench import END, GUARDED, Rig

HP = lambda want: {'number': r'hp ([\d.]+)', 'want': want}


class GitRig(Rig):
    """The same rig, with a real git repo whose main matches the project (CRLF in the project, LF in git)."""
    def __init__(self, tmp):
        self.repo = tmp / 'repo'; (self.repo / 'verse' / 'contracts').mkdir(parents=True); self.git('init', '-q', '-b', 'main')
        self.write({'verse/a.verse': GUARDED.replace('\r', ''), 'verse/b.verse': GUARDED.replace('\r', ''), 'verse/ui.verse': 'one\ntwo\nthree\nfour\nfive\n',
                    'verse/contracts/types.verse': 'types\n', 'docs.md': 'notes\n'}); self.commit('base')
        super().__init__(tmp)
        self.cfg.update(repo=str(self.repo), sync=[{'from': 'verse', 'to': 'island'}, {'from': 'verse/contracts', 'to': 'contracts'}])
        (self.content / 'contracts').mkdir(); (self.content / 'contracts' / 'types.verse').write_bytes(b'types\r\n')
        (self.content / 'island' / 'ui.verse').write_bytes(b'one\r\ntwo\r\nthree\r\nfour\r\nfive\r\n')
        self.before = self.files(); self.new()
    def git(self, *a): return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'core.autocrlf=false', *a], cwd=self.repo, check=True, capture_output=True, text=True).stdout
    def write(self, files):
        for p, text in files.items():
            if text is None: (self.repo / p).unlink()
            else: (self.repo / p).write_bytes(text.encode())
    def commit(self, m): self.git('add', '-A'); self.git('commit', '-qm', m)
    def branch(self, name, files): self.git('checkout', '-q', '-b', name, 'main'); self.write(files); self.commit(name); self.git('checkout', '-q', 'main')
    def ask(self, branch, *steps): return self.bench.submit({'name': f'check {branch}', 'branch': branch, 'steps': [{'pick': 1}, END, *steps]})['id']
    def finish(self, *ids):
        for _ in range(12):
            if not self.bench._queued(): break
            self.bench.tick()
        return [self.bench.result(i) for i in ids]


@pytest.fixture
def rig(tmp_path): return GitRig(tmp_path)


def test_two_agents_share_a_push_and_nothing_of_theirs_is_touched(rig):
    rig.branch('ui', {'verse/ui.verse': 'ONE NEW_UI\ntwo\nthree\nfour\nfive\n', 'art.txt': 'x', 'docs.md': 'ui notes\n'})
    rig.branch('sim', {'verse/ui.verse': 'one\ntwo\nthree\nfour\nFIVE NEW_SIM\n', 'verse/new.verse': 'new\n', 'docs.md': 'sim notes\n'})
    refs, tree = rig.git('for-each-ref'), rig.git('status', '--porcelain')
    a, b = rig.finish(rig.ask('ui', {'expect': 'live: NEW_UI NEW_SIM'}), rig.ask('sim', {'expect': 'live: NEW_UI NEW_SIM'}))
    assert (a['state'], b['state']) == ('passed', 'passed'), (a['why'], b['why'])
    assert len(rig.pushes()) == 1 and a['ran_with'] == ['sim', 'ui'] and '2 files outside' in a['left_out'] and 'art.txt' in a['left_out']
    assert rig.files()[os.path.join('island', 'ui.verse')] == b'ONE NEW_UI\r\ntwo\r\nthree\r\nfour\r\nFIVE NEW_SIM\r\n'
    rig.drain(); assert rig.files() == rig.before and (rig.git('for-each-ref'), rig.git('status', '--porcelain')) == (refs, tree)


def test_a_broken_branch_only_stops_its_owner(rig):
    rig.branch('bad', {'verse/ui.verse': 'BROKEN\n'}); rig.branch('noguard', {'verse/b.verse': 'no guard\n'}); rig.branch('good', {'verse/new.verse': 'NEW_SIM\n'})
    bad, odd, good = rig.finish(rig.ask('bad'), rig.ask('noguard'), rig.ask('good'))
    assert bad['state'] == 'error' and 'ui.verse:5 [3506]' in bad['why'] and odd['state'] == 'error' and 'guard' in odd['why']
    assert good['state'] == 'passed' and good['ran_with'] == ['good'] and len(rig.pushes()) == 1


def test_branches_that_cannot_mix_get_a_push_each(rig):
    rig.branch('x', {'verse/ui.verse': 'x\n'}); rig.branch('y', {'verse/ui.verse': 'y\n'})                       # git conflict
    rig.branch('calls', {'verse/c.verse': 'CALLS_OLD\n'}); rig.branch('renames', {'verse/r.verse': 'RENAMED_OLD\n'})  # merges, doesn't build
    r = rig.finish(*[rig.ask(b) for b in ('x', 'y', 'calls', 'renames')])
    assert [x['state'] for x in r] == ['passed'] * 4, [x['why'] for x in r]
    assert 'merge conflict in verse/ui.verse' in r[1]['apart'] and 'does not build together' in r[3]['apart'] and len(rig.pushes()) == 2
    assert r[0]['ran_with'] == ['calls', 'x'] and r[1]['ran_with'] == ['renames', 'y']


def test_a_failure_says_whether_it_is_yours_or_a_clash(rig):
    rig.branch('a', {'verse/x1.verse': 'BOOST_A\n'}); rig.branch('b', {'verse/x2.verse': 'BOOST_B\n'}); rig.branch('c', {'verse/x3.verse': '#\n'})
    a, b, c = rig.finish(rig.ask('a', HP(207)), rig.ask('b', HP(207)), rig.ask('c', HP(999)))
    for r, other in ((a, 'b'), (b, 'a')): assert r['state'] == 'failed' and f'passes by itself, but fails together with {other}, c' in r['why'] and 'got 414.0' in r['why']
    assert c['state'] == 'failed' and 'got 103.5' in c['why'] and 'by itself too' in c['why']


def test_a_list_is_tested_together_and_plain_checks_see_the_project(rig):
    rig.branch('a', {'verse/x1.verse': 'BOOST_A\n'}); rig.branch('b', {'verse/x2.verse': 'BOOST_B\n', 'verse/ui.verse': None})
    both, plain = rig.ask(['a', 'b'], HP(414)), rig.submit({'pick': 1}, END, HP(103.5))
    both, plain = rig.finish(both, plain); assert both['state'] == plain['state'] == 'passed' and plain['ran_with'] == [], (both['why'], plain['why'])
    rig.drain(); assert rig.files() == rig.before


def test_tests_the_commit_that_was_submitted(rig):
    rig.branch('a', {'verse/x1.verse': '#\n'}); first = rig.ask('a', HP(103.5))
    rig.git('checkout', '-q', 'a'); rig.write({'verse/x1.verse': 'BOOST_A\n'}); rig.commit('more'); rig.git('checkout', '-q', 'main')
    first, second = rig.finish(first, rig.ask('a', HP(207))); assert first['state'] == second['state'] == 'passed', (first['why'], second['why'])


def test_refuses_a_project_that_is_not_main_and_names_that_are_not_branches(rig):
    for name in ('nope', '--upload-pack=x', 'a b'): assert not rig.bench.submit({'name': 'n', 'branch': name, 'steps': [{'sleep': 0}]})['accepted']
    rig.branch('a', {'verse/x1.verse': '#\n'}); (rig.content / 'island' / 'ui.verse').write_text('someone was here')
    a, plain = rig.finish(rig.ask('a'), rig.submit({'pick': 1}, END))
    assert a['state'] == 'error' and 'is not main' in a['why'] and 'island/ui.verse' in a['why'] and plain['state'] == 'passed'


def test_a_crash_with_branches_in_the_project_is_undone(rig):
    rig.branch('a', {'verse/ui.verse': 'changed\n', 'verse/new.verse': 'n\n'}); rig.ask('a'); rig.bench._prepare()
    assert (rig.content / 'island' / 'new.verse').exists(); rig.bench.jobs.clear(); rig.new(); rig.bench.jobs.clear(); rig.drain()
    assert rig.files() == rig.before
