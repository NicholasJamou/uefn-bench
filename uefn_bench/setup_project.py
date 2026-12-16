"""uefn-bench init: writes a project's bench.json by reading the project. doctor: says what is wrong without touching UEFN."""
import json, os, re
from .bench import DEFAULTS
from .branches import BranchError, Branches, plain
from .project import GUARD, KIT, Project
from .server import load
from .uefn import Uefn, UefnError

RESET = '''# uefn-bench: how this game forgets a player. The bench puts this file in for a test run and takes it out again.
# Put the player's saved data back to new here, e.g.   if (set PlayerSaves[Player] = player_save{}) {}
# If the game saves nothing, leave it as it is.
using { /Verse.org/Simulation }

BenchResetSave(Player:player):void =
    Print("BENCH this game has no save to reset")
'''
CLASS = re.compile(r'^(\w+)(?:<\w+>)*\s*:=\s*class(?:<\w+>)*\s*\([^)]*\bcreative_device\b[^)]*\)', re.M)


def find_tests(content):
    """[(folder in Content, file, class)] for every device that starts with the guard the bench looks for."""
    out = []
    for root, _, files in os.walk(content):
        for f in sorted(files):
            if not f.endswith('.verse'): continue
            with open(os.path.join(root, f), encoding='utf-8', errors='replace') as h: s = h.read()
            guards = list(re.finditer(GUARD, s))
            if len(guards) != 1 or not re.search(r'@editable\s+(?:var\s+)?Enabled\b', s): continue
            owner = [m for m in CLASS.finditer(s) if m.start() < guards[0].start()]
            folder = '' if root == content else os.path.relpath(root, content).replace('\\', '/')
            if owner: out.append((folder, f, owner[-1][1]))
    return out


def init(project, out):
    """Writes bench.json and bench_project.verse in the folder out. Never writes in the UEFN project."""
    content = os.path.join(project, 'Content')
    if not os.path.isdir(content): raise SystemExit(f'{project} has no Content folder: give the folder that holds the .uefnproject file')
    target = os.path.join(out, 'bench.json')
    if os.path.exists(target): raise SystemExit(f'{target} is already there')
    tests = find_tests(content); folders = [t[0] for t in tests]
    verse_dir = max(sorted(set(folders)), key=folders.count) if folders else ''
    cfg = {'name': re.sub(r'\W+', '-', os.path.basename(os.path.abspath(project))).lower(), 'content_dir': os.path.abspath(content).replace('\\', '/'),
           'verse_dir': verse_dir, 'verse_files': ['bench_project.verse'],
           'tests': [{'pick': i, 'file': f, 'class': c, 'about': 'what it checks, and the log line it ends with', 'set': {}}
                     for i, (_, f, c) in enumerate([t for t in tests if t[0] == verse_dir], 1)]}
    os.makedirs(out, exist_ok=True)
    with open(target, 'w', encoding='utf-8') as f: json.dump(cfg, f, indent=1)
    own = os.path.join(out, 'bench_project.verse')
    if not os.path.exists(own):
        with open(own, 'w', encoding='utf-8', newline='\n') as f: f.write(RESET)
    print(f"wrote {target}\n  Verse folder: Content/{verse_dir}\n  tests found: {', '.join(t['class'] for t in cfg['tests']) or 'none yet (see examples/bench_example.verse)'}")
    for d, f, c in tests:
        if d != verse_dir: print(f'  left out {d}/{f}: a bench covers one Verse folder')
    print(f'Next: fill in {own} if the game saves anything, then run  uefn-bench doctor {target}')


def doctor(path):
    """Prints what is ready and what isn't; True when all is well. Reads only."""
    good = True
    def say(ok, text):
        nonlocal good
        good = good and ok; print(('  ok   ' if ok else '  FIX  ') + text)
    cfg = {**DEFAULTS, **load(path)}
    p = Project(cfg, os.path.join(os.path.dirname(os.path.abspath(path)), '.doctor-unused'))
    say(True, f"project folder {cfg['content_dir']}")
    try: say(True, 'test classes look like ' + p.class_path('my_test_device'))
    except ValueError as e: say(False, str(e))
    if not cfg['tests']: say(False, 'no tests listed in bench.json')
    for t in cfg['tests']:
        rel = p.rel(t['file'])
        try: say(p.original(rel) is not None and bool(p._patched(rel, p.original(rel))), f"test {t['pick']}: Content/{rel}" + ('' if p.original(rel) is not None else ' is not there'))
        except ValueError as e: say(False, f"test {t['pick']}: {e}")
    picks = [t['pick'] for t in cfg['tests']]
    if len(set(picks)) != len(picks) or any(not isinstance(n, int) or n < 1 for n in picks): say(False, 'each test needs its own pick number, 1 or more')
    for f in [KIT] + cfg['verse_files']:
        say(os.path.exists(f), os.path.basename(f) + ('' if os.path.exists(f) else ' is missing'))
        if p.original(p.rel(os.path.basename(f))) is not None: say(False, f'Content/{p.rel(os.path.basename(f))} is already in the project: is another bench running, or was one stopped halfway? Start the bench and it cleans up')
    text = ''.join(open(f, encoding='utf-8').read() for f in cfg['verse_files'] if os.path.exists(f))
    say('BenchResetSave(' in text, 'BenchResetSave is written' if 'BenchResetSave(' in text else 'no verse_files entry has BenchResetSave(Player:player):void')
    if cfg.get('repo'):
        try:
            b = Branches(cfg['repo'], cfg.get('base', 'main'), cfg['sync']); want = b.verse(b.commit(b.base_name)); have = p.verse([s['to'] for s in cfg['sync']])
            diff = sorted(k for k in want.keys() | have.keys() if want.get(k) != (plain(have[k]) if k in have else None))
            say(not diff, f"the project's Verse {'matches' if not diff else 'differs from'} {b.base_name}" + (': ' + ', '.join(diff[:6]) if diff else ''))
        except (BranchError, OSError, KeyError) as e: say(False, f'branches: {e}')
    else: print('  --   no "repo" set, so checks can\'t name a git branch')
    try:
        u = Uefn(cfg.get('uefn_mcp', 'http://127.0.0.1:8000/mcp')); s = u.session('GetSessionStatus')
        say(True, "UEFN's MCP server answers")
        try: p.must_be_open(u); say(True, 'UEFN has this project open')
        except ValueError as e: say(False, str(e))
        print(f"  --   edit session: {s}" + ('' if s == 'Connected' else '. Press Launch Session before running checks'))
    except (UefnError, KeyError) as e: say(False, f'{e} Turn its MCP server on in Editor Preferences > Model Context Protocol')
    return good
