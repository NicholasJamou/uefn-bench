"""Client for Epic's UEFN MCP server: one persistent session, 'slow task' retries, and the few calls the bench needs."""
import base64, json, threading, time, urllib.error, urllib.request

from . import __version__

SESSION = 'ValkyrieFortniteToolset.SessionToolset'
CAPTURE = 'SceneCaptureToolset.SceneCaptureToolset'


class UefnError(Exception):
    pass


class Uefn:
    def __init__(self, url):
        self.url, self.sid, self.lock = url, None, threading.RLock()

    def _post(self, body, timeout):
        h = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
        if self.sid: h['Mcp-Session-Id'] = self.sid
        with urllib.request.urlopen(urllib.request.Request(self.url, json.dumps(body).encode(), h), timeout=timeout) as r:
            return r.headers.get('Mcp-Session-Id'), r.read().decode('utf-8', 'replace')

    def _connect(self):
        self.sid = None
        self.sid, _ = self._post({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'uefn-bench', 'version': __version__}}}, 20)
        self._post({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, 20)

    def content(self, toolset, name, args=None, timeout=600):
        body = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'call_tool', 'arguments': {
            'toolset_name': toolset, 'tool_name': name, 'arguments': args or {}}}}
        end = time.time() + timeout
        with self.lock:
            while True:
                try:
                    if not self.sid: self._connect()
                    out = self._post(body, timeout)[1]
                except urllib.error.HTTPError as e:          # the editor forgot our session: make a new one, once
                    if e.code not in (400, 404) or getattr(self, '_again', False): raise UefnError(f'UEFN MCP: {e}')
                    self._again, self.sid = True, None
                    continue
                except OSError as e:
                    # Never resend here: the editor may have taken the push or the key press before the line dropped.
                    self.sid = None
                    raise UefnError(f'UEFN is not answering at {self.url} ({e}). Is the editor open?')
                self._again = False
                d = json.loads(out)
                if 'error' in d: raise UefnError(f"{name}: {d['error'].get('message', d['error'])}")
                c = d['result'].get('content', [])
                text = c[0].get('text', '') if c else ''
                if 'slow task' in text and time.time() < end:
                    time.sleep(2); continue
                if d['result'].get('isError'): raise UefnError(f'{name}: {text[:400]}')
                return c

    def call(self, toolset, name, args=None, timeout=600):
        c = self.content(toolset, name, args, timeout)
        try: return json.loads(c[0]['text'])['returnValue']
        except (IndexError, KeyError, ValueError): raise UefnError(f'{name}: unexpected answer {str(c)[:300]}')

    def session(self, name, args=None, timeout=600):
        """A session call, waiting while it says StillRunning."""
        end = time.time() + timeout
        while True:
            r = self.call(SESSION, name, args, timeout)
            if r != 'StillRunning': break
            if time.time() > end: raise UefnError(f'{name} was still running after {timeout} s')
            time.sleep(1)
        if r == 'Failed': raise UefnError(f'{name} failed. Read the UEFN log before trying again.')
        return r

    def build(self):
        d = self.call('SolarisEditor.VerseSourceEditorSubsystem', 'BuildAll')
        return [f"{x['filePath'].split('/')[-1]}:{x['span']['startLine'] + 1} [{x['code']}] {x['message']}"
                for x in d or [] if x['severity'] == 'Error']

    def python(self, code):
        return self.call('editor_toolset.toolsets.python_scripting.PythonScriptingTools', 'execute_python',
                         {'script': {'content': code, 'language': 'Python'}})

    def log(self, cursor=0):
        out = []
        while True:
            d = self.call(SESSION, 'GetVerseOutput', {'maxResults': 500, 'cursor': cursor})
            out += d['entries']; cursor = d['nextCursor'] or cursor
            if not d['bHasMore']: return out, cursor

    def clients(self):
        return [c['clientId'] for c in self.call(SESSION, 'ListClients') or []]

    def press(self, client, key, seconds=0.1, value=1):
        self.content('InputToolset.InputToolset', 'ApplyInput', {'client_id': client, 'request': {
            'entries': [{'key': {'keyName': key}, 'value': {'x': value, 'y': 0, 'z': 0}}], 'durationSeconds': seconds}})

    def picture(self, client, path, size=1280):
        for c in self.content(CAPTURE, 'CaptureGameViewport', {'client_id': client, 'maxResolution': size}):
            if c.get('type') == 'image':
                with open(path, 'wb') as f: f.write(base64.b64decode(c['data']))
                return
        raise UefnError('CaptureGameViewport returned no picture')
