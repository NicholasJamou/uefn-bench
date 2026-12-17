"""uefn-bench: a shared test bench for UEFN.

  uefn-bench init PROJECT_FOLDER [FOLDER]   write bench.json for a UEFN project (in FOLDER, or here)
  uefn-bench doctor bench.json              check the setup; changes nothing
  uefn-bench serve bench.json               run the bench
  uefn-bench recover bench.json             restore after an interruption with the server stopped
  uefn-bench status                         what it is doing, the queue, and the tests you can pick
  uefn-bench submit check.json              queue a check
  uefn-bench result ID [SECONDS]            a check's result, waiting up to 50 seconds for it
  uefn-bench hold WHY... | release          keep the bench out of UEFN, e.g. before an upload
"""
import json, sys, urllib.error, urllib.request


def ask(name, args):
    from .server import PORT
    body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}
    r = urllib.request.Request(f'http://127.0.0.1:{PORT}/mcp', json.dumps(body).encode(), {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(r, timeout=70) as f: out = json.loads(f.read())['result']
    except urllib.error.URLError: raise SystemExit(f'no bench is running on port {PORT}: start it with  uefn-bench serve bench.json')
    print(out['content'][0]['text'])
    return 1 if out['isError'] else 0


def main(a=None):
    for s in (sys.stdout, sys.stderr): s.reconfigure(encoding='utf-8', errors='replace')
    a = sys.argv[1:] if a is None else a
    do, rest = (a[0] if a else ''), a[1:]
    if do == 'init' and rest:
        from .setup_project import init; init(rest[0], rest[1] if len(rest) > 1 else '.'); code = 0
    elif do == 'doctor' and rest:
        from .setup_project import doctor; code = 0 if doctor(rest[0]) else 1
    elif do == 'serve' and rest:
        from .server import serve; serve(rest[0]); code = 0
    elif do == 'recover' and rest:
        from .server import recover; recover(rest[0]); code = 0
    elif do == 'status': code = ask('bench_status', {})
    elif do == 'submit' and rest:
        with open(rest[0], encoding='utf-8') as f: code = ask('submit_check', json.load(f))
    elif do == 'result' and rest: code = ask('get_result', {'id': rest[0], 'wait_seconds': float(rest[1]) if len(rest) > 1 else 0})
    elif do in ('hold', 'release'): code = ask('hold', {'on': do == 'hold', 'who': 'command line', 'why': ' '.join(rest)})
    else: print(__doc__); code = 0 if do in ('', 'help', '-h', '--help') else 2
    raise SystemExit(code)
