"""The bench as a local MCP server that every agent session on this PC can share."""
import hashlib, json, os, tempfile, threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from . import bench as bench_module
from .uefn import Uefn, UefnError
from .project import Project
from . import __version__

PORT = int(os.environ.get('UEFN_BENCH_PORT', 8010))
STR, NUM = {'type': 'string'}, {'type': 'number'}
STEPS = ' '.join(bench_module.__doc__.split('Steps run in order:')[1].split())
TOOLS = [
    {'name': 'submit_check', 'description': "Queue a check to run in the live UEFN game. It shares a push with other agents' checks and starts "
     'after calling the project save reset. Only the Verse in your branch is applied; left_out in the result says what was not. Read bench_status first for the tests you can pick. Steps, in order: ' + STEPS,
     'inputSchema': {'type': 'object', 'required': ['name', 'steps'], 'properties': {
         'name': STR, 'agent': {**STR, 'description': 'who is asking, e.g. ui'},
         'branch': {'anyOf': [STR, {'type': 'array', 'items': STR}], 'description': 'your git branch, committed; or a list to test together. Leave out to test the project as it is.'},
         'steps': {'type': 'array', 'items': {'type': 'object'}}}}},
    {'name': 'get_result', 'description': "A check's state (queued, running, passed, failed, error), why, log lines and picture paths. "
     'Pass wait_seconds (up to 50) to wait for it instead of asking again and again.',
     'inputSchema': {'type': 'object', 'required': ['id'], 'properties': {'id': STR, 'wait_seconds': NUM}}},
    {'name': 'bench_status', 'description': 'What the bench is doing, what it is waiting for, the queue, and the tests this project offers.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hold', 'description': 'Keep the bench out of UEFN because a person is playing or about to upload, or let it carry on. It finishes '
     'the check it is on, then takes all test code out of the project: before an upload, wait until bench_status says test_parts_in_project '
     'is false. Release a hold a person asked for only when that person says so.',
     'inputSchema': {'type': 'object', 'required': ['on'], 'properties': {'on': {'type': 'boolean'}, 'who': STR, 'why': STR}}},
]


def call(b, name, a):
    if name == 'submit_check': return b.submit(a)
    if name == 'get_result': return b.result(a.get('id', ''), a.get('wait_seconds', 0))
    if name == 'bench_status': return b.status()
    if name == 'hold': return b.set_hold(bool(a.get('on')), a.get('who', ''), a.get('why', ''))
    raise KeyError(name)


def handler(b):
    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_): pass

        def reply(self, code, body=None):
            data = b'' if body is None else json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)

        def do_GET(self): self.reply(405)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            local = ('127.0.0.1', 'localhost')              # a web page must not be able to drive the bench
            origin = self.headers.get('Origin')
            if urlparse('//' + self.headers.get('Host', '')).hostname not in local or origin and urlparse(origin).hostname not in local:
                return self.reply(403)
            try: m = json.loads(raw); method, p = m['method'], m.get('params') or {}
            except (ValueError, KeyError, TypeError, AttributeError): return self.reply(400)
            if 'id' not in m: return self.reply(202)
            if method == 'initialize':
                r = {'protocolVersion': p.get('protocolVersion', '2025-06-18'), 'capabilities': {'tools': {}},
                     'serverInfo': {'name': 'uefn-bench', 'version': __version__}}
            elif method == 'tools/list': r = {'tools': TOOLS}
            elif method == 'ping': r = {}
            elif method == 'tools/call':
                try: out, bad = call(b, p.get('name'), p.get('arguments') or {}), False
                except Exception as e: out, bad = {'error': f'{type(e).__name__}: {e}'}, True
                r = {'content': [{'type': 'text', 'text': json.dumps(out, indent=1)}], 'isError': bad}
            else:
                return self.reply(200, {'jsonrpc': '2.0', 'id': m['id'], 'error': {'code': -32601, 'message': f'no method {method}'}})
            self.reply(200, {'jsonrpc': '2.0', 'id': m['id'], 'result': r})
    return H


class Server(ThreadingHTTPServer):
    allow_reuse_address = False                             # on Windows, reuse would let a second bench share the port


def load(path):
    """The project file. Paths in it are relative to it, and may use %VARIABLES%."""
    with open(path, encoding='utf-8') as f: cfg = json.load(f)
    here = os.path.dirname(os.path.abspath(path))
    full = lambda p: os.path.normpath(os.path.join(here, os.path.expandvars(p)))
    for k in ('content_dir', 'devices_file', 'repo'):
        if cfg.get(k): cfg[k] = full(cfg[k])
    cfg['verse_files'] = [full(p) for p in cfg.get('verse_files', [])]
    if not os.path.isdir(cfg['content_dir']): raise SystemExit(f"no folder {cfg['content_dir']}")
    return cfg


@contextmanager
def project_lock(folder):
    """One process per canonical directory, across ports. The OS releases on exit."""
    key = os.path.normcase(os.path.realpath(folder))
    root = os.path.join(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir(), 'uefn-bench', 'locks')
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, hashlib.sha256(os.fsencode(key)).hexdigest() + '.lock')
    with open(path, 'a+b') as f:
        try:
            if os.name == 'nt':
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise SystemExit(f'Another bench already holds {folder}: {e}') from e
        yield


@contextmanager
def exclusive(path):
    cfg = load(path)
    state = os.path.expandvars(cfg.get('state_dir') or os.path.join('%LOCALAPPDATA%', 'uefn-bench', cfg['name']))
    with project_lock(cfg['content_dir']), project_lock(state):
        yield cfg, state, Uefn(cfg.get('uefn_mcp', 'http://127.0.0.1:8000/mcp'))


def recover(path):
    """Only undo project changes. Never start a session, run jobs or push."""
    with exclusive(path) as (cfg, state, uefn):
        project = Project(cfg, state)
        if not project.installed:
            print('No recorded installation to recover.')
            return
        try:
            project.must_be_open(uefn)
            diff = project.remove(uefn)
        except (OSError, ValueError, UefnError) as e:
            raise SystemExit(f'Recovery stopped. Keep {state} and check your backup. {e}') from e
        if project.installed:
            raise SystemExit(f'Preserved edits in {diff}. Save them separately, restore originals from {state} and retry.')
        print('Project restored.' if not diff else f'Bench removed. Review changed files before uploading: {diff}')


def serve(path, port=PORT):
    with exclusive(path) as (cfg, state, uefn), Server(('127.0.0.1', port), None) as http:
        b = bench_module.Bench(cfg, state, uefn)
        http.RequestHandlerClass = handler(b)
        stop = threading.Event()
        worker = threading.Thread(target=b.run_forever, args=(stop,), daemon=True)
        worker.start()
        print(f"uefn-bench for {cfg['name']} at http://127.0.0.1:{port}/mcp, results in {state}", flush=True)
        try: http.serve_forever()
        except KeyboardInterrupt: pass
        finally:
            stop.set()
            with b.lock: b.lock.notify_all()
            worker.join()
