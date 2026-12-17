"""The bench: one queue of checks, run many to a push in one UEFN session.

A check is {"name", "agent", "branch", "steps": [...]}. "branch" is the git branch to test, or a list to test together; without
one, the check runs on the project as it is. Steps run in order:
  {"pick": 3}                                  start the project's Verse test 3
  {"press": "E", "seconds": 0.15}              press a key in the game (not SpaceBar or LeftControl: the bench uses them)
  {"sleep": 2}
  {"wait": "regex", "timeout": 60}             wait for the next log line that matches; fails if it never comes
  {"expect": "regex"}                          a line so far must match
  {"never": "regex"}                           no line so far may match
  {"number": "regex with one (group)", "want": 103.1, "within": 0.03}
  {"picture": "name"}                          the game view now
  {"pictures_until": "regex", "timeout": 300}  a picture at every BenchPicture("name") in the Verse test, until that line
"""
import hashlib, json, os, re, threading, time, uuid
from datetime import datetime, timezone
from . import desk
from .branches import BranchError, Branches, plain
from .project import Project
from .storage import write_json
from .uefn import UefnError

KINDS = ('pick', 'press', 'sleep', 'wait', 'expect', 'never', 'number', 'picture', 'pictures_until')
DEFAULTS = {'verse_dir': '', 'ready': '', 'max_session_hours': 8, 'quiet_seconds': 120, 'linger_seconds': 45, 'jump_gap': 1.3, 'settle_seconds': 1.5,
            'round_timeout': 60, 'allow_start_session': False, 'tests': [],
            'editor_log': '%LOCALAPPDATA%/UnrealEditorFortnite/Saved/Logs/UnrealEditorFortnite.log'}


class Failed(Exception):
    """The check ran and the game did the wrong thing. Anything else that goes wrong is an error, not a failure."""


def _names(check):
    b = check.get('branch') or []
    return [b] if isinstance(b, str) else b


def tip_key(base, j): return (base, *sorted(j['commits'].values()))


def validate(check, tests):
    """A list of problems, in words an agent can act on."""
    if not isinstance(check, dict): return ['the check must be an object']
    bad = [] if str(check.get('name') or '').strip() else ['give the check a name']
    if not isinstance(_names(check), list) or not all(isinstance(b, str) and b for b in _names(check)): bad.append('branch must be a branch name, or a list of them')
    steps = check.get('steps')
    if not isinstance(steps, list) or not steps: return bad + ['steps must be a non-empty list']
    for i, s in enumerate(steps, 1):
        k = [x for x in KINDS if isinstance(s, dict) and x in s]
        if len(k) != 1: bad.append(f"step {i}: use exactly one of {', '.join(KINDS)}"); continue
        k = k[0]; v = s[k]
        if k in ('wait', 'expect', 'never', 'number', 'pictures_until'):
            try: groups = re.compile(v).groups
            except (re.error, TypeError) as e: bad.append(f'step {i}: bad regex: {e}'); continue
            if k == 'number' and (groups != 1 or not isinstance(s.get('want'), (int, float))):
                bad.append(f'step {i}: number needs one (group) and a numeric "want"')
        if k == 'pick' and v not in tests: bad.append(f"step {i}: no test {v}; this project has {tests or 'none'}")
        if k == 'press' and (not isinstance(v, str) or v in ('SpaceBar', 'LeftControl')):
            bad.append(f'step {i}: name a key other than SpaceBar or LeftControl, which the bench uses itself')
        if k == 'picture' and not isinstance(v, str): bad.append(f'step {i}: give the picture a name')
        for n in ('timeout', 'seconds', 'within') + (('sleep',) if k == 'sleep' else ()):
            if n in s and (isinstance(s[n], bool) or not isinstance(s[n], (int, float)) or not 0 <= s[n] <= 900):
                bad.append(f'step {i}: {n} must be a number from 0 to 900')
    return bad


class Bench:
    def __init__(self, cfg, state, uefn, in_use=desk.in_use):
        self.cfg, self.state, self.uefn, self.in_use = {**DEFAULTS, **cfg}, state, uefn, in_use
        os.makedirs(os.path.join(state, 'results'), exist_ok=True)
        self.project = Project(self.cfg, state)
        self.branches = Branches(self.cfg['repo'], self.cfg.get('base', 'main'), self.cfg['sync']) if self.cfg.get('repo') else None
        self.working = False
        self.recovering = self.project.installed
        self.good = set()                                   # branch mixes known to build
        self.lock = threading.Condition()
        self.jobs, self.hold, self.doing, self.waiting, self.last_clean = {}, None, 'idle', '', ''
        self.hold_path = os.path.join(state, 'hold.json')
        if os.path.exists(self.hold_path):
            with open(self.hold_path, encoding='utf-8') as f: self.hold = json.load(f)
        self.sent = None                                    # what the session last got: {path: (size, mtime), or a hash for Verse}
        self.session_dirty = self.project.installed         # the running session may hold test parts (also after a crash)
        self.pushes, self.session_from, self.ended = 0, None, 0
        for f in sorted(os.listdir(os.path.join(state, 'results'))):
            p = os.path.join(state, 'results', f, 'result.json')
            if os.path.exists(p):
                with open(p, encoding='utf-8') as h: j = json.load(h)
                if j['state'] == 'running': j['state'] = 'queued'
                for k, v in (('branches', []), ('commits', {}), ('ran_with', [])): j.setdefault(k, v)
                self.jobs[j['id']] = j

    # ---- what agents call

    def submit(self, check):
        bad = validate(check, sorted(t['pick'] for t in self.cfg['tests']))
        names, commits = [], {}
        if not bad:
            names = sorted(set(_names(check)))
            try:                                            # fixed now, so the answer is about the code that was submitted
                if names and not self.branches: raise BranchError('this bench has no "repo" set, so it cannot test branches')
                commits = {b: self.branches.commit(b) for b in names}
            except BranchError as e: bad = [str(e)]
        if bad: return {'accepted': False, 'problems': bad}
        j = {'id': time.strftime('%d%H%M%S-') + uuid.uuid4().hex[:4], 'name': check['name'], 'agent': check.get('agent', ''),
             'branches': names, 'commits': commits, 'ran_with': [], 'left_out': '',
             'steps': check['steps'], 'state': 'queued', 'why': '', 'pictures': [], 'log': [], 'seconds': 0}
        with self.lock:
            self.jobs[j['id']] = j; self._save(j); self.lock.notify_all()
            ahead = sum(x['state'] in ('queued', 'running') for x in self.jobs.values()) - 1
        return {'accepted': True, 'id': j['id'], 'ahead': ahead, 'waiting': self.waiting}

    def result(self, id, wait=0):
        end = time.time() + min(max(float(wait), 0), 50)
        with self.lock:
            while True:
                j = self.jobs.get(id)
                if not j: return {'error': f'no check {id}'}
                left = end - time.time()
                if j['state'] not in ('queued', 'running') or left <= 0: break
                self.lock.wait(left)
            out = {k: v for k, v in j.items() if k != 'steps'}
            if j['state'] in ('queued', 'running'): out['waiting'] = self.waiting or self.doing
            return out

    def status(self):
        with self.lock:
            return {'doing': self.doing, 'waiting': self.waiting, 'hold': self.hold, 'pushes': self.pushes,
                    'test_parts_in_project': self.project.installed or (self.hold is not None and self.working), 'last_clean': self.last_clean,
                    'tests': [{'pick': t['pick'], 'about': t.get('about', t['file'])} for t in self.cfg['tests']],
                    'queued': [{'id': j['id'], 'name': j['name'], 'agent': j['agent'], 'branches': j['branches'],
                                'note': j.get('apart', '')} for j in self._queued()]}

    def set_hold(self, on, who='', why=''):
        with self.lock:
            hold = {'who': who, 'why': why} if on else None
            write_json(self.hold_path, hold)
            self.hold = hold
            self.lock.notify_all()
        return self.status()

    # ---- the one worker that touches UEFN

    def run_forever(self, stop):
        while not stop.is_set():
            try: idle = self.tick()
            except Exception as e:                          # keep serving; the reason shows in bench_status
                self.waiting, idle = f'{type(e).__name__}: {e}', True
            if idle:
                with self.lock: self.lock.wait(2)

    def tick(self):
        """One turn of work. True when there was nothing to do, or it has to wait."""
        # Reserve the worker before checking the hold. A hold cannot report clean
        # while an earlier tick might still write files or finish an editor call.
        with self.lock:
            if self.hold and not self.project.installed:
                self.waiting, self.doing = self._busy(), 'idle'
                return True
            self.working = True
        try:
            return self._work()
        finally:
            with self.lock:
                self.working = False
                self.lock.notify_all()

    def _work(self):
        if self.project.installed and (self.hold or self.recovering or not self.project.ready):
            if not self._take_out(): return True
        self.recovering = False
        with self.lock: queued = self._queued()
        if queued:
            self.waiting = self._blocked()
            if self.waiting: self.doing = 'idle'; return True
            self._batch(); return False
        self.waiting = ''
        if (self.project.installed or self.session_dirty) and time.time() - self.ended >= self.cfg['linger_seconds']:
            self.waiting = self._busy()
            if not self.waiting: self._clean(); return False
        self.doing = 'idle'
        return True

    def _queued(self): return [j for j in self.jobs.values() if j['state'] == 'queued']

    def _busy(self):
        if self.hold: return f"on hold ({self.hold['who'] or 'someone'}: {self.hold['why'] or 'no reason given'})"
        return 'someone is using Fortnite' if self.in_use(self.cfg['quiet_seconds']) else ''

    def _blocked(self):
        if self._busy(): return self._busy()
        status = self.uefn.session('GetSessionStatus')
        if status not in ('Connected', 'Disconnected'): return f'the session is busy ({status})'
        if status == 'Connected':
            return '' if self.uefn.clients() else "Fortnite isn't in the edit session; it may be in use for something else"
        return '' if self.cfg['allow_start_session'] else 'no edit session: press Launch Session in UEFN'

    def _save(self, j):
        d = os.path.join(self.state, 'results', j['id']); os.makedirs(d, exist_ok=True)
        write_json(os.path.join(d, 'result.json'), j)

    def _finish(self, j, state, why=''):
        with self.lock:
            j['state'], j['why'] = state, why; self._save(j); self.lock.notify_all()

    def _batch(self):
        run = []
        try:
            run = self._prepare()
            if not run or self.hold: return
            self._session()
            if self.hold: return
            self._push()
            if self.hold: return
            self._reset()
        except (UefnError, ValueError, OSError) as e:               # not the fault of any one check
            for j in run or self._queued(): self._finish(j, 'error', str(e))
            return
        finally: self.ended = time.time()
        for n, j in enumerate(run):
            self.waiting = self._blocked()
            if self.waiting: return                                 # someone sat down to play: the rest stay queued
            with self.lock: j['state'] = 'running'; self._save(j)
            self.doing = f"running {j['name']}"; t = time.time()
            try: self._check(j); end = ('passed', '')
            except Failed as e: end = ('failed', str(e))
            except Exception as e: end = ('error', f'{type(e).__name__}: {e}')
            j['seconds'] = round(time.time() - t, 1)
            try: self._reset()
            except Exception as e:                                  # nothing after this could be trusted
                self._finish(j, *end); self.ended = time.time()
                for x in run[n + 1:]: self._finish(x, 'error', f"the save could not be reset after \"{j['name']}\": {e}")
                return
            self._conclude(j, *end); self.ended = time.time()

    def _conclude(self, j, state, why):
        others = sorted(set(j['ran_with']) - set(j['branches']))
        if state == 'failed' and others:                            # is it this branch, or the mix? run it by itself to find out
            j['mixed'] = {'with': others, 'why': why}
            self._finish(j, 'queued'); return
        if j.get('mixed') and state == 'passed':
            state, why = 'failed', f"passes by itself, but fails together with {', '.join(j['mixed']['with'])}: {j['mixed']['why']}"
        elif j.get('mixed') and state == 'failed': why += ' (by itself too, so it is not a clash with another branch)'
        self._finish(j, state, why)

    # ---- choosing what goes into one push

    def _prepare(self):
        """Puts the next push's Verse in the project and returns the checks to run on it. The rest stay queued."""
        self.doing = 'putting the test parts in and building'
        self.project.must_be_open(self.uefn)
        if not self.project.installed:
            errors = self.project.install(self.uefn, lambda: self.hold is not None)
            if self.hold: return []
            if errors: raise ValueError('the project does not build:\n' + '\n'.join(errors[:20]))
        if self.hold: return []
        with self.lock: queued = self._queued()
        first = queued[0]
        if not first['branches']:
            run = [j for j in queued if not j['branches']]
            self.project.use({}); errors = self.uefn.build()
            if errors: raise ValueError('the project does not build:\n' + '\n'.join(errors[:20]))
            return self._together(run, [])
        try: base = self._base()
        except (ValueError, BranchError) as e:              # stops the checks on branches, not the plain ones
            for j in [j for j in queued if j['branches']]: self._finish(j, 'error', str(e))
            return []
        if first.get('mixed'):
            tip, why = self._alone(base, first)
            if why: self._finish(first, 'error', why); return []
            self._apply(base, tip)
            return self._together([first], first['branches'])
        tip, have, run = base, {}, []
        for j in [j for j in queued if j['branches'] and not j.get('mixed')]:
            if self.hold: return []
            self.doing = f"building {', '.join(j['branches'])} alone"
            own, why = self._alone(base, j)
            if why: self._finish(j, 'error', why); continue
            if any(have.get(b, c) != c for b, c in j['commits'].items()): continue      # the branch moved on: next push
            new = {b: c for b, c in j['commits'].items() if b not in have}
            if new and have:
                self.doing = f"building {', '.join(j['branches'])} with {', '.join(have)}"
                try: mix = self._merge(tip, new)
                except BranchError as e: j['apart'] = str(e); continue                  # can't share this push: it gets its own
                errors = self._build(base, mix)
                if errors: j['apart'] = 'does not build together: ' + errors[0]; continue
                tip = mix
            elif new: tip = own
            have.update(new); run.append(j)
        if run: self._apply(base, tip)
        return self._together(run, have)

    def _together(self, run, names):
        for j in run: j['ran_with'] = sorted(names)
        return run

    def _base(self):
        """The base commit, once the project is known to hold exactly that: a branch must not be tested on other code."""
        base = self.branches.commit(self.branches.base_name)
        want, have = self.branches.verse(base), self.project.verse([s['to'] for s in self.branches.sync])
        diff = sorted(p for p in want.keys() | have.keys() if want.get(p) != (plain(have[p]) if p in have else None))
        if diff: raise ValueError(f"the UEFN project's Verse is not {self.branches.base_name}, so branches can't be tested on it. Sync it first. Different: " + ', '.join(diff[:8]))
        return base

    def _merge(self, tip, commits):
        for c in commits.values(): tip = self.branches.merge(tip, c)
        return tip

    def _alone(self, base, j):
        """(commit of base plus this check's branches, what is wrong with it)."""
        try:
            tip = self._merge(base, j['commits'])
            j['left_out'] = self.branches.left_out(base, tip)
        except BranchError as e: return None, str(e)
        if tip_key(base, j) not in self.good:
            errors = self._build(base, tip)
            if errors: return None, 'does not build:\n' + '\n'.join(errors[:20])
            self.good.add(tip_key(base, j))
        return tip, ''

    def _apply(self, base, tip): self.project.use(self.branches.changes(base, tip)); self._must_build()

    def _must_build(self):
        errors = self.uefn.build()
        if errors: raise ValueError('a build that worked a moment ago now fails:\n' + '\n'.join(errors[:20]))

    def _build(self, base, tip):
        try: self.project.use(self.branches.changes(base, tip))
        except ValueError as e: return [str(e)]                     # e.g. the branch changed a test so the bench can't start it
        return self.uefn.build()

    def _take_out(self):
        self.doing = 'taking the test parts out'
        self.project.must_be_open(self.uefn)
        diff = self.project.remove(self.uefn)
        self.last_clean = f"{time.strftime('%d %b %H:%M')}: " + ('every project file is as it was' if not diff
                          else 'files changed since the bench went in: ' + ', '.join(diff[:10]))
        self.doing = 'idle'
        if self.project.installed:
            self.waiting = 'cleanup blocked by edits, preserve your changes and restore originals: ' + ', '.join(diff[:10])
            return False
        return True

    def _clean(self):
        """Test parts out, and the running session back on the clean build."""
        if self.project.installed and not self._take_out(): return
        self.doing = 'putting the clean build back'
        self.project.must_be_open(self.uefn)
        errors = self.uefn.build()
        if errors: self.last_clean += '; but the project does not build: ' + errors[0]
        elif self.uefn.session('GetSessionStatus') == 'Connected': self._push()
        if not self.hold: self.session_dirty = False
        self.doing = 'idle'

    # ---- session and push

    def _session(self):
        if self.uefn.session('GetSessionStatus') != 'Connected': self.doing = 'starting a session'
        elif self._session_age() > self.cfg['max_session_hours'] * 3600:
            self.doing = 'replacing the session before its server expires'; self.uefn.session('StopSession')
        else: return
        self.session_dirty = True
        self.uefn.session('StartSession')                   # this uploads the whole project, so no push is needed after it
        end = time.time() + 300
        while not (self.uefn.session('GetSessionStatus') == 'Connected' and self.uefn.clients()):
            if time.time() > end: raise UefnError('the session did not connect within 5 minutes')
            time.sleep(2)
        self.session_from, self.sent = time.time(), self._stamps()

    def _session_age(self):
        """Seconds since the session joined its server; from the editor's log when the bench didn't start it itself."""
        log, last = os.path.expandvars(self.cfg['editor_log']), None
        if not self.session_from and log and os.path.exists(log):
            with open(log, encoding='utf-8', errors='replace') as f:
                for l in f:
                    if 'Session -> Start Activity: Matchmaking' in l: last = l
            if last: self.session_from = datetime.strptime(last[1:20], '%Y.%m.%d-%H.%M.%S').replace(tzinfo=timezone.utc).timestamp()
        return time.time() - self.session_from if self.session_from else 0

    def _stamps(self):
        out = {}
        for root, _, files in os.walk(self.cfg['content_dir']):
            for f in files:
                p = os.path.join(root, f)
                if f.endswith('.verse'):                    # trial builds rewrite Verse: only its contents count
                    with open(p, 'rb') as h: out[p] = hashlib.sha256(h.read()).hexdigest()
                else: s = os.stat(p); out[p] = (s.st_size, s.st_mtime_ns)
        return out

    def _push(self):
        if self.hold: return
        now = self._stamps()
        changed = None if self.sent is None else [p for p in now.keys() | self.sent.keys() if now.get(p) != self.sent.get(p)]
        if changed == [] or self.hold: return
        verse = changed is not None and all(p.endswith('.verse') for p in changed)
        self.doing = 'pushing ' + ('Verse only' if verse else 'the project')
        self.sent, self.session_dirty = None, True          # unknown until the push succeeds
        self.uefn.session('PushChanges', {'bVerseOnly': verse})
        self.sent = now; self.pushes += 1

    # ---- rounds and steps

    def _client(self):
        c = self.uefn.clients()
        if not c: raise UefnError('no Fortnite client in the session')
        return c[0]

    def _lines(self):
        new, self.cursor = self.uefn.log(self.cursor)
        self.seen += new
        return self.seen

    def _until(self, pattern, seconds, start=0):
        """Index of the first line from start on that matches, or None."""
        end = time.time() + seconds
        while True:
            lines = self._lines()
            for i in range(start, len(lines)):
                if re.search(pattern, lines[i]['message']): return i
            if time.time() >= end: return None
            time.sleep(0.3)

    def _stop_round(self):
        if self.uefn.session('GetGameState') == 'CanStart': return
        end, asked = time.time() + self.cfg['round_timeout'], False
        while self.uefn.session('GetGameState') != 'CanStart':
            if time.time() > end: raise UefnError('the round did not stop')
            if not asked:
                try: self.uefn.session('StopGame'); asked = True
                except UefnError as e:                      # a round that is still starting says Running but can't be stopped yet
                    if 'not currently available' not in str(e): raise
            time.sleep(0.3)

    def _round(self):
        """A fresh round; the log is read from here on."""
        self._stop_round()
        self.seen, self.cursor = [], self.uefn.log(0)[1]
        self.uefn.session('StartGame')
        for line, problem in ((self.cfg['ready'] or 'BENCH ready', f"the round started but the log never said \"{self.cfg['ready']}\""),
                              ('BENCH ready', 'the bench listener found no player character to control')):
            if self._until(line, self.cfg['round_timeout']) is None: raise UefnError(problem)

    def _jump(self, n):
        c = self._client()
        for _ in range(n): self.uefn.press(c, 'SpaceBar'); time.sleep(self.cfg['jump_gap'])

    def _reset(self):
        """Wipe the player's save in a round of its own, then leave it: games load parts of a save as the player joins."""
        self._signal(1)
        if self._until('BENCH save reset', 5) is None: raise UefnError('the save was not reset')
        self._stop_round()

    def _signal(self, jumps):
        """Starts a round and jumps; again in a new round if the game dropped a key press, which could pick the wrong test."""
        for attempt in range(4):
            # A shorter burst can already have run another device. Starting a
            # round reloads its save, so reset before retrying a selection.
            if attempt and jumps > 1: self._reset()
            self._round(); self._jump(jumps)
            k = self._until(r'^BENCH heard \d+$', 8)
            heard = self.seen[k]['message'] if k is not None else 'BENCH heard nothing'
            if heard == f'BENCH heard {jumps}': return
        raise UefnError(f'sent {jumps} jumps four times; last time: {heard}')

    def _check(self, j):
        j['log'], j['pictures'] = [], []
        folder = os.path.join(self.state, 'results', j['id'])
        if 'pick' in j['steps'][0]: self._signal(j['steps'][0]['pick'] + 1)
        else: self._round()
        at = 0
        def shot(name):
            time.sleep(self.cfg['settle_seconds'])          # the log line comes before the client has drawn the new screen
            p = os.path.join(folder, re.sub(r'\W+', '_', name) + '.png'); self.uefn.picture(self._client(), p); j['pictures'].append(p)
        try:
            for i, s in enumerate(j['steps'], 1):
                if 'pick' in s:
                    if i > 1: self._jump(s['pick'] + 1)
                    k = self._until(rf"^BENCH picked {s['pick']}$", 15, at)
                    if k is None: raise UefnError(f"test {s['pick']} did not start")
                    at = k + 1
                elif 'press' in s: self.uefn.press(self._client(), s['press'], s.get('seconds', 0.15))
                elif 'sleep' in s: time.sleep(s['sleep'])
                elif 'wait' in s:
                    k = self._until(s['wait'], s.get('timeout', 60), at)
                    if k is None: raise Failed(f"step {i}: no line matched \"{s['wait']}\" in {s.get('timeout', 60)} s")
                    at = k + 1
                elif 'expect' in s:
                    if self._until(s['expect'], 1) is None: raise Failed(f"step {i}: no line matched \"{s['expect']}\"")
                elif 'never' in s:
                    k = self._until(s['never'], 0)
                    if k is not None: raise Failed(f"step {i}: \"{self.seen[k]['message'][:200]}\"")
                elif 'number' in s:
                    k = self._until(s['number'], 1)
                    if k is None: raise Failed(f"step {i}: no line matched \"{s['number']}\"")
                    got, want, near = float(re.search(s['number'], self.seen[k]['message'])[1]), s['want'], s.get('within', 0)
                    if abs(got - want) > abs(want) * near: raise Failed(f'step {i}: got {got}, want {want} (within {near:.0%})')
                elif 'picture' in s: shot(s['picture'])
                elif 'pictures_until' in s: at = self._tour(s, i, at, shot)
        finally:
            j['log'] = [f"{e['timestamp'][11:19]} {e['severity'][:4]} {e['message']}" for e in self._lines()
                        if e['severity'] != 'Normal' or not re.search(self.cfg.get('hide_log') or r'(?!)', e['message'])][-400:]

    def _tour(self, s, i, at, shot):
        """The Verse test waits at each BenchPicture until we crouch, so a slow capture can't land on the next screen."""
        end = time.time() + s.get('timeout', 300)
        while time.time() < end:
            k = self._until(rf"^BENCH picture |{s['pictures_until']}", 1, at)
            if k is None: continue
            m = re.match(r'BENCH picture (.+)', self.seen[k]['message']); at = k + 1
            if not m: return at
            shot(m[1])
            if any(e['message'].startswith('BENCH carry on') for e in self._lines()[at:]):
                raise Failed(f'step {i}: the game moved on before picture "{m[1]}" was taken')
            self.uefn.press(self._client(), 'LeftControl')
            k = self._until('^BENCH carry on', 30, at)
            if k is None: raise UefnError(f'the game did not carry on after picture "{m[1]}"')
            at = k + 1
        raise Failed(f"step {i}: no line matched \"{s['pictures_until']}\" in {s.get('timeout', 300)} s")
