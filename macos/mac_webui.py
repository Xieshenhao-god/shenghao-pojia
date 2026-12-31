# -*- coding: utf-8 -*-
"""生蚝破甲 macOS · 本地 Web UI 服务（纯标准库，替代 tkinter GUI）

为什么不用 tkinter：macOS 自带 /usr/bin/python3 链接的是系统 Tk 8.5.9，在 macOS 12+
上窗口只有标题、内容全白（已知缺陷）。改为：
  127.0.0.1 随机端口 + 系统默认浏览器 + 复用 Windows 同一份 ui_app.html 前端。

安全：
  - 只绑定 127.0.0.1，随机端口
  - 每次启动生成随机 token，页面请求需带 X-SHX-Token 头（并校验 Host）
  - 只接受本地同源请求，禁止缓存
"""
import collections
import http.server
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mac_engine as E  # noqa: E402
import mac_webapi as W  # noqa: E402

API_METHODS = [
    "get_init_state", "scan_env", "set_last_target", "pick_manual_dir", "clear_manual_dir",
    "open_target_dir", "open_skill_dir", "copy_text", "open_url", "run_pojia",
    "run_pojia_installed", "run_verify", "run_canary_verify", "run_restart", "run_restore",
    "get_dashboard_data", "run_dashboard_eval", "rank_upload", "rank_send_code", "rank_login",
    "run_skill_install", "run_skill_uninstall", "fetch_skills_index", "cancel_skill_download",
    "download_skill_pkg", "check_dsh_update", "run_dsh_download", "run_dsh_inject",
    "restart_workbuddy_deep", "run_codex_max", "run_codex_workspace", "run_audit",
    "detect_guard_async", "toggle_guard", "check_updates", "start_update_download",
    "cancel_update_download",
]


def _log_file():
    d = os.path.expanduser("~/Library/Logs/ShengHaoPojia")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return os.devnull
    return os.path.join(d, "mac-webui.log")


def _load_ui_html():
    p = W._resource("ui_app.html")
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


def _inject_shim(html, token):
    head = "<head>"
    inject = ('<head><meta name="referrer" content="no-referrer"><script>window.__SHX_TOKEN__=%s;</script>'
              '<script src="/__bridge.js?t=%s"></script>' % (json.dumps(token), urllib.parse.quote(token)))
    if head in html:
        return html.replace(head, inject, 1)
    return inject + html


def _bridge_js():
    return r"""
(function () {
  var TOKEN = window.__SHX_TOKEN__ || '';
  var METHODS = __METHODS__;
  function call(method, args) {
    return fetch('/api/' + encodeURIComponent(method), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-SHX-Token': TOKEN },
      body: JSON.stringify(args || [])
    }).then(function (r) {
      if (!r.ok) return r.text().then(function (t) { throw new Error('HTTP ' + r.status + ' ' + t); });
      return r.json();
    });
  }
  var api = {};
  METHODS.forEach(function (m) {
    api[m] = function () { return call(m, Array.prototype.slice.call(arguments)); };
  });
  window.pywebview = { api: api };

  var since = 0;
  function poll() {
    fetch('/events?since=' + since, { headers: { 'X-SHX-Token': TOKEN } })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j && typeof j.last === 'number') since = j.last;
        (j.events || []).forEach(function (ev) {
          try { (0, eval)(ev.js); } catch (e) {}
        });
      })
      .catch(function () {})
      .then(function () { setTimeout(poll, 120); });
  }
  setTimeout(poll, 60);
})();
""".replace("__METHODS__", json.dumps(API_METHODS))


def run_web_ui(no_update_check=False, open_browser=True):
    token = secrets.token_urlsafe(32)
    html = _inject_shim(_load_ui_html(), token)
    bridge = _bridge_js()
    events = []
    ev_lock = threading.Lock()
    log_path = _log_file()

    def emit(js):
        with ev_lock:
            events.append({"id": len(events) + 1, "js": js, "ts": time.time()})

    api = W.MacApi(emit)

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), fmt % args))
            except OSError:
                pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, str):
                data = body.encode("utf-8")
            else:
                data = body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _token_ok(self, query_token=""):
            try:
                host_ok = self.headers.get("Host") == "127.0.0.1:%d" % self.server.server_address[1]
                if not host_ok:
                    return False
                t = self.headers.get("X-SHX-Token") or query_token or ""
                return secrets.compare_digest(str(t), token)
            except Exception:
                return False

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            qtoken = (qs.get("t") or [""])[0]
            if parsed.path == "/":
                if not self._token_ok(qtoken):
                    self._send(403, "forbidden", "text/plain; charset=utf-8")
                    return
                self._send(200, html, "text/html; charset=utf-8")
                return
            if parsed.path == "/__bridge.js":
                if not self._token_ok(qtoken):
                    self._send(403, "forbidden", "text/plain; charset=utf-8")
                    return
                self._send(200, bridge, "application/javascript; charset=utf-8")
                return
            if parsed.path == "/events":
                if not self._token_ok():
                    self._send(403, "{}")
                    return
                try:
                    since = int((qs.get("since") or ["0"])[0])
                except ValueError:
                    since = 0
                with ev_lock:
                    evs = [e for e in events if e["id"] > since][:500]
                    last = events[-1]["id"] if events else 0
                self._send(200, json.dumps({"last": last, "events": evs}, ensure_ascii=False))
                return
            if parsed.path == "/ping":
                self._send(200, '{"ok":true}')
                return
            self._send(404, '{"error":"not found"}')

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self._send(404, '{"error":"not found"}')
                return
            if not self._token_ok():
                self._send(403, '{"error":"forbidden"}')
                return
            try:
                n = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                n = 0
            if n > 1 << 20:
                self._send(413, '{"error":"too large"}')
                return
            try:
                args = json.loads(self.rfile.read(n).decode("utf-8") or "[]")
                if not isinstance(args, list):
                    args = [args]
            except Exception as e:
                self._send(400, json.dumps({"error": "bad json: %s" % e}))
                return
            method = parsed.path[len("/api/"):]
            if method not in API_METHODS or not hasattr(api, method):
                self._send(404, json.dumps({"error": "unknown method: %s" % method}))
                return
            try:
                result = getattr(api, method)(*args)
                self._send(200, json.dumps(result if result is not None else True, ensure_ascii=False))
            except Exception as e:
                try:
                    emit("window.__shx && window.__shx.toast(%s,'err')" % json.dumps("接口异常：%s" % e, ensure_ascii=False))
                except Exception:
                    pass
                self._send(500, json.dumps({"error": str(e)}, ensure_ascii=False))

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = Server(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    url = "http://127.0.0.1:%d/?t=%s" % (port, urllib.parse.quote(token))

    # 启动后台探测：守护状态 + 静默检查更新（事件会缓存，页面轮询即可收到）
    try:
        api.detect_guard_async()
        if not no_update_check:
            api.check_updates(silent=True)
    except Exception:
        pass

    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("%s START v%s url=%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), W.updater.APP_VERSION, url))
    except OSError:
        pass

    if open_browser:
        def _open():
            time.sleep(0.25)
            try:
                if sys.platform == "darwin":
                    subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    print("生蚝破甲 macOS v%s · Web UI 已启动：%s" % (W.updater.APP_VERSION, url), flush=True)
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(run_web_ui())
