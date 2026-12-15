# -*- coding: utf-8 -*-
"""本地 Web 服务：路由、会话与静态资源。"""

import json
import os
import secrets
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from resource import store

from . import api, views
from .auth import SESSION_COOKIE

HOST = "127.0.0.1"
PORT = 8765
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SESSIONS = {}


class Request:
    """把一次 HTTP 请求包装成页面层可直接使用的对象。"""

    def __init__(self, handler):
        self.handler = handler
        parsed = urllib.parse.urlparse(handler.path)
        self.path = parsed.path.rstrip("/") or "/"
        self.query = {key: values[0] for key, values in urllib.parse.parse_qs(parsed.query).items()}
        self.body = self._read_body()
        self.sid = None
        for part in (handler.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE and value:
                self.sid = value
        self.session = SESSIONS.get(self.sid) if self.sid else None

    def _read_body(self):
        try:
            length = int(self.handler.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.handler.rfile.read(length)
        ctype = (self.handler.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype:
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}
        if "form-urlencoded" in ctype:
            parsed = urllib.parse.parse_qs(raw.decode("utf-8", "ignore"))
            return {key: values[0] for key, values in parsed.items()}
        return {}

    # ---------------- 会话 ----------------
    @property
    def is_admin(self):
        return bool(self.session)

    def start_session(self, account):
        sid = secrets.token_hex(16)
        SESSIONS[sid] = {"account": account}
        self.sid = sid
        self.session = SESSIONS[sid]
        return sid

    def drop_session(self):
        if self.sid:
            SESSIONS.pop(self.sid, None)
        self.session = None

    # ---------------- 响应 ----------------
    def _send(self, status, payload, content_type="text/html; charset=utf-8", extra=None):
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        handler = self.handler
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            handler.send_header(key, value)
        handler.end_headers()
        if data:
            handler.wfile.write(data)

    def reply_json(self, payload, status=200, extra=None):
        body = json.dumps(payload, ensure_ascii=False)
        self._send(status, body, "application/json; charset=utf-8", extra)

    def reply_html(self, html, status=200):
        self._send(status, html)

    def reply_text(self, text):
        self._send(200, text, "text/plain; charset=utf-8")

    def redirect(self, location, extra=None):
        headers = {"Location": location}
        headers.update(extra or {})
        self.handler.send_response(302)
        for key, value in headers.items():
            self.handler.send_header(key, value)
        self.handler.send_header("Content-Length", "0")
        self.handler.end_headers()

    # ---------------- 流式输出 ----------------
    def start_sse(self):
        handler = self.handler
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "close")
        handler.end_headers()

    def emit(self, payload):
        data = "data: %s\n\n" % json.dumps(payload, ensure_ascii=False)
        self.handler.wfile.write(data.encode("utf-8"))
        self.handler.wfile.flush()

    def finish_sse(self):
        try:
            self.handler.wfile.flush()
        except Exception:
            pass
        self.handler.close_connection = True


class Handler(BaseHTTPRequestHandler):
    server_version = "ShixiLog/1.0"

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        request = Request(self)
        try:
            if request.path.startswith("/static/"):
                return self._serve_static(request)
            if method == "GET":
                return self._get(request)
            return self._post(request)
        except Exception as exc:
            try:
                request.reply_json({"ok": False, "error": "服务异常：%s" % exc}, 500)
            except Exception:
                pass

    def _get(self, request):
        if request.path == "/login":
            return request.reply_html(views.login_page())
        if not request.is_admin:
            if request.path.startswith("/api/"):
                return request.reply_json({"ok": False, "error": "登录状态已失效，请重新登录"}, 401)
            return request.redirect("/login")
        if request.path == "/":
            return request.reply_html(views.main_page(request.session.get("account", "")))
        if request.path == "/logs":
            return request.reply_html(views.logs_page(request.query.get("student", "")))
        if request.path == "/api/students":
            return api.students_list(request)
        if request.path == "/api/logs/text":
            return api.logs_text(request)
        if request.path == "/api/progress":
            return api.progress_info(request)
        return request.reply_json({"ok": False, "error": "接口不存在"}, 404)

    def _post(self, request):
        if request.path == "/api/login":
            return api.login(request)
        if not request.is_admin:
            return request.reply_json({"ok": False, "error": "登录状态已失效，请重新登录"}, 401)
        if request.path == "/api/logout":
            return api.logout(request)
        if request.path == "/api/students":
            return api.students_add(request)
        if request.path == "/api/students/delete":
            return api.students_delete(request)
        if request.path == "/api/fill":
            return api.fill(request)
        return request.reply_json({"ok": False, "error": "接口不存在"}, 404)

    def _serve_static(self, request):
        name = os.path.basename(request.path[len("/static/"):])
        path = os.path.join(STATIC_DIR, name)
        if not name or not os.path.isfile(path):
            return request.reply_text("404 Not Found")
        if name.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        elif name.endswith(".js"):
            ctype = "application/javascript; charset=utf-8"
        else:
            ctype = "application/octet-stream"
        with open(path, "rb") as handle:
            request._send(200, handle.read(), ctype)

    def log_message(self, fmt, *args):
        return


def serve(host=HOST, port=PORT):
    store.ensure_storage()
    server = None
    for offset in range(5):
        try:
            server = ThreadingHTTPServer((host, port + offset), Handler)
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit("端口 %d-%d 均被占用，无法启动" % (port, port + 4))
    server.daemon_threads = True
    print("服务地址：http://%s:%d/" % (host, server.server_address[1]))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务")
    finally:
        server.server_close()
