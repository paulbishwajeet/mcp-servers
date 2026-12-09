#!/usr/bin/env python3
"""Radar Mini App server: the screen that opens from the "Open Radar" button in Telegram.

Plain Python (no extra packages), bound to 127.0.0.1 only; Tailscale Funnel gives it the HTTPS
address Telegram needs. No LLM, no Hermes: taps go straight to radar_core, the same code the
radar agent's tools use, so chat and app always agree.

Login: every /api request carries Telegram's signed initData. It's checked with the bot token
(HMAC as Telegram documents), must be under 24 hours old, and must be your user id. A normal
browser gets 401.

Env: RADAR_HOME (default ~/.hermes/profiles/radar), APP_PORT (default 8766).
Secrets come from $RADAR_HOME/secrets/radar.env (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID).

  venv/bin/python app_server.py            serve
"""

import hashlib
import hmac
import json
import os
import sys
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import radar_core as C  # noqa: E402
import radar_lib as L  # noqa: E402

STATIC = HERE / "static"
MAX_AGE = 24 * 3600


def check_init_data(init_data: str, bot_token: str, allowed_user: str, now: float | None = None) -> dict | None:
    """Telegram Mini App initData validation. Returns the user dict, or None if invalid."""
    if not init_data or not bot_token:
        return None
    pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    data = dict(pairs)
    got = data.pop("hash", "")
    if not got:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return None
    try:
        if (now or time.time()) - int(data.get("auth_date", "0")) > MAX_AGE:
            return None
        user = json.loads(data.get("user", "{}"))
    except (ValueError, json.JSONDecodeError):
        return None
    if str(user.get("id")) != str(allowed_user):
        return None
    return user


class Handler(BaseHTTPRequestHandler):
    server_version = "radar-app"

    def log_message(self, fmt, *args):  # quiet: errors go to radar.log
        pass

    # ---------------------------------------------------------------- plumbing
    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' https://telegram.org; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                         "frame-ancestors https://web.telegram.org https://*.telegram.org")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _auth(self) -> bool:
        cfg = self.server.cfg
        secrets = L.load_secrets(cfg)
        user = check_init_data(self.headers.get("X-Telegram-Init-Data", ""), secrets.get("TELEGRAM_BOT_TOKEN", ""),
                               secrets.get("TELEGRAM_CHAT_ID", ""))
        if not user:
            self._json(401, {"success": False, "error": "open Radar from the Telegram button"})
            return False
        return True

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n > 20_000:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return {}

    # ---------------------------------------------------------------- routes
    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/app.js":
            return self._send(200, (STATIC / "app.js").read_bytes(), "text/javascript; charset=utf-8")
        if path == "/health":
            return self._json(200, {"ok": True})
        if not path.startswith("/api/"):
            return self._json(404, {"error": "not found"})
        if not self._auth():
            return
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        cfg = self.server.cfg
        try:
            if path == "/api/today":
                d = q.get("d")
                return self._json(200, C.app_today(cfg, int(d) if d and d.isdigit() else None))
            if path == "/api/week":
                return self._json(200, C.app_week(cfg))
            if path == "/api/item":
                return self._json(200, C.item_detail(cfg, "#" + str(int(q.get("id", "0")))))
            if path == "/api/interests":
                return self._json(200, C.app_interests(cfg))
            if path == "/api/status":
                return self._json(200, C.status(cfg))
        except Exception as e:  # noqa: BLE001
            return self._error(e)
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if not path.startswith("/api/") or not self._auth():
            return None if path.startswith("/api/") else self._json(404, {"error": "not found"})
        b, cfg = self._body(), self.server.cfg
        try:
            if path == "/api/feedback":
                return self._json(200, C.app_feedback(cfg, int(b.get("id", 0)), str(b.get("verdict", ""))))
            if path == "/api/save":
                return self._json(200, C.save_item(cfg, int(b.get("id", 0))))
            if path == "/api/idea":
                return self._json(200, C.idea_item(cfg, int(b.get("id", 0)), str(b.get("angle", ""))))
            if path == "/api/interest":
                return self._json(200, C.edit_interest(cfg, str(b.get("action", "")), str(b.get("topic", ""))))
        except Exception as e:  # noqa: BLE001
            return self._error(e)
        return self._json(404, {"error": "not found"})

    def _error(self, e: Exception):
        L.log(self.server.cfg, f"app error: {type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}")
        return self._json(500, {"success": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


def make_server(port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.cfg = L.load_config()
    return srv


if __name__ == "__main__":
    port = int(os.environ.get("APP_PORT", "8766"))
    srv = make_server(port)
    L.log(srv.cfg, f"app server on 127.0.0.1:{port}")
    print(f"Radar app on http://127.0.0.1:{port}")
    srv.serve_forever()
