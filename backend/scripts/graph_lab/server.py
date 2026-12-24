"""仅监听本机。静态资源白名单，私聊模式使用启动时生成的临时密钥。"""

import json
import secrets
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


class LabServer(ThreadingHTTPServer):
    def __init__(self, lab, port=0):
        self.lab = lab
        self.lock = threading.Lock()
        self.key = secrets.token_urlsafe(32) if lab.local else "demo"
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host
        self.url = self.origin + "/" + ("#" + self.key if lab.local else "")

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(10)
        return sock, addr


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, mime="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            return self._send(404, {})
        name, mime = ASSETS[self.path]
        self._send(200, Path(__file__).with_name(name).read_bytes(), mime)

    def do_POST(self):
        server = self.server
        size = self.headers.get("Content-Length", "")
        if not size.isascii() or not size.isdigit() or len(size) > 4 or not 0 < int(size) <= 8192:
            return self._send(400, {"error": "请求长度不合适"})
        # 先收完受限请求体。Windows 下带未读数据关闭连接可能让客户端收不到 403。
        raw = self.rfile.read(int(size))
        if (self.path != "/api" or self.headers.get("Host") != server.host
                or self.headers.get("Origin") != server.origin
                or self.headers.get_content_type() != "application/json"
                or not secrets.compare_digest(self.headers.get("X-Lab-Key", "").encode(), server.key.encode())):
            return self._send(403, {"error": "会话已失效，请从启动窗口重新打开页面。"})
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("请求格式错误")
            with server.lock:
                result = server.lab.call(data.pop("action"), data)
            self._send(200, result)
        except (KeyError, TypeError, OverflowError, UnicodeError, RecursionError, json.JSONDecodeError):
            self._send(400, {"error": "请求参数无效"})
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except sqlite3.Error:
            self._send(500, {"error": "本次查询失败，请刷新页面重试。"})
