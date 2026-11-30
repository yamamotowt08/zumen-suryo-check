# -*- coding: utf-8 -*-
"""図面・数量計算書 整合チェック（exe 版）。

ブラウザ版と同じ画面（docs/index.html）を、このパソコンの中だけで動く小さなサーバーから
Edge（無ければ Chrome・既定のブラウザ）のアプリ用ウィンドウで開く。照合はブラウザ版と同じ処理で行い、
exe 版だけの役目として DocuWorks 文書の読み込み（DocuWorks の API を使う）を受け持つ。

  ZumenSuryoCheck.exe                 画面を開く
  ZumenSuryoCheck.exe --smoke 結果.txt  動作確認（画面を開かずにサーバーを試して終わる）
"""
import http.server
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from core.version import VERSION

APP_ID = 'zumen-suryo-check'
APP_NAME = '図面・数量計算書 整合チェック'
# 毎回同じ番号で開くと、ブラウザに保存した設定（表記ゆれの辞書）が引き継がれる
PORTS = range(47815, 47825)
NO_PING_LIMIT = 600         # 画面からの合図が途絶えて終わるまで（秒）。計算中や最小化中は合図が遅れる
FIRST_PING_LIMIT = 120      # 起動してから画面が開くのを待つ時間（秒）
BYE_GRACE = 8               # 画面を閉じた合図のあと、再読み込みを待つ時間（秒）


def resource(rel):
    """exe に同梱したファイル（PyInstaller は一時フォルダに展開する）。"""
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


class State:
    def __init__(self, token):
        self.token = token
        self.started = time.time()
        self.last_ping = None
        self.bye_at = None
        self.lock = threading.Lock()

    def ping(self):
        with self.lock:
            self.last_ping = time.time()

    def bye(self):
        with self.lock:
            self.bye_at = time.time()

    def should_exit(self):
        now = time.time()
        with self.lock:
            if self.last_ping is None:
                return now - self.started > FIRST_PING_LIMIT
            if self.bye_at and self.bye_at >= self.last_ping and now - self.bye_at > BYE_GRACE:
                return True
            return now - self.last_ping > NO_PING_LIMIT


def read_docuworks(data, name):
    """DocuWorks 文書（バイト列）→ ページごとのテキストを改ページ（\\f）でつないだ文字列。"""
    from core.xdw import read_xdw_pages
    ext = os.path.splitext(name)[1].lower()
    ext = ext if ext in ('.xdw', '.xbd') else '.xdw'
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'document' + ext)
        with open(path, 'wb') as f:
            f.write(data)
        return '\f'.join(read_xdw_pages(path))


def make_handler(state, page_html):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = 'ZumenSuryoCheck'
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def _send(self, code, body=b'', ctype='text/plain; charset=utf-8', extra=None):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if body and self.command != 'HEAD':
                self.wfile.write(body)

        def _host_ok(self):
            # 別のサイトから名前を偽って呼ばれないように、宛先は 127.0.0.1 / localhost だけ受け付ける
            host = (self.headers.get('Host') or '').rsplit(':', 1)[0]
            return host in ('127.0.0.1', 'localhost')

        def _token_ok(self, query):
            t = self.headers.get('X-ZC-Token') or urllib.parse.parse_qs(query).get('t', [''])[0]
            return secrets.compare_digest(t.encode('utf-8'), state.token.encode('utf-8'))

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, '宛先が違います'.encode('utf-8'))
            u = urllib.parse.urlparse(self.path)
            if u.path in ('/', '/index.html'):
                return self._send(200, page_html, 'text/html; charset=utf-8')
            if u.path == '/api/ping':
                state.ping()
                return self._send(200, json.dumps({'app': APP_ID, 'version': VERSION}).encode('utf-8'), 'application/json')
            if u.path == '/favicon.ico':
                return self._send(204)
            return self._send(404, b'not found')

        do_HEAD = do_GET

        def do_POST(self):
            if not self._host_ok():
                return self._send(403, '宛先が違います'.encode('utf-8'))
            u = urllib.parse.urlparse(self.path)
            n = int(self.headers.get('Content-Length') or 0)
            data = self.rfile.read(n) if n else b''
            if not self._token_ok(u.query):
                return self._send(403, 'この画面からは使えません'.encode('utf-8'))
            if u.path == '/api/bye':
                state.bye()
                return self._send(204)
            if u.path == '/api/xdw':
                name = urllib.parse.unquote(self.headers.get('X-File-Name') or 'document.xdw')
                try:
                    text = read_docuworks(data, name)
                except Exception as e:      # DocuWorks が無い・開けない等は画面にそのまま出す
                    return self._send(500, ('「%s」を読めませんでした：%s' % (name, e)).encode('utf-8'))
                return self._send(200, text.encode('utf-8'))
            return self._send(404, b'not found')

    return Handler


def build_page(token):
    """画面（docs/index.html）に、exe 版であることと合言葉を埋め込む。"""
    with open(resource(os.path.join('docs', 'index.html')), 'rb') as f:
        html = f.read()
    host = json.dumps({'token': token, 'version': VERSION})
    tag = ('<script>window.ZC_HOST = %s;</script>' % host).encode('utf-8')
    i = html.find(b'<script')
    return html[:i] + tag + html[i:] if i >= 0 else tag + html


def existing_instance():
    """既に起動している exe があれば、その URL。"""
    for port in PORTS:
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d/api/ping' % port, timeout=0.5) as r:
                if json.loads(r.read().decode('utf-8')).get('app') == APP_ID:
                    return 'http://127.0.0.1:%d/' % port
        except Exception:
            continue
    return None


class Server(http.server.ThreadingHTTPServer):
    # Windows では SO_REUSEADDR を付けると、ほかのソフトが使っている番号にも重ねて開けてしまう
    allow_reuse_address = sys.platform != 'win32'
    daemon_threads = True


def start_server(state, page_html, ports=PORTS):
    handler = make_handler(state, page_html)
    for port in ports:
        try:
            srv = Server(('127.0.0.1', port), handler)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, 'http://127.0.0.1:%d/' % srv.server_address[1]
    raise OSError('使える番号（ポート）が見つかりません')


def find_browser():
    """アプリ用ウィンドウ（--app）で開けるブラウザ。Edge を優先。"""
    cands = []
    if sys.platform == 'win32':
        for env in ('PROGRAMFILES(X86)', 'PROGRAMFILES', 'LOCALAPPDATA'):
            base = os.environ.get(env)
            if base:
                cands.append(os.path.join(base, 'Microsoft', 'Edge', 'Application', 'msedge.exe'))
        for env in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
            base = os.environ.get(env)
            if base:
                cands.append(os.path.join(base, 'Google', 'Chrome', 'Application', 'chrome.exe'))
    else:
        for name in ('microsoft-edge', 'google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'):
            p = shutil.which(name)
            if p:
                cands.append(p)
    return next((c for c in cands if os.path.isfile(c)), None)


def open_window(url):
    b = find_browser()
    if b:
        try:
            flags = getattr(subprocess, 'DETACHED_PROCESS', 0) if sys.platform == 'win32' else 0
            subprocess.Popen([b, '--app=' + url, '--window-size=1440,960'], close_fds=True, creationflags=flags,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


def message(text):
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x40)
            return
        except Exception:
            pass
    print(text)


def smoke(out_path):
    """画面を開かずに、サーバーの応答を確かめる（GitHub Actions の確認用）。"""
    res = []                        # (合否, 内容)
    state = State(secrets.token_urlsafe(16))
    srv, url = start_server(state, build_page(state.token), ports=range(47900, 47920))
    try:
        page = urllib.request.urlopen(url, timeout=10).read().decode('utf-8')
        res.append((APP_NAME in page and 'window.ZC_HOST' in page, 'page'))
        ping = json.loads(urllib.request.urlopen(url + 'api/ping', timeout=10).read().decode('utf-8'))
        res.append((ping.get('app') == APP_ID and ping.get('version') == VERSION, 'ping %s' % ping))
        req = urllib.request.Request(url + 'api/xdw', data=b'not a docuworks file', method='POST',
                                     headers={'X-ZC-Token': state.token, 'X-File-Name': 'test.xdw'})
        try:
            urllib.request.urlopen(req, timeout=30)
            res.append((False, 'xdw: 壊れたファイルなのに読めた'))
        except urllib.error.HTTPError as e:
            res.append((e.code == 500, 'xdw: %d %s' % (e.code, e.read().decode('utf-8')[:100])))
        req = urllib.request.Request(url + 'api/bye', data=b'', method='POST', headers={'X-ZC-Token': 'wrong'})
        try:
            urllib.request.urlopen(req, timeout=10)
            res.append((False, 'token: 合言葉が違うのに受け付けた'))
        except urllib.error.HTTPError as e:
            res.append((e.code == 403, 'token: %d' % e.code))
    finally:
        srv.shutdown()
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(''.join('%s %s\n' % ('OK' if ok else 'NG', text) for ok, text in res))
    return 0 if all(ok for ok, _ in res) else 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['--smoke']:
        return smoke(argv[1] if len(argv) > 1 else 'smoke.txt')
    no_browser = '--no-browser' in argv
    url = existing_instance()
    if url:                         # 起動済みなら、その画面をもう1枚開くだけ
        if not no_browser:
            open_window(url)
        return 0
    state = State(secrets.token_urlsafe(24))
    try:
        srv, url = start_server(state, build_page(state.token))
    except OSError as e:
        message('起動できませんでした：%s' % e)
        return 1
    if no_browser:
        print(url, flush=True)
    else:
        open_window(url)
    warned = False
    while True:
        time.sleep(2)
        if not state.should_exit():
            continue
        if state.last_ping is None and not warned and not no_browser:
            # 画面が開かない：アドレスを知らせて、もうしばらく待つ（この間もサーバーは動いている）
            warned = True
            message('画面を自動で開けませんでした。ブラウザで次のアドレスを開いてください。\n%s\n\n'
                    '（開けない場合はブラウザ版 https://yamamotowt08.github.io/zumen-suryo-check/ を使ってください）' % url)
            state.started = time.time() + NO_PING_LIMIT - FIRST_PING_LIMIT
            continue
        break
    srv.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
