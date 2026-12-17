"""Puts the bench's Verse and test devices into a UEFN project, and takes them out again leaving every file as it was."""
import hashlib, json, os, re, shutil, uuid
from .storage import atomic_write, digest, write_json

KIT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bench_kit.verse')
GUARD = r'if \(not Enabled\?\):(\r?\n)\s+return'

PLACE = '''
import json
WANT = json.loads(%r)
sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
M = {a.get_actor_label(): a.get_path_name() for a in sub.get_all_level_actors()}
def ref(v): return [ref(x) for x in v] if isinstance(v, list) else M.get(v, v)
clash = [d['label'] for d in WANT if d['label'] in M]
missing = sorted({x for d in WANT for v in d['refs'].values() for x in (v if isinstance(v, list) else [v]) if x not in M and not str(x).startswith('/')})
out = []
if not clash and not missing:
    for d in WANT:
        r = await call_tool('EditorToolset.LevelToolset.AddToSceneFromAsset', assetPath=d['class'], name=d['owner'], xform=unreal.Transform(unreal.Vector(*d['at']), unreal.Rotator(0, 0, 0), unreal.Vector(1, 1, 1)))
        a = unreal.find_object(None, r['refPath']); a.modify()
        a.tags = [*a.tags, unreal.Name(d['owner'])]
        if not a.actor_has_tag(d['owner']): raise RuntimeError('could not mark test device')
        a.set_actor_label(d['label']); a.set_actor_hidden_in_game(True); a.set_actor_enable_collision(False)
        v = dict(d['values']); v.update({k: ref(x) for k, x in d['refs'].items()})
        if v:
            s = json.loads(await call_tool('EditorToolset.ObjectToolset.GetProperties', instance={'refPath': a.get_path_name()}, properties=['Script']))['Script']['refPath']
            await call_tool('EditorToolset.ObjectToolset.SetProperties', instance={'refPath': s}, values=json.dumps(v))
        out.append(a.get_path_name())
    if not unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True):
        raise RuntimeError('could not save test devices')
json.dumps(dict(placed=out, clash=clash, missing=missing))
'''
REMOVE = '''
import json
WANT = json.loads(%r)
sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
def owned(a):
    return any(a.actor_has_tag(d['owner']) and (not d.get('path') or a.get_path_name() == d['path']) for d in WANT)
actors = [a for a in sub.get_all_level_actors() if owned(a)]
for a in actors: sub.destroy_actor(a)
if actors and not unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True):
    raise RuntimeError('could not save device removal')
json.dumps(dict(left=[a.get_path_name() for a in sub.get_all_level_actors() if owned(a)]))
'''


class Project:
    def rel(self, name):
        """A file in the project's Verse folder, as a path in Content."""
        return f"{self.cfg['verse_dir']}/{name}".lstrip('/')

    def id(self):
        ids = [f[:-8] for f in os.listdir(os.path.dirname(os.path.abspath(self.content))) if f.endswith('.uplugin')]
        if len(ids) != 1: raise ValueError(f'expected one .uplugin file beside {self.content}, found {len(ids)}')
        return ids[0]

    def must_be_open(self, uefn):
        """The editor may have another project open: then the bench would change one game and push the other."""
        world = uefn.python('str(unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world().get_path_name())')
        if not world.startswith(f'/{self.id()}/'): raise ValueError(f'UEFN has another project open ({world.split(".")[-1]}): open the one in {self.content}')

    def class_path(self, name):
        """The asset path UEFN gives a Verse class in that folder: /<project id>/_Verse.<folder>-<class>."""
        if name.startswith('/'): return name
        return f"/{self.id()}/_Verse.{'-'.join([*filter(None, self.cfg['verse_dir'].split('/')), name])}"

    def __init__(self, cfg, state):
        self.cfg, self.content, self.state = cfg, cfg['content_dir'], state
        self.note = os.path.join(state, 'installed.json')          # exists while test parts are in the project
        self.kept = os.path.join(state, 'originals')

    def prints(self):
        """{relative path: sha256} of every project file."""
        out = {}
        for root, _, files in os.walk(self.content):
            for f in files:
                p = os.path.join(root, f)
                with open(p, 'rb') as h: out[os.path.relpath(p, self.content).replace('\\', '/')] = hashlib.sha256(h.read()).hexdigest()
        return out

    @property
    def installed(self): return os.path.exists(self.note)

    @property
    def ready(self):
        return self.note_read().get('ready', False)

    def _devices(self):
        out = [{'label': 'bench_listener', 'class': self.class_path('bench_listener_device'), 'at': [0, 0, -2000], 'values': {}, 'refs': {}}]
        lib = {}
        if self.cfg.get('devices_file'):
            with open(self.cfg['devices_file'], encoding='utf-8') as f: lib = json.load(f)
        for t in self.cfg['tests']:
            d = lib.get(t.get('device'), {})
            vals = {**d.get('values', {}), **t.get('set', {}), 'Enabled': False}
            refs = {k: vals.pop(k) for k in self.cfg.get('reference_properties', []) if k in vals}
            refs.update({k: vals.pop(k)['actor'] for k in [k for k, v in vals.items() if isinstance(v, dict) and 'actor' in v]})
            out.append({'label': t.get('device') or 'bench_' + t['class'], 'class': self.class_path(t.get('class') or d['class']), 'at': d.get('at', [0, 0, -2000]), 'values': vals, 'refs': refs})
        return out

    def _tests(self):
        return {self.rel(t['file']): t for t in self.cfg['tests']}

    def _patched(self, rel, data):
        """A file as the bench wants it: a test's guard becomes "has the bench picked me?"."""
        t = self._tests().get(rel)
        if not t or data is None: return data
        new, n = re.subn(self.cfg.get('guard', GUARD), lambda m: f"BenchGo := BenchPicked(GetPlayspace(), {int(t['pick'])}){m[1]}"
                         f"        if (not BenchGo?):{m[1]}            return", data.decode('utf-8'))
        if n != 1: raise ValueError(f"{t['file']}: expected one 'if (not Enabled?): return' guard, found {n}")
        for old, to in t.get('replace', []):
            new, n = re.subn(old, lambda _: to, new)
            if n < 1: raise ValueError(f"{t['file']}: nothing matches {old}")
        return new.encode('utf-8')

    def _kept(self, rel): return os.path.join(self.kept, rel)

    def _read(self, path):
        if not os.path.exists(path): return None
        with open(path, 'rb') as f: return f.read()

    def original(self, rel, note=None):
        """The project's own version of a file, whatever the bench has done to it; None if it has none."""
        n = note or self.note_read()
        if rel in n['touched']:
            return self._read(self._kept(rel)) if rel in n['before'] else None
        return self._read(os.path.join(self.content, rel))

    def verse(self, folders):
        """The project's own Verse in these folders, as {path: bytes}."""
        n, out = self.note_read(), {}
        for d in folders:
            here = os.path.join(self.content, d); at = lambda f: f'{d}/{f}'.lstrip('/')
            names = set(os.listdir(here)) if os.path.isdir(here) else set()
            names |= {r.split('/')[-1] for r in n['touched'] if r.rpartition('/')[0] == d}
            for f in names:
                data = self.original(at(f), n) if f.endswith('.verse') else None
                if data is not None: out[at(f)] = data
        return out

    def note_read(self):
        if not self.installed: return {'touched': []}
        with open(self.note) as f: n = json.load(f)
        if n.get('content') != os.path.normcase(os.path.realpath(self.content)):
            raise ValueError('Recovery state belongs to another project or v0.1.0. Check the backup before continuing.')
        return n

    def _check(self, rel, expected):
        if digest(self._read(os.path.join(self.content, rel))) != expected:
            raise ValueError(f'{rel} changed outside the bench. Preserve the edit and restore the original before continuing.')

    def _replace(self, rel, data, expected):
        path = os.path.join(self.content, rel)
        if data is None:
            self._check(rel, expected)
            if expected is not None: os.remove(path)
        else:
            atomic_write(path, data, before_replace=lambda: self._check(rel, expected))


    def use(self, changes):
        """Makes the project's Verse its own version plus these changes ({path: bytes or None}) plus the bench's parts."""
        n = self.note_read()
        own = {self.rel(os.path.basename(p)): p for p in [KIT] + self.cfg.get('verse_files', [])}
        want = {}
        for rel in set(n['touched']) | set(changes) | set(own) | set(self._tests()):
            mine = self.original(rel, n)
            if rel in own:
                if mine is not None or rel in changes: raise ValueError(f'{rel} is already in the project')
                want[rel] = self._read(own[rel])
            elif rel in changes:
                data = changes[rel]
                if data is not None and mine is not None and b'\r\n' in mine: data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
                want[rel] = self._patched(rel, data)
            else: want[rel] = self._patched(rel, mine)
            if rel in self._tests() and want[rel] is None: raise ValueError(f'{rel}: the bench needs this test, but it is missing')
        # Validate the entire batch before changing anything. Trust only the
        # latest committed write, even if an earlier batch had identical bytes.
        for rel in want:
            self._check(rel, n['current'].get(rel, n['before'].get(rel)))
        for rel in want:
            if rel not in n['current']:
                original = self.original(rel, n)
                if original is not None: atomic_write(self._kept(rel), original)
                n['current'][rel] = n['before'].get(rel)
                n['touched'].append(rel)
        pending = {rel: digest(data) for rel, data in want.items()}
        # A crash may leave either side of each atomic replacement on disk.
        self._note(touched=n['touched'], current=n['current'], pending=pending, ready=False)
        for rel, data in want.items():
            if pending[rel] != n['current'][rel]:
                self._replace(rel, data, n['current'][rel])
        self._note(current=pending, pending={}, ready=n['ready'])

    def install(self, uefn, held=lambda: False):
        """Journal each actor's unique ownership tag before asking UEFN to create it."""
        errors = uefn.build()
        if errors or held(): return errors
        devices = self._devices()
        os.makedirs(self.kept, exist_ok=True)
        write_json(self.note, {'content': os.path.normcase(os.path.realpath(self.content)),
                               'before': self.prints(), 'touched': [], 'current': {}, 'pending': {},
                               'devices': [], 'ready': False})
        try: self.use({}); errors = uefn.build()
        except ValueError: self.remove(uefn); raise
        if errors or held():
            self.remove(uefn); return ['with the bench installed: ' + e for e in errors]
        for d in devices: d['owner'] = 'uefn_bench_' + uuid.uuid4().hex
        owned = [{'owner': d['owner']} for d in devices]
        self._note(devices=owned)
        r = json.loads(uefn.python(PLACE % json.dumps(devices)))
        if r['clash'] or r['missing']:
            self._note(devices=[])
            self.remove(uefn); raise ValueError(f"already in the level: {', '.join(r['clash'])}" if r['clash'] else
                                                f"a test device needs these actors, but the level has none with that name: {', '.join(r['missing'])}")
        for d, path in zip(owned, r['placed'], strict=True): d['path'] = path
        self._note(devices=owned, ready=True)
        return []

    def _note(self, **kw):
        write_json(self.note, {**self.note_read(), **kw})

    def remove(self, uefn):
        """Restore owned changes. Retain the journal and originals on conflict."""
        if not self.installed: return []
        n = self.note_read()
        self._note(ready=False)
        if n['devices']:
            left = json.loads(uefn.python(REMOVE % json.dumps(n['devices'])))['left']
            if left: raise ValueError(f'could not remove {left}')
            self._note(devices=[])
        conflicts = []
        for rel in n['touched']:
            current = digest(self._read(os.path.join(self.content, rel)))
            if current == n['before'].get(rel): continue
            if current != n['current'][rel] and not (rel in n['pending'] and current == n['pending'][rel]):
                conflicts.append(rel)
                continue
            original = self._read(self._kept(rel)) if rel in n['before'] else None
            if digest(original) != n['before'].get(rel):
                raise ValueError(f'original backup damaged or missing: {rel}')
            self._replace(rel, original, current)
        if conflicts: return sorted(conflicts)
        now, was = self.prints(), n['before']
        diff = sorted(k for k in now.keys() | was.keys() if now.get(k) != was.get(k))
        os.remove(self.note); shutil.rmtree(self.kept, ignore_errors=True)
        return diff
