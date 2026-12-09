"""Daily practice challenge: a short list of songs to practise and rate.

challenge_build picks them (deterministic per day: the same date always gives
the same picks for the same data):
- Catalog: unrated songs first, then songs rated 1-5, never retired. Songs
  challenged in the last 14 days or sung at an event in the last 30 days go
  last. Eras are mixed, at most 2 songs per singer. If that pool runs short, the
  lowest-rated ready songs (6-7) fill in, marked "refresh".
- YouTube: 3 seeds drawn at random, weighted, from songs Neel likes (like
  links) or rated 8-10, not seeds of the last 7 days. Their YouTube Mixes
  (24 h cache) give songs outside the catalog, ranked by how many seeds' mixes
  they're in, mix position and like links. Songs challenged before, 👎'd songs,
  jukeboxes and songs with no karaoke track are dropped. Each pick remembers
  the seed that suggested it ("because you like X").

The result is challenges/<date>.json in the wiki (git-tracked: the nightly sync
backs it up). challenge_send sends it to the chat once a day with a web_app
button; a launchd job (com.bishpaul.karaoke-challenge) runs it at the set time.
Settings live in STATE_ROOT/challenge.json.
"""

import hashlib
import json
import os
import plistlib
import random
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import appstart
import cache
import catalog
import events
import feedback
import locks
import suggest
import tg
import versions
import youtube
from common import app_url, fail, log, ok, state_root

ROOT = Path(__file__).resolve().parent
DIR = "challenges"
LABEL = "com.bishpaul.karaoke-challenge"
APP_LABEL = "com.bishpaul.karaoke-app"
DEFAULTS = {"paused": False, "catalog_count": 5, "youtube_count": 5, "time": "09:00"}
MAX_COUNT = 15
RECENT_CHALLENGE_DAYS = 14
RECENT_EVENT_DAYS = 30
SEED_COUNT = 3
SEED_COOLDOWN_DAYS = 7
MAX_PER_SINGER = 2
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Never written into a plist: the job reads these from the profile's .env.
SECRET_KEYS = {"TELEGRAM_BOT_TOKEN", "ANTHROPIC_API_KEY", "GENIUS_ACCESS_TOKEN", "OPENROUTER_API_KEY"}
_lock = locks.LOCK


# --- settings ---------------------------------------------------------------------------------

def _settings_path() -> Path:
    return state_root() / "challenge.json"


def load_settings() -> dict:
    try:
        data = json.loads(_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return DEFAULTS | {k: v for k, v in data.items()}


def _save_settings(s: dict) -> None:
    _settings_path().parent.mkdir(parents=True, exist_ok=True)
    catalog.atomic_write(_settings_path(), json.dumps(s, ensure_ascii=False, indent=1))


# --- challenge files ----------------------------------------------------------------------------

def _path(day: str) -> Path:
    if not DATE_RE.match(day or ""):
        raise ValueError("date must be YYYY-MM-DD")
    return catalog.wiki_path(f"{DIR}/{day}.json")


def load(day: str) -> dict | None:
    try:
        return json.loads(_path(day).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dates() -> list[str]:
    """Days with a challenge, newest first."""
    d = catalog.wiki_path(DIR)
    if not d.is_dir():
        return []
    return sorted((p.stem for p in d.glob("*.json") if DATE_RE.match(p.stem)), reverse=True)


def _history(before: str) -> list[dict]:
    return [c for c in (load(d) for d in dates() if d < before) if c]


def _norm(t: str) -> str:
    return suggest._norm(t)


# --- picking: catalog ------------------------------------------------------------------------------

def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _singers(row: dict) -> list[str]:
    return [s.strip().lower() for s in row["singers"].split(";") if s.strip()]


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def catalog_picks(day: str, count: int, songs: list[dict], history: list[dict]) -> list[dict]:
    recent_ch = {p["song_key"] for c in history if _days(c["date"], day) <= RECENT_CHALLENGE_DAYS
                 for p in c["picks"]}
    recent_ev = set()
    for p in events.past_performances():
        if p["date"] <= day and _days(p["date"], day) <= RECENT_EVENT_DAYS:
            recent_ev |= p["keys"]
    live = [r for r in songs if r["status"] != "retired"]

    def rating(r):
        return int(r["my_rating"]) if r["my_rating"].isdigit() else None

    # Ties (many songs share singalong 5) are broken by a shuffle fixed per day,
    # not alphabetically, so the challenges don't always start at "A".
    def tie(r):
        return hashlib.sha1(f"{day}|{r['song_id']}".encode()).hexdigest()

    unrated = sorted((r for r in live if rating(r) is None),
                     key=lambda r: (-_num(r["singalong"]), -_num(r["crowd_score"]), tie(r)))
    low = sorted((r for r in live if rating(r) is not None and rating(r) <= 5),
                 key=lambda r: (rating(r), r["rated_on"] or "0000", tie(r)))
    pool = unrated + low
    stale = lambda r: r["song_id"] in recent_ch or r["song_id"] in recent_ev  # noqa: E731
    ordered = [r for r in pool if not stale(r)] + [r for r in pool if stale(r)]

    picks, per_singer, eras, fams = [], {}, set(), set()

    def take(r, why, refresh=False):
        for s in _singers(r):
            per_singer[s] = per_singer.get(s, 0) + 1
        eras.add(r["era"])
        fams.add(versions.family_key(r))
        picks.append({"song_key": r["song_id"], "title": versions.display_title(r), "film": r["film"], "section": "catalog",
                      "reason": why, "refresh": refresh, "seed_key": "", "seed_title": "",
                      "karaoke_url": r["karaoke_url"], "original_url": ""})

    def ok_singer(r):  # ... and one version of a song per challenge
        return all(per_singer.get(s, 0) < MAX_PER_SINGER for s in _singers(r)) \
            and versions.family_key(r) not in fams

    def reason(r):
        if rating(r) is None:
            bits = ["unrated"]
            if r["singalong"]:
                bits.append(f"singalong {r['singalong']}")
            if r["crowd_score"]:
                bits.append(f"crowd {_num(r['crowd_score']):g}")
        else:
            bits = [f"⭐{r['my_rating']}, needs practice"]
            if r["rated_on"]:
                bits.append(f"rated {r['rated_on']}")
        if stale(r):
            bits.append("recently challenged or sung")
        return " · ".join(bits)

    taken = set()
    # Pass 1: a new era each time (fresh songs only); pass 2: any era; pass 3: stale ones.
    for passes in (("fresh", True), ("fresh", False), ("stale", False)):
        kind, new_era = passes
        for r in ordered:
            if len(picks) >= count:
                break
            if r["song_id"] in taken or (kind == "fresh") == stale(r) or not ok_singer(r):
                continue
            if new_era and r["era"] in eras:
                continue
            take(r, reason(r))
            taken.add(r["song_id"])
    if len(picks) < count:  # short pool: refresh the lowest-rated ready songs (6-7)
        refresh = sorted((r for r in live if r["status"] == "ready" and rating(r) in (6, 7)
                          and r["song_id"] not in taken),
                         key=lambda r: (rating(r), r["rated_on"] or "0000", r["title"].lower()))
        for r in refresh:
            if len(picks) >= count:
                break
            if ok_singer(r):
                take(r, f"refresh · ⭐{r['my_rating']}", refresh=True)
                taken.add(r["song_id"])
    return picks


# --- picking: YouTube ------------------------------------------------------------------------------

def liked_keys(rows: list[dict]) -> dict[str, str]:
    """Songs Neel likes through like links (either end of a liked pair): key -> title."""
    latest = {}
    for r in rows:
        if r["verdict"] in ("like", "unlike", "up"):
            pair = (r["reference_key"], r["song_key"])
            if pair not in latest or r["logged_at"] >= latest[pair]["logged_at"]:
                latest[pair] = r
    out = {}
    for r in latest.values():
        if r["verdict"] in feedback.LIKE_VERDICTS:
            for key, title in ((r["reference_key"], r["reference_title"]), (r["song_key"], r["song_title"])):
                if key.startswith("yt:") or catalog.SONG_ID_RE.match(key):
                    out.setdefault(key, title)
    return out


def pick_seeds(day: str, songs: list[dict], rows: list[dict], history: list[dict], n: int = SEED_COUNT) -> list[dict]:
    """Weighted random (fixed per day): rating 10 > 9 > 8, plus likes."""
    by_id = {r["song_id"]: r for r in songs}
    weights: dict[str, float] = {}
    titles: dict[str, str] = {}
    for r in songs:
        if r["status"] != "retired" and r["my_rating"].isdigit() and int(r["my_rating"]) >= 8:
            weights[r["song_id"]] = weights.get(r["song_id"], 0) + {10: 3, 9: 2.5, 8: 2}[int(r["my_rating"])]
            titles[r["song_id"]] = r["title"]
    for key, title in liked_keys(rows).items():
        if key in by_id and by_id[key]["status"] == "retired":
            continue
        weights[key] = weights.get(key, 0) + 1.5
        titles.setdefault(key, by_id[key]["title"] if key in by_id else title)
    used = {s for c in history if _days(c["date"], day) <= SEED_COOLDOWN_DAYS
            for s in (c.get("settings") or {}).get("seeds", [])}
    cands = sorted(k for k in weights if k not in used) or sorted(weights)
    rng = random.Random(f"challenge-{day}")
    seeds = []
    while cands and len(seeds) < n:
        k = rng.choices(cands, weights=[weights[c] for c in cands])[0]
        cands.remove(k)
        row = by_id.get(k)
        seeds.append({"key": k, "title": row["title"] if row else titles.get(k) or k, "row": row})
    return seeds


def _mix_for(seed: dict) -> dict:
    ref = {"key": seed["key"], "title": seed["title"], "row": seed["row"]}
    url = youtube.watch_url(seed["key"][3:]) if seed["key"].startswith("yt:") else ""
    try:
        return suggest.fetch_mix(ref, url) or {}
    except Exception as e:  # one seed failing mustn't stop the challenge
        log(f"[challenge] mix for {seed['title']!r}: {e!r}")
        return {}


def youtube_picks(day: str, count: int, songs: list[dict], rows: list[dict], history: list[dict],
                  seeds: list[dict]) -> list[dict]:
    W, _ = suggest.load_weights()
    cat_titles = {_norm(r["title"]) for r in songs}
    # Karaoke tracks the catalog already uses: a pick resolving to one is either
    # in the catalog already or a wrong fuzzy match ("Do Pal" -> "Pal"); skip it.
    cat_tracks = {youtube.video_id_from_url(u) for r in songs
                  for u in [r["karaoke_url"]] + r["karaoke_alt_urls"].split(";") if u} - {""}
    before_keys = {p["song_key"] for c in history for p in c["picks"]}
    before_titles = {_norm(p["title"]) for c in history for p in c["picks"]}
    downs = {k for r in rows if r["verdict"] == "down" for k in (r["song_key"], r["reference_key"])}
    cands: dict[str, dict] = {}
    for i, seed in enumerate(seeds):
        mix = _mix_for(seed)
        for e in mix.get("entries") or [] if mix.get("success") else []:
            if e["in_catalog"] or e["kind"] in ("jukebox", "other") or not e.get("videos"):
                continue
            vid = youtube.video_id_from_url(e["videos"][0]["url"])
            key = f"yt:{vid}"
            title = e["song_title"].strip(' "\'“”‘’')
            if not vid or _norm(title) in cat_titles or key in before_keys or _norm(title) in before_titles \
                    or key in downs:
                continue
            c = cands.setdefault(key, {"key": key, "title": title, "film": e.get("film", ""), "seeds": [],
                                       "rank": e["rank"], "original": e["videos"][0]["url"],
                                       "karaoke": suggest._karaoke_video(e)})
            if seed["key"] not in [s["key"] for s in c["seeds"]]:
                c["seeds"].append(seed)
            if e["rank"] < c["rank"]:
                c["rank"] = e["rank"]
            c["karaoke"] = c["karaoke"] or suggest._karaoke_video(e)
    mp = W["mix_position"]

    def score(c):
        pos = mp["top5"] if c["rank"] <= 5 else mp["top15"] if c["rank"] <= 15 else mp["top40"] if c["rank"] <= 40 else 0
        link, _, _ = feedback.link_score([s["key"] for s in c["seeds"]], c["key"], rows, W)
        return 10 * (len(c["seeds"]) - 1) + pos + link

    ranked = sorted(cands.values(), key=lambda c: (-score(c), c["rank"], c["title"].lower()))
    picks, seen_titles = [], set()
    i = 0
    while len(picks) < count and i < len(ranked):
        batch = [c for c in ranked[i:i + max(count * 2, 6)] if _norm(c["title"]) not in seen_titles]
        i += max(count * 2, 6)
        need = [c for c in batch if not c["karaoke"]]
        for c, track in zip(need, cache.karaoke_many([(c["title"], c["film"]) for c in need])):
            c["karaoke"] = track["url"] if track else ""
        for c in batch:
            if len(picks) >= count:
                break
            if not c["karaoke"] or _norm(c["title"]) in seen_titles:
                continue  # no karaoke track found: skip
            if youtube.video_id_from_url(c["karaoke"]) in cat_tracks:
                continue
            seen_titles.add(_norm(c["title"]))
            seed = c["seeds"][0]
            more = f" (+{len(c['seeds']) - 1} more)" if len(c["seeds"]) > 1 else ""
            picks.append({"song_key": c["key"], "title": c["title"], "film": c["film"], "section": "youtube",
                          "reason": f"because you like {seed['title']}{more} · mix #{c['rank']}",
                          "refresh": False, "seed_key": seed["key"], "seed_title": seed["title"],
                          "karaoke_url": c["karaoke"], "original_url": c["original"]})
    return picks


# --- build -----------------------------------------------------------------------------------------

def _today() -> str:
    return date.today().isoformat()


def challenge_build(day: str = "", force: bool = False) -> dict:
    day = (day or "").strip() or _today()
    if not DATE_RE.match(day):
        return fail("invalid_input", "date must be YYYY-MM-DD.")
    existing = load(day)
    if existing and not force:
        return ok(built=False, challenge=existing)
    s = load_settings()
    songs = catalog.load_songs()
    rows = feedback.load_relations()
    history = _history(day)
    cat = catalog_picks(day, int(s["catalog_count"]), songs, history)
    seeds = pick_seeds(day, songs, rows, history) if int(s["youtube_count"]) else []
    yt = youtube_picks(day, int(s["youtube_count"]), songs, rows, history, seeds) if seeds else []
    ch = {"date": day, "created_at": datetime.now().isoformat(timespec="seconds"), "picks": cat + yt,
          "settings": {"catalog_count": int(s["catalog_count"]), "youtube_count": int(s["youtube_count"]),
                       "seeds": [x["key"] for x in seeds], "seed_titles": [x["title"] for x in seeds]}}
    with _lock:
        p = _path(day)
        p.parent.mkdir(parents=True, exist_ok=True)
        catalog.atomic_write(p, json.dumps(ch, ensure_ascii=False, indent=1) + "\n")
        catalog.append_log("challenge", f"{DIR}/{day}.json", f"{len(cat)} catalog + {len(yt)} YouTube")
    warnings = []
    if len(cat) < int(s["catalog_count"]):
        warnings.append(f"Only {len(cat)} catalog songs to practise.")
    if len(yt) < int(s["youtube_count"]):
        warnings.append(f"Only {len(yt)} YouTube picks" + ("" if seeds else ": no liked or 8-10 rated songs to seed from") + ".")
    return ok(built=True, challenge=ch, warnings=warnings)


# --- progress --------------------------------------------------------------------------------------

def _row_for(pick: dict, songs: list[dict]) -> dict | None:
    """The catalog row of a pick: its song_id, or (for a YouTube pick added
    later) the song whose karaoke link is the pick's track or original video."""
    by_id = {r["song_id"]: r for r in songs}
    if pick["song_key"] in by_id:
        return by_id[pick["song_key"]]
    vids = {youtube.video_id_from_url(u) for u in (pick.get("karaoke_url"), pick.get("original_url")) if u}
    vids |= {pick["song_key"][3:]} if pick["song_key"].startswith("yt:") else set()
    vids.discard("")
    for r in songs:
        links = [r["karaoke_url"]] + [u for u in r["karaoke_alt_urls"].split(";") if u]
        if any(youtube.video_id_from_url(u) in vids for u in links if u):
            return r
    return None


def progress(ch: dict, songs: list[dict] | None = None) -> dict:
    songs = songs if songs is not None else catalog.load_songs()
    items, rated, added = [], 0, 0
    for p in ch["picks"]:
        row = _row_for(p, songs)
        is_rated = bool(row and row["my_rating"] and (row["rated_on"] or "") >= ch["date"])
        is_added = bool(p["section"] == "youtube" and row)
        rated += is_rated
        added += is_added
        items.append({"song_key": p["song_key"], "catalog_id": row["song_id"] if row else "",
                      "rated": is_rated, "added": is_added})
    return {"rated": rated, "total": len(ch["picks"]), "added": added, "items": items}


def progress_line(ch: dict) -> str:
    pr = progress(ch)
    line = f"rated {pr['rated']}/{pr['total']}"
    if pr["added"]:
        line += f", added {pr['added']} to catalog"
    return line


# --- message ---------------------------------------------------------------------------------------

def _short(url: str) -> str:
    vid = youtube.video_id_from_url(url or "")
    return f"https://youtu.be/{vid}" if vid else (url or "")


def format_message(ch: dict, yesterday: dict | None) -> str:
    d = date.fromisoformat(ch["date"])
    by_id = {r["song_id"]: r for r in catalog.load_songs()}
    lines = [f"🎤 Today's challenge ({d:%a} {d.day} {d:%b})"]
    cat = [p for p in ch["picks"] if p["section"] == "catalog"]
    yt = [p for p in ch["picks"] if p["section"] == "youtube"]
    n = 0
    if cat:
        lines += ["", "Practise from your catalog:"]
        for p in cat:
            n += 1
            row = by_id.get(p["song_key"])
            who = " · ".join(x for x in (p["film"], (row["singers"].split(";")[0] if row else "")) if x)
            rating = f"⭐{row['my_rating']}" if row and row["my_rating"] else "unrated"
            tag = " · refresh" if p.get("refresh") else ""
            lines.append(f"{n}. {tg.clip(p['title'], 60)}" + (f" ({tg.clip(who, 60)})" if who else "") + f" · {rating}{tag}")
            if p["karaoke_url"]:
                lines.append(f"   {_short(p['karaoke_url'])}")
    if yt:
        lines += ["", "New for you (YouTube):"]
        for p in yt:
            n += 1
            lines.append(f"{n}. {tg.clip(p['title'], 60)} · because you like {tg.clip(p['seed_title'], 50)}")
            lines.append(f"   {_short(p['karaoke_url'])}")
    if not ch["picks"]:
        lines += ["", "Nothing to pick today: the catalog is empty."]
    if yesterday:
        lines += ["", f"Yesterday: {progress_line(yesterday)}"]
    return "\n".join(lines)


def challenge_send(force: bool = False) -> dict:
    """Build today's challenge if needed and send it once (force: again)."""
    s = load_settings()
    day = _today()
    if s["paused"] and not force:
        return ok(sent=False, reason="paused", date=day)
    if s.get("last_sent") == day and not force:
        return ok(sent=False, reason="already sent today", date=day)
    # From the env, else the app server's launchd job (a plain terminal has neither set).
    base = app_url() or _base_env().get("APP_URL", "").rstrip("/")
    if not base.startswith("https://"):
        return fail("app_not_configured", "APP_URL is not set to the app's https:// address.", sent=False)
    b = challenge_build(day)
    if not b["success"]:
        return b | {"sent": False}
    ch = b["challenge"]
    yday = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    text = format_message(ch, load(yday))
    code = appstart.new_code("challenge", day)
    r = tg.send_web_app_button(text, "🎯 Open challenge", f"{base}/?start={code}")
    if not r["success"]:
        return r | {"sent": False, "date": day}
    with _lock:
        s = load_settings()
        s["last_sent"], s["last_sent_at"] = day, datetime.now().isoformat(timespec="seconds")
        _save_settings(s)
    return ok(sent=True, date=day, picks=len(ch["picks"]), code=code, text=text,
              warnings=b.get("warnings", []))


def challenge_status(day: str = "") -> dict:
    day = (day or "").strip() or _today()
    ch = load(day)
    s = load_settings()
    if not ch:
        return ok(date=day, exists=False, settings=s,
                  note="No challenge for this day yet; challenge_send builds and sends it.")
    pr = progress(ch)
    marks = {i["song_key"]: i for i in pr["items"]}
    picks = [{k: p[k] for k in ("section", "title", "film", "reason", "karaoke_url")} |
             {"rated": marks[p["song_key"]]["rated"], "added": marks[p["song_key"]]["added"]} for p in ch["picks"]]
    return ok(date=day, exists=True, picks=picks, progress={k: pr[k] for k in ("rated", "total", "added")},
              sent_today=s.get("last_sent") == _today(), settings=s)


# --- settings + launchd -------------------------------------------------------------------------------

def launch_agents_dir() -> Path:
    return Path(os.environ.get("CHALLENGE_LAUNCHAGENTS_DIR", "") or Path.home() / "Library/LaunchAgents").expanduser()


def _base_env() -> dict:
    """The app server's launchd environment (so the job sees the same wiki,
    state and APP_URL), minus secrets; else the current process env."""
    env = {}
    app_plist = launch_agents_dir() / f"{APP_LABEL}.plist"
    try:
        env = dict(plistlib.loads(app_plist.read_bytes()).get("EnvironmentVariables") or {})
    except (OSError, plistlib.InvalidFileException, ValueError):
        for k in ("PATH", "WIKI_ROOT", "STATE_ROOT", "MEDIA_ROOT", "FFMPEG_PATH", "YTDLP_JS_RUNTIME",
                  "KARAOKE_APP_ENV_FILES", "APP_URL", "PREFERRED_CHANNEL_URL"):
            if os.environ.get(k):
                env[k] = os.environ[k]
    env.setdefault("WIKI_ROOT", str(catalog.wiki_path(".")))
    env.setdefault("STATE_ROOT", str(state_root()))
    env["PYTHONUNBUFFERED"] = "1"
    return {k: str(v) for k, v in env.items() if k not in SECRET_KEYS}


def plist_dict(time: str) -> dict:
    h, m = (int(x) for x in time.split(":"))
    env = _base_env()
    logs = Path(env["STATE_ROOT"]).expanduser().parent / "logs"
    python = ROOT / "venv/bin/python"
    return {"Label": LABEL,
            "ProgramArguments": [str(python if python.exists() else Path(sys.executable)),
                                 str(ROOT / "challenge_job.py"), "send"],
            "WorkingDirectory": str(ROOT), "EnvironmentVariables": env,
            # If the Mac sleeps through this time, launchd runs it on wake; the
            # once-a-day guard in challenge_send stops doubles.
            "StartCalendarInterval": {"Hour": h, "Minute": m}, "RunAtLoad": False,
            "StandardOutPath": str(logs / "karaoke-challenge.log"),
            "StandardErrorPath": str(logs / "karaoke-challenge.err.log")}


def _launchctl(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)


def install_plist(time: str) -> dict:
    """Write the job's plist for this time and (re)load it. Returns what ran,
    or the command to run by hand if loading failed."""
    path = launch_agents_dir() / f"{LABEL}.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    d = plist_dict(time)
    Path(d["StandardOutPath"]).parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(d))
    domain = f"gui/{os.getuid()}"
    cmd = f"launchctl bootout {domain}/{LABEL}; launchctl bootstrap {domain} {path}"
    try:
        _launchctl(["bootout", f"{domain}/{LABEL}"])  # not loaded yet is fine
        r = _launchctl(["bootstrap", domain, str(path)])
        loaded = r.returncode == 0
        err = (r.stderr or r.stdout or "").strip()[:200]
    except (OSError, subprocess.SubprocessError) as e:
        loaded, err = False, str(e)[:200]
    return {"plist": str(path), "time": time, "loaded": loaded,
            **({} if loaded else {"error": err, "run_this": cmd})}


def challenge_settings(paused=None, catalog_count=None, youtube_count=None, time=None) -> dict:
    with _lock:
        s = load_settings()
        if paused is not None:
            s["paused"] = paused if isinstance(paused, bool) else str(paused).lower() in ("true", "1", "yes", "on")
        for key, v in (("catalog_count", catalog_count), ("youtube_count", youtube_count)):
            if v is not None:
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    return fail("invalid_input", f"{key} must be a whole number 0-{MAX_COUNT}.")
                if not 0 <= v <= MAX_COUNT:
                    return fail("invalid_input", f"{key} must be 0-{MAX_COUNT}.")
                s[key] = v
        new_time = None
        if time is not None:
            t = str(time).strip()
            if not TIME_RE.match(t):
                return fail("invalid_input", "time must be HH:MM (24 h), e.g. 09:00.")
            new_time = t if t != s["time"] else None
            s["time"] = t
        _save_settings(s)
    out = ok(settings=s)
    if new_time:
        out["schedule"] = install_plist(new_time)
    return out
