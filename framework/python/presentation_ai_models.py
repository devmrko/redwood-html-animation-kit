"""Read CLI model catalogs without starting a model turn or reading auth files."""
import json
import queue
import subprocess
import threading
import time


class CatalogSession:
    def __init__(self, command, cwd, env, timeout=25):
        self.deadline = time.monotonic() + timeout
        self.messages = queue.Queue()
        self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        total = 0
        try:
            for _ in range(512):
                line = self.process.stdout.readline(1_000_001)
                total += len(line)
                if not line or len(line) > 1_000_000 or total > 2_000_000:break
                try:self.messages.put(json.loads(line))
                except (ValueError, UnicodeError):continue
        finally:self.messages.put(None)

    def send(self, message):
        self.process.stdin.write((json.dumps(message) + '\n').encode())
        self.process.stdin.flush()

    def receive(self, matches):
        while True:
            try:message = self.messages.get(timeout=max(.001, self.deadline - time.monotonic()))
            except queue.Empty:raise RuntimeError('모델 목록 조회 시간이 초과됐습니다. CLI 로그인·네트워크를 확인하고 다시 조회해 주세요.') from None
            if message is None:raise RuntimeError('모델 목록을 읽지 못했습니다. CLI 버전·로그인을 확인하거나 모델명을 직접 입력해 주세요.')
            if isinstance(message, dict) and matches(message):return message
            if time.monotonic() >= self.deadline:raise RuntimeError('모델 목록 조회 시간이 초과됐습니다. 다시 조회해 주세요.')

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=2)
        self.reader.join(timeout=1)
        for stream in (self.process.stdin, self.process.stdout):stream.close()


def normalize_models(rows, tool):
    if not isinstance(rows, list):raise RuntimeError('CLI 모델 목록 형식을 확인해 주세요. CLI를 업데이트하거나 직접 입력해 주세요.')
    models = {}
    for row in rows:
        if not isinstance(row, dict) or row.get('hidden'):continue
        model = (row.get('model') or row.get('id')) if tool == 'codex' else row.get('value')
        if not isinstance(model, str) or not model or len(model) > 200 or model.startswith('-') or any(ord(c)<32 for c in model):continue
        label = row.get('displayName') or row.get('display_name') or model
        if not isinstance(label, str):label = model
        models.setdefault(model, {'id':model, 'label':label[:200], 'isDefault':row.get('isDefault') is True})
    return list(models.values())


def read_cli_models(tool, executable, cwd, env, *, timeout=25):
    if tool == 'codex':
        # exec-only isolation flags are not accepted by app-server. No thread or
        # turn is created; select the same built-in provider used by isolated exec.
        command = [executable, 'app-server', '--listen', 'stdio://', '-c', 'model_provider="openai"']
    else:
        command = [executable, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
                   '--tools', '', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
                   '--setting-sources', '', '--no-session-persistence']
    session = CatalogSession(command, cwd, env, timeout)
    try:
        if tool == 'codex':
            session.send({'id':1, 'method':'initialize', 'params':{'clientInfo':{'name':'redwood_model_picker','version':'1.0'}}})
            response = session.receive(lambda m:m.get('id') == 1)
            if 'error' in response:raise RuntimeError('Codex 모델 조회를 초기화하지 못했습니다. CLI를 업데이트하고 다시 조회해 주세요.')
            session.send({'method':'initialized'})
            models = [];cursor = None;seen = set()
            for page in range(20):
                params = {'limit':100, 'includeHidden':False}
                if cursor:params['cursor'] = cursor
                request_id = page + 2
                session.send({'id':request_id,'method':'model/list','params':params})
                response = session.receive(lambda m:m.get('id') == request_id)
                result = response.get('result')
                if not isinstance(result, dict):raise RuntimeError('Codex 모델 목록 조회에 실패했습니다. CLI 로그인·버전을 확인하거나 직접 입력해 주세요.')
                models.extend(normalize_models(result.get('data'), tool))
                cursor = result.get('nextCursor')
                if not cursor:break
                if not isinstance(cursor, str) or len(cursor)>2000 or cursor in seen or page==19:raise RuntimeError('Codex 모델 목록 페이지를 확인하지 못했습니다. 다시 조회해 주세요.')
                seen.add(cursor)
        else:
            session.send({'type':'control_request','request_id':'models','request':{'subtype':'initialize'}})
            message = session.receive(lambda m:m.get('type')=='control_response' and isinstance(m.get('response'),dict) and m['response'].get('request_id')=='models')
            response = message['response']
            if response.get('subtype') != 'success':raise RuntimeError('Claude 모델 목록 조회에 실패했습니다. CLI 로그인·버전을 확인하거나 직접 입력해 주세요.')
            payload = response.get('response')
            models = normalize_models(payload.get('models') if isinstance(payload,dict) else None, tool)
        unique = {}
        for model in models:unique.setdefault(model['id'], model)
        return {'tool':tool, 'models':list(unique.values()), 'source':'cli'}
    finally:session.close()
