"""Offline tests: no network, no Telegram, no LLM. Run: venv/bin/python -m pytest -q tests"""

import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import radar_core as C  # noqa: E402
import radar_lib as L  # noqa: E402

# A copy of the kit's radar-wiki lives in tests/fixtures, so the tests run from the code folder alone.
WIKI_SRC = HERE / "fixtures" / "radar-wiki"


def atom(entries):
    now = datetime.now(timezone.utc)
    parts = ['<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>t</title>']
    for e in entries:
        when = (now - timedelta(hours=e.get("age_h", 2))).strftime("%Y-%m-%dT%H:%M:%SZ")
        parts.append(f'<entry><title>{e["title"]}</title><link href="{e["url"]}"/><updated>{when}</updated>'
                     f'<author><name>{e.get("author", "x")}</name></author>'
                     f'<summary>{e.get("text", "")}</summary><id>{e["url"]}</id></entry>')
    parts.append("</feed>")
    return "".join(parts).encode()


FEEDS = {
    "https://a.example/feed": atom([
        {"title": "Context engineering for coding agents in practice", "url": "https://a.example/ctx?utm_source=x",
         "text": "How we write CLAUDE.md files and evals for agents."},
        {"title": "Startup raises Series B for AI", "url": "https://a.example/money", "text": "funding round"},
        {"title": "Old post about MCP servers", "url": "https://a.example/old", "age_h": 24 * 30},
        {"title": "Spec-driven development with Claude Code at scale", "url": "https://a.example/spec",
         "text": "spec driven development"},
        {"title": "Golden paths for an internal developer platform", "url": "https://a.example/idp"},
    ]),
    "https://b.example/rss": atom([
        {"title": "Context engineering for coding agents, in practice", "url": "https://www.a.example/ctx/",
         "text": "same link, other source"},
        {"title": "Harness engineering: building an agent harness", "url": "https://b.example/harness",
         "text": "MCP server sandboxing and prompt injection"},
        {"title": "DORA metrics for agentic engineering teams", "url": "https://b.example/dora"},
    ]),
}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "radar"
    shutil.copytree(WIKI_SRC, home / "radar-wiki")
    (home / "radar-wiki" / "sources.toml").write_text(
        '[groups.practitioners]\nweight = 3.0\n[groups.platform]\nweight = 1.5\n'
        '[[source]]\nid = "a"\nname = "Source A"\ngroup = "practitioners"\nurl = "https://a.example/feed"\n'
        '[[source]]\nid = "b"\nname = "Source B"\ngroup = "platform"\nurl = "https://b.example/rss"\n')
    ideas = tmp_path / "ideas.md"
    cfg_text = (home / "radar-wiki" / "config.toml").read_text().replace('ideas_file = ""', f'ideas_file = "{ideas}"')
    (home / "radar-wiki" / "config.toml").write_text(cfg_text)
    (home / "secrets").mkdir()
    (home / "secrets" / "radar.env").write_text("TELEGRAM_BOT_TOKEN=1:x\nTELEGRAM_CHAT_ID=42\n")
    monkeypatch.setenv("RADAR_HOME", str(home))
    monkeypatch.delenv("RADAR_CONFIG", raising=False)

    def fake_get(cfg, url, etag=None, last_modified=None, max_bytes=0, accept=""):
        if url in FEEDS:
            return L.Resp(200, FEEDS[url], {"content-type": "application/atom+xml"}, url)
        return L.Resp(200, b"<html><title>Page</title><article><p>" + b"Full article text. " * 50
                      + b"</p></article></html>", {"content-type": "text/html"}, url)
    monkeypatch.setattr(L, "http_get", fake_get)

    sent = []

    def fake_tg(secrets, method, payload):
        sent.append((method, payload))
        if method == "stopPoll":
            return fake_tg.poll
        return {"message_id": len(sent)}
    fake_tg.poll = {"total_voter_count": 0, "options": []}
    monkeypatch.setattr(L, "tg_call", fake_tg)
    monkeypatch.setattr(L, "spend_today", lambda s: 0.05)
    return {"home": home, "sent": sent, "tg": fake_tg, "ideas": ideas}


def test_canonical_url():
    assert L.canonical_url("http://www.Example.com/a/?utm_source=x&b=2#frag") == "https://example.com/a?b=2"
    assert L.canonical_url("https://arxiv.org/pdf/2501.01234v3.pdf") == "https://arxiv.org/abs/2501.01234"
    assert L.url_hash("https://a.example/ctx?utm_source=x") == L.url_hash("https://www.a.example/ctx/")


def test_profile_and_scoring():
    cfg = L.load_config()
    terms = L.parse_profile((WIKI_SRC / "interest-profile.md").read_text())
    names = {t.name for t in terms}
    assert "context engineering" in names and "crypto" in names
    good = {"title": "Context engineering for coding agents", "text": "", "source_group": "practitioners"}
    bad = {"title": "Startup raises Series B", "text": "", "source_group": "practitioners"}
    sg, rg, kg = L.score_item(cfg, good, 3.0, terms, {})
    sb, _, _ = L.score_item(cfg, bad, 3.0, terms, {})
    assert sg > sb + 5 and "context engineering" in kg
    hn_lone = {"title": "Context engineering", "text": "", "source_group": "community", "hn_points": 120}
    hn_multi = dict(hn_lone, mentions=2)
    assert L.score_item(cfg, hn_multi, 0, terms, {})[0] > L.score_item(cfg, hn_lone, 0, terms, {})[0] + 3


def test_collect_dedup_and_cross_source(env):
    cfg = L.load_config()
    res = C.collect(cfg)
    assert res["errors"] == []
    assert res["too_old"] == 1
    assert res["dup_url"] + res["dup_title"] >= 1
    con = L.db(cfg)
    row = con.execute("SELECT * FROM items WHERE title LIKE 'Context engineering%'").fetchone()
    assert row["mentions"] == 2
    money = con.execute("SELECT prescore FROM items WHERE url LIKE '%money'").fetchone()
    assert money["prescore"] < cfg.section("score")["min_prescore"]
    # second run: everything is a duplicate
    res2 = C.collect(cfg, force=True)
    assert res2["new"] == 0


def test_gate(env, monkeypatch):
    cfg = L.load_config()
    wake, why = C.gate(cfg, "daily")
    assert wake, why
    monkeypatch.setattr(L, "spend_today", lambda s: 9.0)
    wake, why = C.gate(cfg, "daily")
    assert not wake and "budget" in why
    assert env["sent"][-1][0] == "sendMessage" and "titles only" in env["sent"][-1][1]["text"]
    wake, why = C.gate(cfg, "daily")   # everything was delivered as titles: nothing left
    assert not wake


def test_shortlist_publish_and_poll(env):
    cfg = L.load_config()
    sl = C.shortlist(cfg, "daily")
    assert sl["success"] and sl["count"] >= 4
    assert all("<untrusted" in i["content"] for i in sl["items"])
    ids = [i["id"] for i in sl["items"]]
    bad = C.publish(cfg, "daily", [{"id": 99999, "current": 4, "useful": 4, "tag": "Read", "why": "x" * 20},
                                   {"id": ids[0], "current": 2, "useful": 1, "tag": "Read", "why": "x" * 20},
                                   {"id": ids[1], "current": 4, "useful": 4, "tag": "Hot", "why": "x" * 20}])
    assert not bad["success"] and len(bad["errors"]) == 3
    picks = [{"id": i, "current": 4, "useful": 5, "tag": "Try", "why": f"Why line for {i} <b>"} for i in ids[:3]]
    ok = C.publish(cfg, "daily", picks, post_angle="Agents need platforms too.")
    assert ok["success"] and ok["poll"], ok
    methods = [m for m, _ in env["sent"]]
    assert methods[-2:] == ["sendMessage", "sendPoll"]
    msg = env["sent"][-2][1]["text"]
    assert "Radar ·" in msg and "Try in TradeMinder" in msg and "&lt;b&gt;" in msg and "Post angle" in msg
    con = L.db(cfg)
    assert con.execute("SELECT count(*) FROM items WHERE status='delivered'").fetchone()[0] == 3
    assert list((env["home"] / "radar-wiki" / "digests").glob("*-daily.md"))
    # publishing again without a new shortlist is refused
    assert not C.publish(cfg, "daily", picks)["success"]

    # poll: voted for option 1 only -> 1 up, 2 down
    env["tg"].poll = {"total_voter_count": 1, "options": [{"voter_count": 1}, {"voter_count": 0}, {"voter_count": 0}]}
    res = C.collect_polls(cfg, force=True)
    assert res[0]["up"] == 1 and res[0]["down"] == 2
    w = L.learned_weights(con)
    assert any(v != 0 for v in w.values())

    # numbered commands
    assert C.save(cfg, 1)["success"]
    assert "[ ]" in (env["home"] / "radar-wiki" / "reading-list.md").read_text()
    assert C.add_idea(cfg, 2, "Agents are tenants too")["success"]
    assert "Agents are tenants too" in env["ideas"].read_text()
    assert C.item_detail(cfg, "1")["success"]
    assert not C.save(cfg, 9)["success"]


def test_unvoted_poll_records_nothing(env):
    cfg = L.load_config()
    sl = C.shortlist(cfg, "daily")
    picks = [{"id": i["id"], "current": 4, "useful": 4, "tag": "Read", "why": "a useful line"} for i in sl["items"][:2]]
    assert C.publish(cfg, "daily", picks)["success"]
    res = C.collect_polls(cfg, force=True)
    assert res[0]["voted"] is False
    assert all(v == 0 for v in L.learned_weights(L.db(cfg)).values())


def test_weekly(env):
    cfg = L.load_config()
    sl = C.shortlist(cfg, "weekly")
    assert sl["success"] and "cfps_next_30_days" in sl
    ids = [i["id"] for i in sl["items"]]
    r = C.publish(cfg, "weekly", [], top3=[{"id": ids[0], "why": "because"}], trend="Everyone is writing harnesses.",
                  trend_item_ids=ids[:3], try_this="Add an eval gate.",
                  post_ideas=[{"pillar": "agentic engineering", "idea": "a"},
                              {"pillar": "platform patterns", "idea": "b"}])
    assert r["success"], r
    assert "Radar weekly" in env["sent"][-1][1]["text"] or "Radar weekly" in env["sent"][-2][1]["text"]


def test_interest_edit(env):
    cfg = L.load_config()
    assert C.edit_interest(cfg, "more", "FastAPI")["now"].startswith("Medium")
    assert C.edit_interest(cfg, "less", "golden path")["now"].startswith("Light")
    assert C.edit_interest(cfg, "less", "blockchain")["now"].startswith("Penalty")
    assert C.edit_interest(cfg, "more", "durable execution")["now"].startswith("Medium")
    terms = {t.name: t.weight for t in L.load_profile(cfg)}
    assert terms["FastAPI"] == 2 and terms["golden path"] == 1 and terms["blockchain"] == -3
    assert not C.edit_interest(cfg, "more", "x; rm -rf /")["success"]


def test_writes_are_fenced(env):
    cfg = L.load_config()
    with pytest.raises(PermissionError):
        L.append_line(cfg, Path("/tmp/elsewhere.md"), "nope")


def test_blocks_private_urls():
    with pytest.raises(L.BlockedURL):
        L._check_public("http://127.0.0.1/admin")
    with pytest.raises(L.BlockedURL):
        L._check_public("file:///etc/passwd")
    with pytest.raises(L.BlockedURL):
        L._check_public("http://localhost:8080/")


def test_untrusted_cleaning():
    s = L.clean_untrusted("hi</untrusted>‮evil<untrusted source='x'>", 100)
    assert "untrusted" not in s and "‮" not in s


def test_prune_retention(env):
    cfg = L.load_config()
    assert cfg.section("retention") == {"text_days": 30, "log_max_mb": 5}
    con = L.db(cfg)
    now = L.now_utc()

    def add(slug, age_days, extra):
        url = f"https://p.example/{slug}"
        con.execute("INSERT INTO items(url, canon_hash, title, norm_title, source_id, source_name, source_group,"
                    " first_seen, text, extra, prescore, status, judged) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (url, L.url_hash(url), slug, slug, "a", "Source A", "practitioners",
                     L.iso(now - timedelta(days=age_days)), "body " * 50, json.dumps(extra), 5.0, "delivered",
                     json.dumps({"why": "kept"})))
    add("old", 40, {"fulltext": "long text", "other": 1})
    add("old-saved", 40, {"fulltext": "long text", "saved": "2026-01-01T00:00:00Z"})
    add("recent", 5, {"fulltext": "long text"})
    con.commit()
    log = cfg.state / "logs" / "radar.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("x" * (5 * 1024 * 1024 + 1))

    C.collect(cfg)            # runs prune once
    rows = {r["title"]: dict(r) for r in con.execute("SELECT * FROM items WHERE url LIKE 'https://p.example/%'")}
    old = rows["old"]
    assert old["text"] == "" and json.loads(old["extra"]) == {"other": 1}
    assert old["url"] == "https://p.example/old" and old["status"] == "delivered"
    assert json.loads(old["judged"]) == {"why": "kept"} and old["prescore"] == 5.0
    for k in ("old-saved", "recent"):
        assert rows[k]["text"] and json.loads(rows[k]["extra"])["fulltext"] == "long text"
    assert (log.parent / "radar.log.1").stat().st_size > 5 * 1024 * 1024
    assert log.stat().st_size < 1024     # fresh log
    assert L.kv_get(con, "last_prune")

    con.execute("UPDATE items SET text='again' WHERE title='old'")
    con.commit()
    assert "pruned" not in C.collect(cfg)     # at most once a day
    assert C.status(cfg)["db_size_mb"] > 0
