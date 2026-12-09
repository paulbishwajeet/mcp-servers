"""Opening the Mini App from the chat: start codes and the open_app tool.

The agent can't open a Mini App by itself; Telegram only opens one when the
user taps a button. open_app sends one short line with a web_app button
"🎵 Open" whose URL carries a start code. The code is a short URL-safe ID that
points at the stored request (view, seed, url) in STATE_ROOT, so the URL
stays short and carries no song text. Codes expire after 7 days.
"""

import json
import re
import secrets
import time

import catalog
import events
import locks
import tg
from common import app_url, fail, is_youtube_url, ok, state_root

CODE_TTL = 7 * 24 * 3600
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{8,12}$")
VIEWS = ("home", "similar", "events", "new_event", "event", "feedback", "challenge", "collections",
         "collection", "tracks")
MAX_SEED_LEN = 200


def _path():
    return state_root() / "app_start_codes.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def new_code(view: str, seed: str = "", url: str = "") -> str:
    """Store a start request; returns its code (11 URL-safe characters)."""
    now = time.time()
    with locks.LOCK:
        codes = {c: v for c, v in _load().items() if now - v.get("at", 0) < CODE_TTL}
        code = secrets.token_urlsafe(8)
        while code in codes:
            code = secrets.token_urlsafe(8)
        codes[code] = {"view": view, "seed": seed, "url": url, "at": now}
        _path().parent.mkdir(parents=True, exist_ok=True)
        catalog.atomic_write(_path(), json.dumps(codes, ensure_ascii=False))
    return code


def get_code(code: str) -> dict | None:
    """The stored request for a code, or None when unknown or expired."""
    if not CODE_RE.match(code or ""):
        return None
    hit = _load().get(code)
    if not hit or time.time() - hit.get("at", 0) >= CODE_TTL:
        return None
    return {"view": hit["view"], "seed": hit.get("seed", ""), "url": hit.get("url", "")}


def collections_label(c: dict | None) -> str:
    return tg.clip(f"{c['emoji']} {c['name']}".strip(), 80) if c else ""


def open_app(view: str = "similar", seed: str = "", url: str = "") -> dict:
    view = (view or "").strip().lower()
    seed, url = (seed or "").strip(), (url or "").strip()
    if view not in VIEWS:
        return fail("invalid_input", f"view must be one of {', '.join(VIEWS)}.")
    if view == "similar" and not (seed or url):
        return fail("invalid_input", "view=similar needs a seed song or a YouTube url.")
    if view in ("event", "feedback") and seed:
        try:
            ev = events.load(seed)
        except (ValueError, OSError):
            return fail("not_found", f"No event '{seed}' (give the file name without .md).")
    elif view == "feedback":
        seed = events.latest_past()
        if not seed:
            return fail("not_found", "There's no past event to give feedback on.")
        ev = events.load(seed)
    elif view == "event":
        return fail("invalid_input", "view=event needs seed = the event id (file name without .md).")
    coll = None
    if view == "collection":
        import collections_store
        if not seed:
            return fail("invalid_input", "view=collection needs seed = the collection id or name.")
        r = collections_store.resolve(seed)
        if not r["found"]:
            return fail("ambiguous" if r["ambiguous"] else "not_found",
                        f"No single collection matches '{seed}'.", candidates=r["candidates"])
        coll = r["collection"]
        seed = coll["collection_id"]
    track_title = ""
    if view == "tracks":  # the player for a catalog song, with 🔄 Find other tracks open
        import tracks
        import versions
        if not seed:
            return fail("invalid_input", "view=tracks needs seed = the song (song_id or title).")
        s = tracks.resolve(seed)
        if not s["success"] or not s["row"]:
            return fail("not_found", f"'{seed}' isn't in the catalog.")
        seed, track_title = s["row"]["song_id"], versions.display_title(s["row"])
        if s["version"] != versions.norm(s["row"]["version"]):  # "<song> unplugged" with no such row yet
            url = ""
            seed = f"{seed}#{s['version']}"
    if url and not is_youtube_url(url):
        return fail("url_not_allowed", "url must be a YouTube link.")
    if len(seed) > MAX_SEED_LEN:
        return fail("invalid_input", f"seed is longer than {MAX_SEED_LEN} characters.")
    base = app_url()
    if not base.startswith("https://"):
        return fail("app_not_configured", "APP_URL is not set to the app's https:// address.")
    code = new_code(view, seed, url)
    name = tg.clip(ev["meta"].get("event") or seed, 80) if view in ("event", "feedback") else ""
    text = {"similar": f"Similar to {tg.clip(seed or url, 80)}", "home": "KaraokeGayak",
            "events": "Your events", "new_event": "Plan a new event",
            "event": f"Event: {name}", "feedback": f"Feedback: {name}",
            "challenge": "🎤 Today's challenge", "collections": "📁 Your collections",
            "collection": f"📁 {collections_label(coll)}",
            "tracks": f"🔄 Karaoke tracks for {tg.clip(track_title, 80)}"}[view]
    r = tg.send_web_app_button(text, "🎵 Open", f"{base}/?start={code}")
    if not r["success"]:
        return r | {"sent": False, "code": code}
    return ok(sent=True, code=code)
