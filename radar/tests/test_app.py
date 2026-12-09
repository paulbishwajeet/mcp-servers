"""Mini App: initData login and the API, offline. Run: venv/bin/python -m pytest -q tests"""

import hashlib
import hmac
import json
import threading
import time
import urllib.parse
import urllib.request

import pytest

import app_server as A
import radar_core as C
import radar_lib as L
from test_radar import env  # noqa: F401  (fixture)

TOKEN = "1:x"


def sign(user_id, token=TOKEN, age=0, tamper=False):
    data = {"auth_date": str(int(time.time()) - age), "query_id": "q",
            "user": json.dumps({"id": user_id, "first_name": "N"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if tamper:
        data["user"] = json.dumps({"id": user_id, "first_name": "X"})
    return urllib.parse.urlencode(data)


def test_init_data():
    assert A.check_init_data(sign(42), TOKEN, "42")["id"] == 42
    assert A.check_init_data(sign(42), "2:other", "42") is None
    assert A.check_init_data(sign(7), TOKEN, "42") is None
    assert A.check_init_data(sign(42, age=2 * 86400), TOKEN, "42") is None
    assert A.check_init_data(sign(42, tamper=True), TOKEN, "42") is None
    assert A.check_init_data("", TOKEN, "42") is None


@pytest.fixture()
def server(env):  # noqa: F811
    cfg = L.load_config()
    sl = C.shortlist(cfg, "daily")
    picks = [{"id": i["id"], "current": 4, "useful": 4, "tag": "Read", "why": "a useful line"} for i in sl["items"][:3]]
    assert C.publish(cfg, "daily", picks, post_angle="Agents are tenants too.")["success"]
    srv = A.make_server(0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", env
    srv.shutdown()


def call(base, path, body=None, auth=True):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"X-Telegram-Init-Data": sign(42)} if auth else {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_app_api(server):
    base, env_ = server
    with urllib.request.urlopen(base + "/") as r:
        assert b"Radar" in r.read()
    assert call(base, "/api/today", auth=False)[0] == 401
    code, today = call(base, "/api/today")
    assert code == 200 and len(today["items"]) == 3 and today["digest"]["post_angle"].startswith("Agents")
    first = today["items"][0]
    assert first["n"] == 1 and first["why"] == "a useful line"
    # feedback toggles and is reflected
    assert call(base, "/api/feedback", {"id": first["id"], "verdict": "up"})[1]["success"]
    assert call(base, "/api/today")[1]["items"][0]["feedback"] == 1
    assert call(base, "/api/feedback", {"id": first["id"], "verdict": "clear"})[1]["success"]
    assert call(base, "/api/today")[1]["items"][0]["feedback"] == 0
    # save is idempotent; idea writes the ideas file
    assert call(base, "/api/save", {"id": first["id"]})[1]["success"]
    assert call(base, "/api/save", {"id": first["id"]})[1].get("already")
    assert (env_["home"] / "radar-wiki" / "reading-list.md").read_text().count(first["title"]) == 1
    assert call(base, "/api/idea", {"id": first["id"], "angle": "My angle"})[1]["success"]
    assert "My angle" in env_["ideas"].read_text()
    assert call(base, "/api/today")[1]["items"][0]["saved"] is True
    # week, reader, interests
    code, week = call(base, "/api/week")
    assert code == 200 and all(i["status"] in ("new", "judged") for i in week["items"])
    code, item = call(base, f"/api/item?id={first['id']}")
    assert code == 200 and "<untrusted" in item["item"]["content"]
    code, ints = call(base, "/api/interests")
    assert code == 200 and ints["tiers"][0]["weight"] == 3
    assert call(base, "/api/interest", {"action": "more", "topic": "durable execution"})[1]["success"]
    assert call(base, "/api/feedback", {"id": 999999, "verdict": "up"})[1]["success"] is False


def test_digest_button_and_poll_mode(env, monkeypatch):  # noqa: F811
    cfg = L.load_config()
    cfg.raw.setdefault("app", {})["url"] = "https://mac.example.ts.net:8443/"
    monkeypatch.setattr(L, "load_config", lambda: cfg)
    sl = C.shortlist(cfg, "daily")
    picks = [{"id": i["id"], "current": 4, "useful": 4, "tag": "Read", "why": "a useful line"} for i in sl["items"][:3]]
    r = C.publish(cfg, "daily", picks)
    assert r["success"] and r["poll"] is False
    last = [p for m, p in env["sent"] if m == "sendMessage"][-1]
    assert last["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"].startswith("https://mac.example")
