"""A stand-in for UEFN's MCP server: builds, sessions, rounds, a save that survives rounds, and tests that react to jumps."""
import base64, json, os, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BURST = 0.12


class FakeUefn:
    def __init__(self, content):
        self.world = '/abc-123/Map.Map'; self.content, self.calls, self.entries = content, [], []
        self.connected, self.client, self.game, self.save = True, True, 'Running', 'dirty from before'
        self.level, self.slow, self.fail, self.picture_delay, self.pushed = {'bay0_controller': '/L.bay0'}, 0, {}, 0, None
        self.jumps, self.round, self.crouch, self.on_press, self.starting, self.status, self.lose, self.live = [], 0, threading.Event(), None, 0, '', 0, ''
        fake = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_POST(self):
                m = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if m['method'] == 'initialize': body = {'result': {}}
                elif 'id' not in m: self.send_response(202); self.send_header('Content-Length', '0'); self.end_headers(); return
                else:
                    a = m['params']['arguments']; body = {'result': fake.answer(a['tool_name'], a['arguments'])}
                b = json.dumps(body).encode(); self.send_response(200); self.send_header('Mcp-Session-Id', 's'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), H); self.url = f'http://127.0.0.1:{self.http.server_port}/mcp'
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def say(self, text, severity='Normal'):
        self.entries.append({'timestamp': time.strftime('%Y-%m-%dT%H:%M:%S'), 'severity': severity, 'message': text})

    def answer(self, name, a):
        if name not in ('GetVerseOutput', 'GetSessionStatus', 'GetGameState', 'ListClients'): self.calls.append((name, a))
        text = lambda v: {'content': [{'type': 'text', 'text': json.dumps({'returnValue': v})}]}
        if self.slow: self.slow -= 1; return {'content': [{'type': 'text', 'text': 'a slow task is running'}], 'isError': True}
        if self.fail.get(name, 0): self.fail[name] -= 1; return text('Failed')
        if name == 'BuildAll':
            out, text_all = [], self.verse()
            if 'CALLS_OLD' in text_all and 'RENAMED_OLD' in text_all: out.append({'severity': 'Error', 'filePath': 'clash.verse', 'span': {'startLine': 0}, 'code': 3506, 'message': 'Unknown identifier Old'})
            for root, _, files in os.walk(self.content):
                for f in files:
                    if f.endswith('.verse') and 'BROKEN' in open(os.path.join(root, f), encoding='utf8').read():
                        out.append({'severity': 'Error', 'filePath': f, 'span': {'startLine': 4}, 'code': 3506, 'message': 'Unknown identifier'})
            return text(out)
        if name == 'execute_python': return text(self.python(a['script']['content']))
        if name == 'GetSessionStatus': return text(self.status or 'Connected' if self.connected else 'Disconnected')
        if name == 'ListClients': return text([{'clientId': 'c1'}] if self.connected and self.client else [])
        if name in ('StartSession', 'PushChanges'):
            self.connected, self.client, self.round = True, True, self.round + 1
            self.game, self.starting = ('Running', 3) if name == 'StartSession' else ('CanStart', 0)   # a new session starts the game itself
            self.pushed, self.live = sorted(self.level), self.verse(); return text('Completed')
        if name == 'StopSession': self.connected = False; return text('Completed')
        if name == 'GetGameState': return text(self.game)
        if name == 'StopGame' and self.starting:
            self.starting -= 1; return {'content': [{'type': 'text', 'text': 'The Stop Game command is not currently available.'}], 'isError': True}
        if name == 'StopGame': self.game = 'CanStart'; self.round += 1; return text('Completed')
        if name == 'StartGame':
            self.game = 'Running'; self.round += 1; self.jumps = []; self.say('game: 8 bays wired')
            if 'bench_listener' in (self.pushed or []): self.say('BENCH ready'); threading.Thread(target=self.listen, args=(self.round,), daemon=True).start()
            return text('Completed')
        if name == 'GetVerseOutput':
            c = a['cursor']; return text({'entries': self.entries[c:], 'nextCursor': len(self.entries), 'bHasMore': False})
        if name == 'ApplyInput':
            k = a['request']['entries'][0]['key']['keyName']
            if k == 'SpaceBar' and self.lose: self.lose -= 1
            elif k == 'SpaceBar': self.jumps.append(time.time())
            if k == 'LeftControl': self.crouch.set()
            if self.on_press: self.on_press(k)
            return text(True)
        if name == 'CaptureGameViewport':
            time.sleep(self.picture_delay); return {'content': [{'type': 'text', 'text': '{}'}, {'type': 'image', 'data': base64.b64encode(b'png').decode()}]}
        raise AssertionError(name)

    def verse(self):
        return '\n'.join(open(os.path.join(r, f), encoding='utf8').read() for r, _, fs in os.walk(self.content) for f in fs if f.endswith('.verse'))

    def python(self, code):
        if 'get_editor_world' in code: return self.world
        want = json.loads(eval(re.search(r'WANT = json.loads\((.*)\)\n', code)[1]))
        actor = lambda l: os.path.join(self.content, '__ExternalActors__', l + '.uasset')
        if 'AddToSceneFromAsset' in code:
            clash = [d['label'] for d in want if d['label'] in self.level]
            missing = [v for d in want for v in d['refs'].values() if v not in self.level]
            if not clash and not missing:
                for d in want: self.level[d['label']] = d; os.makedirs(os.path.dirname(actor('x')), exist_ok=True); open(actor(d['label']), 'w').write('actor')
            return json.dumps({'placed': [] if clash or missing else ['/L.' + d['label'] for d in want], 'clash': clash, 'missing': missing})
        for l, device in list(self.level.items()):
            if not isinstance(device, dict): continue
            if not any(d['owner'] == device['owner'] and d.get('path', '/L.' + l) == '/L.' + l for d in want): continue
            self.level.pop(l, None)
            if os.path.exists(actor(l)): os.remove(actor(l))
        return json.dumps({'left': []})

    def listen(self, mine):
        while self.round == mine:
            time.sleep(0.01)
            if self.jumps and time.time() - self.jumps[-1] > BURST:
                n, self.jumps = len(self.jumps), []; self.say(f'BENCH heard {n}')
                if n == 1: self.save = 'fresh'; self.say('BENCH save reset')
                else: self.say(f'BENCH picked {n - 1}'); threading.Thread(target=self.test, args=(n - 1, mine), daemon=True).start()

    def test(self, n, mine):
        if n == 1:
            self.say(f'TEST save was {self.save}'); self.say(f"TEST hp {103.5 * (1 + ('BOOST_A' in self.live)) * (1 + ('BOOST_B' in self.live))}"); self.say('TEST live: ' + ' '.join(w for w in ('NEW_UI', 'NEW_SIM') if w in self.live)); self.save = 'dirty from test 1'; self.say('TEST end: 2 of 2 passed')
        if n == 2:
            for name in ('hud', 'menu tab'):
                self.crouch.clear(); self.say(f'BENCH picture {name}'); self.crouch.wait(1.5); self.say('BENCH carry on')
            self.say('TEST end: pictures')
