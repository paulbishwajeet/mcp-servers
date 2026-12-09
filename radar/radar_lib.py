"""Shared code for Radar: config, store, fetching, scoring, Telegram, formatting.

No LLM calls anywhere in this file. The model only sees what radar_server.py
hands it (the shortlist) and only acts through radar_server.py's tools.

Layout (defaults; override with RADAR_HOME):
  ~/.hermes/profiles/radar/
    radar-wiki/        git-backed: config.toml, interest-profile.md, sources.toml,
                       reading-list.md, digests/, log.md
    state/             radar.db (SQLite), logs/   (not in git)
    secrets/radar.env  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, OPENROUTER_API_KEY
"""

from __future__ import annotations

import gzip
import hashlib
import html
import ipaddress
import json
import math
import os
import re
import socket
import sqlite3
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

UTC = timezone.utc
TAGS = ["Read", "Skim", "Try in TradeMinder", "Post angle", "CFP", "Hiring signal"]
PILLARS = ["agentic engineering", "platform patterns", "hard problems", "domain modeling",
           "big-company to one-person"]

# ------------------------------------------------------------------ config

DEFAULTS = {
    "paths": {"wiki": "radar-wiki", "state": "state", "secrets_env": "secrets/radar.env",
              "ideas_file": "", "reading_list": "reading-list.md"},
    "collect": {"user_agent": "radar-digest/1.0 (personal feed reader; RSS and public APIs only)",
                "timeout_sec": 20, "max_items_per_feed": 30, "lookback_days": 10,
                "workers": 6, "text_chars": 2000, "stale_after_hours": 2},
    "score": {"shortlist_size": 20, "min_prescore": 3.0, "window_hours_daily": 96,
              "window_days_weekly": 7, "body_factor": 0.5, "positive_cap": 9.0,
              "cross_source_bonus": 2.0, "cross_source_cap": 4.0,
              "community_min_mentions": 2, "community_hn_points": 200,
              "community_penalty": 2.0, "age_penalty_per_48h": 1.0,
              "max_per_source": 3, "title_dup_threshold": 0.75,
              "learn_step_source": 0.5, "learn_step_keyword": 0.25, "learn_cap": 3.0},
    "gate": {"min_new_items": 3, "daily_budget_usd": 0.50},
    "digest": {"max_items_daily": 5, "fulltext_top": 8, "fulltext_chars": 3000,
               "excerpt_chars": 600, "footer_stats": True, "timezone": "America/Los_Angeles",
               "weekly_size": 25, "cfp_days": 30},
    "retention": {"text_days": 30, "log_max_mb": 5},
}


def radar_home() -> Path:
    return Path(os.environ.get("RADAR_HOME", "~/.hermes/profiles/radar")).expanduser()


def _merge(base: dict, over: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Config:
    raw: dict
    home: Path

    def p(self, key: str) -> Path:
        v = self.raw["paths"][key]
        path = Path(v).expanduser()
        return path if path.is_absolute() else self.home / path

    @property
    def wiki(self) -> Path:
        return self.p("wiki")

    @property
    def state(self) -> Path:
        return self.p("state")

    def section(self, name: str) -> dict:
        return self.raw[name]

    @property
    def ideas_file(self) -> Path | None:
        v = self.raw["paths"].get("ideas_file") or ""
        return Path(v).expanduser() if v else None

    @property
    def reading_list(self) -> Path:
        v = Path(self.raw["paths"]["reading_list"]).expanduser()
        return v if v.is_absolute() else self.wiki / v


def load_config() -> Config:
    home = radar_home()
    cfg_path = Path(os.environ.get("RADAR_CONFIG", home / "radar-wiki" / "config.toml")).expanduser()
    raw = {}
    if cfg_path.exists():
        raw = tomllib.loads(cfg_path.read_text())
    return Config(_merge(DEFAULTS, raw), home)


def load_secrets(cfg: Config) -> dict:
    """KEY=VALUE lines from secrets/radar.env, then the process env wins."""
    out: dict[str, str] = {}
    p = cfg.p("secrets_env")
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = re.split(r"\s+#", v, maxsplit=1)[0] if not v.strip().startswith("#") else ""
            out[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "OPENROUTER_API_KEY"):
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


def log(cfg: Config, msg: str) -> None:
    d = cfg.state / "logs"
    d.mkdir(parents=True, exist_ok=True)
    with (d / "radar.log").open("a") as f:
        f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def now_utc() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


# ------------------------------------------------------------------ store

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  canon_hash TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  norm_title TEXT NOT NULL,
  source_id TEXT NOT NULL,
  source_name TEXT NOT NULL,
  source_group TEXT NOT NULL,
  author TEXT,
  published TEXT,
  first_seen TEXT NOT NULL,
  text TEXT,
  hn_points INTEGER DEFAULT 0,
  mentions INTEGER DEFAULT 1,
  mention_sources TEXT DEFAULT '[]',
  extra TEXT DEFAULT '{}',
  prescore REAL DEFAULT 0,
  reasons TEXT DEFAULT '[]',
  keywords TEXT DEFAULT '[]',
  status TEXT DEFAULT 'new',          -- new | judged | delivered | dropped
  judged TEXT,                        -- json from the judge
  delivered_on TEXT,
  feedback INTEGER DEFAULT 0          -- 1 up, -1 down
);
CREATE INDEX IF NOT EXISTS items_seen ON items(first_seen);
CREATE INDEX IF NOT EXISTS items_status ON items(status);
CREATE TABLE IF NOT EXISTS feed_state (
  source_id TEXT PRIMARY KEY, url_used TEXT, etag TEXT, last_modified TEXT,
  last_ok TEXT, last_error TEXT, fail_count INTEGER DEFAULT 0, items_last INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS weights (
  kind TEXT NOT NULL, key TEXT NOT NULL, adj REAL NOT NULL DEFAULT 0, PRIMARY KEY(kind, key)
);
CREATE TABLE IF NOT EXISTS digests (
  id INTEGER PRIMARY KEY, day TEXT NOT NULL, mode TEXT NOT NULL, sent_at TEXT NOT NULL,
  message_id INTEGER, poll_message_id INTEGER, poll_item_ids TEXT, poll_collected INTEGER DEFAULT 0,
  stats TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS digest_items (
  digest_id INTEGER NOT NULL, n INTEGER NOT NULL, item_id INTEGER NOT NULL, PRIMARY KEY(digest_id, n)
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, started TEXT NOT NULL, kind TEXT NOT NULL,
  seen INTEGER DEFAULT 0, new INTEGER DEFAULT 0, dup_url INTEGER DEFAULT 0,
  dup_title INTEGER DEFAULT 0, too_old INTEGER DEFAULT 0, errors TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def db(cfg: Config) -> sqlite3.Connection:
    cfg.state.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.state / "radar.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def kv_get(con, k: str, default=None):
    r = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(r["v"]) if r else default


def kv_set(con, k: str, v) -> None:
    con.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (k, json.dumps(v)))


# ------------------------------------------------------------------ URLs and text

DROP_PARAMS = re.compile(r"^(utm_.*|ref|ref_src|source|fbclid|gclid|mc_cid|mc_eid|s|sk|r|"
                         r"publication_id|post_id|isFreemail|triedRedirect|_hsenc|_hsmi|si)$", re.I)


def canonical_url(url: str) -> str:
    u = urllib.parse.urlsplit(url.strip())
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    path = re.sub(r"/+$", "", u.path) or "/"
    if host == "arxiv.org":
        m = re.match(r"^/(abs|pdf)/([0-9]+\.[0-9]+)(v\d+)?(\.pdf)?$", path)
        if m:
            path = f"/abs/{m.group(2)}"
    q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=False)
         if not DROP_PARAMS.match(k)]
    q.sort()
    port = f":{u.port}" if u.port and u.port not in (80, 443) else ""
    return urllib.parse.urlunsplit(("https", host + port, path, urllib.parse.urlencode(q), ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(canonical_url(url).encode()).hexdigest()[:24]


STOP = set("a an the of to in on for and or with is are be by at from as how why what your you "
           "we our it its this that new vs via into".split())


def norm_title(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return " ".join(w for w in words if w not in STOP)


def title_similarity(a: str, b: str) -> float:
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg",
            "button", "iframe"}
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "pre", "blockquote", "br", "div", "tr", "section",
             "article"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts: list[str] = []
        self.in_article = 0
        self.article_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in ("article", "main"):
            self.in_article += 1
        if tag in self.BLOCK:
            self._add("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in ("article", "main") and self.in_article:
            self.in_article -= 1
        if tag in self.BLOCK:
            self._add("\n")

    def handle_data(self, data):
        if not self.skip:
            self._add(data)

    def _add(self, s):
        self.parts.append(s)
        if self.in_article:
            self.article_parts.append(s)

    def text(self) -> str:
        body = "".join(self.article_parts) if len("".join(self.article_parts)) > 500 else "".join(self.parts)
        body = re.sub(r"[ \t\r\f\v]+", " ", body)
        body = re.sub(r"\n\s*\n+", "\n\n", body)
        return body.strip()


def html_to_text(s: str) -> str:
    if not s:
        return ""
    if "<" not in s:
        return html.unescape(s).strip()
    p = _TextExtractor()
    try:
        p.feed(s)
        p.close()
    except Exception:  # noqa: BLE001 - malformed HTML is normal
        return re.sub(r"<[^>]+>", " ", s)
    return p.text()


CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f​-‏‪-‮⁦-⁩]")


def clean_untrusted(s: str, limit: int) -> str:
    """Text from the web, made safe to show the model: no control or bidi characters,
    no fake markers of ours, capped length."""
    s = CTRL.sub("", s or "")
    s = re.sub(r"</?untrusted[^>]*>", "", s, flags=re.I)
    s = s.strip()
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + " …"


# ------------------------------------------------------------------ HTTP (public internet only)

class BlockedURL(Exception):
    pass


def _check_public(url: str) -> None:
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https"):
        raise BlockedURL(f"scheme not allowed: {u.scheme}")
    host = u.hostname or ""
    if not host or host == "localhost" or host.endswith(".local") or "." not in host:
        raise BlockedURL(f"host not allowed: {host}")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise BlockedURL(f"cannot resolve {host}: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise BlockedURL(f"{host} resolves to a private address")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SafeRedirect)


@dataclass
class Resp:
    status: int
    body: bytes
    headers: dict
    url: str

    def text(self) -> str:
        ct = self.headers.get("content-type", "")
        m = re.search(r"charset=([\w-]+)", ct)
        return self.body.decode(m.group(1) if m else "utf-8", errors="replace")


def http_get(cfg: Config, url: str, etag: str | None = None, last_modified: str | None = None,
             max_bytes: int = 5_000_000, accept: str = "*/*") -> Resp:
    _check_public(url)
    c = cfg.section("collect")
    req = urllib.request.Request(url, headers={
        "User-Agent": c["user_agent"], "Accept": accept, "Accept-Encoding": "gzip, deflate"})
    if etag:
        req.add_header("If-None-Match", etag)
    if last_modified:
        req.add_header("If-Modified-Since", last_modified)
    try:
        with _OPENER.open(req, timeout=c["timeout_sec"]) as r:
            body = r.read(max_bytes + 1)[:max_bytes]
            headers = {k.lower(): v for k, v in r.headers.items()}
            status, final = r.status, r.geturl()
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return Resp(304, b"", {}, url)
        raise
    enc = headers.get("content-encoding", "")
    if enc == "gzip":
        body = gzip.decompress(body)
    elif enc == "deflate":
        body = zlib.decompress(body)
    return Resp(status, body, headers, final)


def discover_feed(cfg: Config, page_url: str) -> str | None:
    """Find an RSS/Atom link on a web page (<link rel="alternate" type="application/rss+xml">)."""
    r = http_get(cfg, page_url, accept="text/html")
    page = r.text()
    for m in re.finditer(r"<link\b[^>]*>", page, re.I):
        tag = m.group(0)
        if re.search(r'rel=["\']?alternate', tag, re.I) and re.search(
                r'type=["\']?application/(rss|atom)\+xml', tag, re.I):
            href = re.search(r'href=["\']([^"\']+)', tag, re.I)
            if href:
                return urllib.parse.urljoin(r.url, html.unescape(href.group(1)))
    for guess in ("feed", "feed.xml", "rss.xml", "atom.xml", "index.xml", "rss", "feed/"):
        url = urllib.parse.urljoin(page_url.rstrip("/") + "/", guess)
        try:
            g = http_get(cfg, url, max_bytes=200_000)
            head = g.body[:500].lower()
            if g.status == 200 and (b"<rss" in head or b"<feed" in head or b"<?xml" in head):
                return g.url
        except Exception:  # noqa: BLE001
            continue
    return None


# ------------------------------------------------------------------ interest profile

TIER_RE = re.compile(r"^##\s+(.+?)\s*\(([+\-−–]?\d+(?:\.\d+)?)\)\s*$")


@dataclass
class Term:
    name: str           # first spelling, used as the key for learned weights
    patterns: list      # compiled regexes (aliases)
    weight: float
    tier: str


def _term_regex(phrase: str) -> re.Pattern:
    words = [re.escape(w) for w in phrase.strip().split()]
    body = r"[\s\-_]+".join(words)
    return re.compile(rf"(?<![\w.]){body}(?![\w])", re.I)


def parse_profile(text: str) -> list[Term]:
    terms: list[Term] = []
    tier, weight = None, 0.0
    for line in text.splitlines():
        m = TIER_RE.match(line.strip())
        if m:
            tier = m.group(1).strip()
            weight = float(m.group(2).replace("−", "-").replace("–", "-"))
            continue
        if line.startswith("## "):
            tier = None
            continue
        if tier and re.match(r"^\s*[-*]\s+\S", line):
            body = re.sub(r"^\s*[-*]\s+", "", line).split("  #")[0].strip()
            aliases = [a.strip() for a in body.split("|") if a.strip()]
            if aliases:
                terms.append(Term(aliases[0], [_term_regex(a) for a in aliases], weight, tier))
    return terms


def load_profile(cfg: Config) -> list[Term]:
    p = cfg.wiki / "interest-profile.md"
    return parse_profile(p.read_text()) if p.exists() else []


# ------------------------------------------------------------------ sources

@dataclass
class Source:
    id: str
    name: str
    group: str
    type: str                 # rss | hn | arxiv | confs_tech | greenhouse | lever
    weight: float
    url: str = ""
    home: str = ""            # page to auto-discover a feed from when url is empty or broken
    enabled: bool = True
    authors: list = field(default_factory=list)   # boost when the author matches
    opts: dict = field(default_factory=dict)


def load_sources(cfg: Config) -> list[Source]:
    p = cfg.wiki / "sources.toml"
    data = tomllib.loads(p.read_text()) if p.exists() else {}
    groups = data.get("groups", {})
    out = []
    for s in data.get("source", []):
        g = s.get("group", "misc")
        known = {"id", "name", "group", "type", "weight", "url", "home", "enabled", "authors"}
        out.append(Source(
            id=s["id"], name=s.get("name", s["id"]), group=g, type=s.get("type", "rss"),
            weight=float(s.get("weight", groups.get(g, {}).get("weight", 1.0))),
            url=s.get("url", ""), home=s.get("home", ""), enabled=s.get("enabled", True),
            authors=s.get("authors", []), opts={k: v for k, v in s.items() if k not in known}))
    return out


# ------------------------------------------------------------------ scoring

def score_item(cfg: Config, item: dict, src_weight: float, terms: list[Term],
               learned: dict, now: datetime | None = None) -> tuple[float, list, list]:
    """Deterministic pre-score. Returns (score, reasons, matched keyword names)."""
    sc = cfg.section("score")
    now = now or now_utc()
    title = item.get("title", "")
    body = item.get("text", "") or ""
    pos, neg, reasons, matched = 0.0, 0.0, [], []
    for t in terms:
        in_title = any(p.search(title) for p in t.patterns)
        in_body = not in_title and any(p.search(body) for p in t.patterns)
        if not (in_title or in_body):
            continue
        w = t.weight if (in_title or t.weight < 0) else t.weight * sc["body_factor"]
        if w >= 0:
            pos += w
        else:
            neg += w
        matched.append(t.name)
        reasons.append(f"{'title' if in_title else 'text'}:{t.name}{w:+g}")
    pos = min(pos, sc["positive_cap"])
    s = pos + neg + src_weight
    reasons.append(f"source{src_weight:+g}")

    mentions = int(item.get("mentions", 1))
    if mentions > 1:
        b = min(sc["cross_source_bonus"] * (mentions - 1), sc["cross_source_cap"])
        s += b
        reasons.append(f"mentions x{mentions}{b:+g}")
    if item.get("source_group") == "community":
        if mentions < sc["community_min_mentions"] and int(item.get("hn_points") or 0) < sc["community_hn_points"]:
            s -= sc["community_penalty"]
            reasons.append(f"uncorroborated-{sc['community_penalty']:g}")
    if item.get("author_match"):
        s += 1
        reasons.append("author+1")

    src_adj = learned.get(("source", item.get("source_id")), 0.0)
    kw_adj = sum(learned.get(("keyword", k), 0.0) for k in matched)
    if src_adj or kw_adj:
        s += src_adj + kw_adj
        reasons.append(f"learned{src_adj + kw_adj:+.2f}")

    pub = parse_iso(item.get("published")) or parse_iso(item.get("first_seen")) or now
    age_h = max(0.0, (now - pub).total_seconds() / 3600)
    if age_h > 24:
        a = sc["age_penalty_per_48h"] * (age_h - 24) / 48
        s -= a
        reasons.append(f"age-{a:.1f}")
    return round(s, 2), reasons, matched


def learned_weights(con) -> dict:
    return {(r["kind"], r["key"]): r["adj"] for r in con.execute("SELECT * FROM weights")}


def bump_weight(cfg: Config, con, kind: str, key: str, delta: float) -> float:
    cap = cfg.section("score")["learn_cap"]
    cur = con.execute("SELECT adj FROM weights WHERE kind=? AND key=?", (kind, key)).fetchone()
    new = max(-cap, min(cap, (cur["adj"] if cur else 0.0) + delta))
    con.execute("INSERT INTO weights(kind,key,adj) VALUES(?,?,?) ON CONFLICT(kind,key) "
                "DO UPDATE SET adj=excluded.adj", (kind, key, new))
    return new


def apply_feedback(cfg: Config, con, item_id: int, verdict: int) -> dict:
    """verdict 1 = up, -1 = down. Adjusts that item's source and keyword weights."""
    row = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return {"success": False, "error": f"no item {item_id}"}
    sc = cfg.section("score")
    prev = row["feedback"] or 0
    if prev == verdict:
        return {"success": True, "changed": False, "title": row["title"]}
    # undo the previous vote first, so changing your mind doesn't double count
    steps = [(-prev, ), (verdict, )] if prev else [(verdict, )]
    kws = json.loads(row["keywords"] or "[]")
    for (v,) in steps:
        bump_weight(cfg, con, "source", row["source_id"], v * sc["learn_step_source"])
        for k in kws:
            bump_weight(cfg, con, "keyword", k, v * sc["learn_step_keyword"])
    con.execute("UPDATE items SET feedback=? WHERE id=?", (verdict, item_id))
    con.commit()
    return {"success": True, "changed": True, "title": row["title"], "source": row["source_name"],
            "keywords": kws}


# ------------------------------------------------------------------ Telegram (send only)

def tg_call(secrets: dict, method: str, payload: dict) -> dict:
    """Bot API call. Send-side only: never getUpdates or setWebhook (the Hermes gateway owns those)."""
    token = secrets.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN missing in secrets/radar.env")
    if method in ("getUpdates", "setWebhook", "deleteWebhook", "setMyCommands", "deleteMyCommands"):
        raise RuntimeError(f"{method} is not allowed: the gateway owns incoming updates")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        data = json.loads(e.read() or b"{}")
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {data.get('description', data)}")
    return data["result"]


def tg_send(secrets: dict, text: str, reply_markup: dict | None = None) -> list[int]:
    """Send HTML text to the one allowed chat, split at 4,000 chars on line breaks.
    reply_markup (e.g. the Open Radar button) goes on the last chunk."""
    chat = secrets.get("TELEGRAM_CHAT_ID")
    if not chat:
        raise RuntimeError("TELEGRAM_CHAT_ID missing in secrets/radar.env")
    ids, chunk = [], ""
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 4000 and chunk:
            ids.append(tg_call(secrets, "sendMessage", {"chat_id": chat, "text": chunk, "parse_mode": "HTML",
                                                        "disable_web_page_preview": True})["message_id"])
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        payload = {"chat_id": chat, "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        ids.append(tg_call(secrets, "sendMessage", payload)["message_id"])
    return ids


def tg_poll(secrets: dict, question: str, options: list[str]) -> int:
    opts = [{"text": o[:100]} for o in options[:10]]
    r = tg_call(secrets, "sendPoll", {"chat_id": secrets["TELEGRAM_CHAT_ID"], "question": question[:300],
                                      "options": opts, "is_anonymous": True,
                                      "allows_multiple_answers": True})
    return r["message_id"]


def tg_stop_poll(secrets: dict, message_id: int) -> dict:
    return tg_call(secrets, "stopPoll", {"chat_id": secrets["TELEGRAM_CHAT_ID"], "message_id": message_id})


# ------------------------------------------------------------------ budget

def spend_today(secrets: dict) -> float | None:
    """Today's spend (USD) on the radar profile's own OpenRouter key, or None if unknown."""
    key = secrets.get("OPENROUTER_API_KEY")
    if not key:
        return None
    req = urllib.request.Request("https://openrouter.ai/api/v1/key",
                                 headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read()).get("data", {})
    except Exception:  # noqa: BLE001
        return None
    v = data.get("usage_daily")
    return float(v) if isinstance(v, (int, float)) else None


# ------------------------------------------------------------------ formatting

def esc(s: str) -> str:
    return html.escape(s or "", quote=True)


def local_day(cfg: Config, dt: datetime | None = None) -> datetime:
    from zoneinfo import ZoneInfo
    return (dt or now_utc()).astimezone(ZoneInfo(cfg.section("digest")["timezone"]))


def day_label(d: datetime) -> str:
    return d.strftime("%a %b ") + str(d.day)


def format_daily(cfg: Config, rows: list[dict], post_angle: str, footer: str = "") -> str:
    d = local_day(cfg)
    out = [f"<b>Radar · {esc(day_label(d))}</b>", ""]
    for n, r in enumerate(rows, 1):
        out.append(f"{n}. <b><a href=\"{esc(r['url'])}\">{esc(r['title'])}</a></b> · "
                   f"{esc(r['source_name'])} · {esc(r['tag'])}")
        out.append(f"Why it matters to you: {esc(r['why'])}")
        out.append("")
    if post_angle:
        out.append(f"<b>Post angle of the day:</b> {esc(post_angle)}")
    if footer:
        out += ["", f"<i>{esc(footer)}</i>"]
    out += ["", "<i>Reply: save 2 · idea 3 · deep 1 · up 2 · down 4 · more/less &lt;topic&gt;</i>"]
    return "\n".join(out).strip()


def format_weekly(cfg: Config, top: list[dict], trend: str, trend_rows: list[dict], cfps: list[dict],
                  try_this: str, post_ideas: list[dict], footer: str = "") -> str:
    d = local_day(cfg)
    out = [f"<b>Radar weekly · week ending {esc(day_label(d))}</b>", "", "<b>The 3 that mattered</b>"]
    for n, r in enumerate(top, 1):
        out.append(f"{n}. <b><a href=\"{esc(r['url'])}\">{esc(r['title'])}</a></b> · {esc(r['source_name'])}")
        out.append(esc(r["why"]))
    out += ["", "<b>Trend forming</b>", esc(trend)]
    if trend_rows:
        out.append("Sources: " + ", ".join(
            f"<a href=\"{esc(r['url'])}\">{esc(r['source_name'])}</a>" for r in trend_rows))
    out += ["", f"<b>CFPs closing in the next {cfg.section('digest')['cfp_days']} days</b>"]
    if cfps:
        for c in cfps:
            out.append(f"• <a href=\"{esc(c['url'])}\">{esc(c['name'])}</a>, closes {esc(c['cfp_end'])}"
                       + (f" ({esc(c['where'])})" if c.get("where") else ""))
    else:
        out.append("None found on the watchlist.")
    out += ["", "<b>Try in TradeMinder</b>", esc(try_this), "", "<b>Post ideas</b>"]
    for p in post_ideas:
        out.append(f"• [{esc(p['pillar'])}] {esc(p['idea'])}")
    if footer:
        out += ["", f"<i>{esc(footer)}</i>"]
    return "\n".join(out).strip()


def to_markdown(html_text: str) -> str:
    s = re.sub(r'<a href="([^"]+)">(.*?)</a>', r"[\2](\1)", html_text)
    s = re.sub(r"</?b>", "**", s)
    s = re.sub(r"</?i>", "_", s)
    return html.unescape(s)


# ------------------------------------------------------------------ files the agent may write

def append_line(cfg: Config, path: Path, text: str) -> None:
    """Writes only inside the wiki or to the configured ideas file."""
    path = path.expanduser().resolve()
    allowed = [cfg.wiki.resolve()]
    if cfg.ideas_file:
        allowed.append(cfg.ideas_file.resolve())
    if not any(path == a or a in path.parents for a in allowed):
        raise PermissionError(f"refusing to write outside the radar wiki: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(text if text.endswith("\n") else text + "\n")


def wiki_log(cfg: Config, msg: str) -> None:
    append_line(cfg, cfg.wiki / "log.md", f"- {datetime.now().strftime('%Y-%m-%d %H:%M')} {msg}")


def math_isfinite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
