import json, os
import pytest
from test_bench import END, GUARDED, Rig
from uefn_bench import setup_project
from uefn_bench.server import load

TEST = 'using { /Fortnite.com/Devices }\n{}<public> := class<concrete>(creative_device):\n    @editable Enabled:logic = false\n' + GUARDED.split('\r\n', 1)[1].replace('\r', '')


def island(tmp, files):
    for p, s in files.items(): f = tmp / 'My Island' / 'Content' / p; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(s)
    (tmp / 'My Island' / 'abc-123.uplugin').write_text('{}'); return str(tmp / 'My Island')


def test_init_finds_tests_and_the_doctor_agrees(tmp_path, capsys):
    p = island(tmp_path, {'one.verse': TEST.replace('{}<', 'one_device<'), 'two.verse': TEST.replace('{}<', 'two_device<'), 'sub/far.verse': TEST.replace('{}<', 'far_device<'), 'game.verse': 'x := 1\n'})
    before = {f: f.read_bytes() for f in (tmp_path / 'My Island').rglob('*') if f.is_file()}
    out = tmp_path / 'bench'; setup_project.init(p, str(out)); cfg = load(str(out / 'bench.json'))
    assert cfg['name'] == 'my-island' and cfg['verse_dir'] == '' and [(t['pick'], t['file'], t['class']) for t in cfg['tests']] == [(1, 'one.verse', 'one_device'), (2, 'two.verse', 'two_device')]
    assert 'left out sub/far.verse' in capsys.readouterr().out
    raw = json.loads((out / 'bench.json').read_text()); raw['uefn_mcp'] = 'http://127.0.0.1:9/mcp'; (out / 'bench.json').write_text(json.dumps(raw))
    assert not setup_project.doctor(str(out / 'bench.json')); said = capsys.readouterr().out
    assert said.count('FIX') == 1 and 'MCP server on' in said and '/abc-123/_Verse.my_test_device' in said
    (tmp_path / 'My Island' / 'Content' / 'one.verse').write_text('no guard'); setup_project.doctor(str(out / 'bench.json')); assert 'FIX  test 1' in capsys.readouterr().out
    (tmp_path / 'My Island' / 'Content' / 'one.verse').write_bytes(before[tmp_path / 'My Island' / 'Content' / 'one.verse'])
    assert {f: f.read_bytes() for f in (tmp_path / 'My Island').rglob('*') if f.is_file()} == before
    with pytest.raises(SystemExit): setup_project.init(p, str(out))


def test_runs_with_verse_at_the_top_of_content(tmp_path):
    rig = Rig(tmp_path)
    for f in ('a.verse', 'b.verse'): (rig.content / 'island' / f).rename(rig.content / f)
    rig.cfg.update(verse_dir='', ready=''); rig.before = rig.files(); rig.new(); a = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert rig.bench.result(a)['state'] == 'passed', rig.bench.result(a)['why']
    assert rig.fake.level['test_a']['class'] == '/abc-123/_Verse.a_device' and rig.fake.level['bench_listener']['class'] == '/abc-123/_Verse.bench_listener_device'
    rig.drain(); assert rig.files() == rig.before


def test_refuses_when_the_editor_has_another_project_open(tmp_path):
    rig = Rig(tmp_path); rig.fake.world = '/other/Elsewhere.Elsewhere'; a = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert 'another project open (Elsewhere)' in rig.bench.result(a)['why'] and rig.files() == rig.before and rig.pushes() == []
    rig.fake.world = '/abc-123/Map.Map'; rig.bench.cfg['linger_seconds'] = 999; rig.submit({'pick': 1}, END); rig.bench.tick()
    inside = rig.files(); rig.fake.world = '/other/Elsewhere.Elsewhere'; rig.bench.set_hold(True)
    with pytest.raises(ValueError): rig.bench.tick()
    assert rig.files() == inside and rig.bench.project.installed                     # nothing half-removed: it waits for the right project


def test_a_missing_actor_is_named(tmp_path):
    rig = Rig(tmp_path); rig.cfg['tests'][0]['set']['Bay'] = {'actor': 'Bay Nine'}; rig.new(); a = rig.submit({'pick': 1}, END); rig.bench.tick()
    assert 'none with that name: Bay Nine' in rig.bench.result(a)['why'] and rig.files() == rig.before
