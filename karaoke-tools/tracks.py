"""Alternate karaoke tracks for a song, and choosing one (spec §"Alternate
tracks and versions").

- alternates(): the Anil Chauhan index plus three or four YouTube searches
  ("<title> karaoke", "<title> <film> karaoke", "<title> <version> karaoke"),
  merged by video id, filtered (other songs, jukeboxes, > 15 min, shorts,
  tracks Neel rejected for this song) and ranked: known good channels, then
  the wanted version, then duration close to the song's, then views. The raw
  search is cached per song for 24 h; filtering and ranking run on every read,
  so a reject or a new main track shows at once.
- set_track(): ✅ Use this track (main; the old main becomes backup 1, at most
  3 backups, karaoke_locked) or ➕ Save as backup. Returns an undo token.
- reject(): 👎 Bad track, stored in catalog/rejected.csv.
- save_version(): ➕ Save as Unplugged version: creates (or updates) the
  linked version row with this video as its karaoke track.

Same search mechanism as karaoke_find (yt-dlp flat search, no downloads).
"""

import json
import re
import secrets
import time
import unicodedata
from datetime import date

import cache
import catalog
import locks
import versions
import vocab
import youtube
from common import fail, is_youtube_url, log, ok, preferred_channel_url, state_root

REJECTED_REL = "catalog/rejected.csv"
MAX_TRACK_SEC = 15 * 60
SHORT_SEC = 60
SAME_SONG_SCORE = 85  # title_score: other songs sharing words ("Dil Ke Paas") score ~60
SEARCH_N = 10
DEFAULT_LIMIT, MAX_LIMIT = 12, 30
UNDO_TTL = 24 * 3600
ANIL = "ANIL CHAUHAN KARAOKE"
YT_KEY_RE = re.compile(r"^yt:[A-Za-z0-9_-]{11}$")
# What Undo restores: the links, and the numbers measured from the old track.
TRACK_FIELDS = ("karaoke_url", "karaoke_alt_urls", "karaoke_alt_labels", "karaoke_channel", "duration_sec", "karaoke_locked",
                "bpm", "musical_key", "energy")


# --- songs --------------------------------------------------------------------------------

def resolve(song: str, title: str = "", film: str = "") -> dict:
    """A song by song_id (or version alias), title, "<title> unplugged", or an
    outside key yt:<video id> / YouTube link (title then says what it is).
    Returns {key, row, title, film, version} or a fail() result."""
    song = (song or "").strip()
    if not song:
        return fail("invalid_input", "Give a song: a song_id, a title or a YouTube link.")
    if is_youtube_url(song) or YT_KEY_RE.match(song):
        vid = song[3:] if song.startswith("yt:") else youtube.video_id_from_url(song)
        if not vid:
            return fail("invalid_url", "Not a single-video YouTube link.")
        rows = catalog.load_songs()
        row = next((r for r in rows if vid in _vids(r)), None)
        if row:
            return _song(row)
        if not title:
            return fail("invalid_input", "For a song outside the catalog, give its title too.")
        base, v = versions.split_suffix(title)
        return ok(key=f"yt:{vid}", row=None, title=base, film=film, version=v)
    g = catalog.catalog_get(song)
    if g.get("found"):
        return _song(g["row"])
    rows = catalog.load_songs()
    # "Pal Pal Dil Ke Paas unplugged": the version row, else the base with that version wanted.
    wanted = versions.detect_version(song)
    plain = versions.strip_version_words(song) if wanted != versions.ORIGINAL else song
    g2 = catalog.catalog_get(plain) if plain != song else g
    m = [x for x in g2.get("matches") or [] if x["score"] >= 90]
    if m:
        by_id = {r["song_id"]: r for r in rows}
        # "Pal Pal Dil Ke Paas" matches the original and its versions alike: prefer the original.
        hit = min((by_id[x["song_id"]] for x in m),
                  key=lambda r: (versions.norm(r["version"]) != versions.ORIGINAL,
                                 -next(x["score"] for x in m if x["song_id"] == r["song_id"]),
                                 r["status"] == "retired", r["song_id"]))
        base_id = versions.family_key(hit)
        if wanted != versions.ORIGINAL:
            vrow = versions.find_version(rows, base_id, wanted)
            if vrow:
                return _song(vrow)
            base = next((r for r in rows if r["song_id"] == base_id), hit)
            return _song(base) | {"version": wanted}
        return _song(hit)
    # Not in the catalog: search by the words themselves.
    return ok(key="", row=None, title=title or plain, film=film, version=wanted)


def _song(row: dict) -> dict:
    return ok(key=row["song_id"], row=row, title=row["title"], film=row["film"],
              version=versions.norm(row["version"]))


def _vids(row: dict) -> list[str]:
    urls = [row["karaoke_url"]] + [u for u in row["karaoke_alt_urls"].split(";") if u]
    return [youtube.video_id_from_url(u) for u in urls if u]


# --- rejected.csv ---------------------------------------------------------------------------

def load_rejected() -> list[dict]:
    path = catalog.wiki_path(REJECTED_REL)
    if not path.exists():
        return []
    return catalog.read_csv(path, vocab.REJECTED_COLUMNS)


def _save_rejected(rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: (r["song_id"], r["rejected_on"], r["video_id"]))
    catalog.atomic_write(catalog.wiki_path(REJECTED_REL), catalog.render_csv(vocab.REJECTED_COLUMNS, rows))


def rejected_ids(keys: list[str]) -> set[str]:
    keys = {k for k in keys if k}
    return {r["video_id"] for r in load_rejected() if r["song_id"] in keys}


def rekey_rejected(old_key: str, new_key: str) -> int:
    """yt:<id> -> song_id once an outside song is in the catalog."""
    with locks.LOCK:
        rows = load_rejected()
        n = sum(1 for r in rows if r["song_id"] == old_key)
        if n:
            for r in rows:
                if r["song_id"] == old_key:
                    r["song_id"] = new_key
            _save_rejected(rows)
        return n


# --- search ---------------------------------------------------------------------------------

def _search(query: str) -> list[dict]:
    info = youtube._extract(f"ytsearch{SEARCH_N}:{query}",
                            youtube._base_opts() | {"extract_flat": True, "noplaylist": False})
    return info.get("entries") or []


def _year(e: dict) -> str:
    d = str(e.get("upload_date") or "")
    if re.fullmatch(r"\d{8}", d):
        return d[:4]
    ts = e.get("timestamp") or e.get("release_timestamp")
    return time.strftime("%Y", time.gmtime(ts)) if isinstance(ts, (int, float)) and ts > 0 else ""


def _entry_item(e: dict, source: str) -> dict | None:
    vid = (e or {}).get("id") or ""
    if not youtube.VIDEO_ID_RE.match(vid):
        return None
    return {"video_id": vid, "url": youtube.watch_url(vid),
            "title": re.sub(r"\s+", " ", e.get("title") or "").strip(),
            "channel": e.get("channel") or e.get("uploader") or "",
            "channel_key": youtube._channel_key(e.get("uploader_id") or e.get("channel_url")
                                                or e.get("uploader_url") or ""),
            "duration_sec": int(e["duration"]) if e.get("duration") else None,
            "views": int(e["view_count"]) if e.get("view_count") else None,
            "year": _year(e), "is_short": "/shorts/" in (e.get("url") or ""), "sources": [source]}


PITCH_QUERIES = {"lower": ("karaoke lower key", "karaoke low scale"), "higher": ("karaoke higher key",)}


def _queries(title: str, film: str, version: str, pitch: str = "") -> list[str]:
    qs = [f"{title} karaoke"]
    if film and film.lower() != "non-film":
        qs.append(f"{title} {film} karaoke")
    if version != versions.ORIGINAL:
        qs.append(f"{title} {version} karaoke")
    qs += [f"{title} {q}" for q in PITCH_QUERIES.get(pitch, ())]
    return list(dict.fromkeys(qs))


def _collect(title: str, film: str, version: str, pitch: str = "") -> tuple[list[dict], list[str]]:
    """Index matches + every search, merged by video id. Returns (items, errors)."""
    items: dict[str, dict] = {}
    for r in youtube.load_index():
        if youtube.title_score(title, r["title"]) >= SAME_SONG_SCORE:
            items[r["video_id"]] = {"video_id": r["video_id"], "url": r["url"], "title": r["title"],
                                    "channel": ANIL, "channel_key": youtube._channel_key(preferred_channel_url()),
                                    "duration_sec": int(r["duration_sec"]) if r["duration_sec"].isdigit() else None,
                                    "views": None, "year": "", "is_short": False, "sources": ["index"]}
    errors = []
    for q in _queries(title, film, version, pitch):
        try:
            entries = _search(q)
        except Exception as e:  # one failed search must not lose the others
            errors.append(f"{q}: {youtube.classify_error(str(e))}")
            log(f"[tracks] search {q!r} failed: {e!r}")
            continue
        for e in entries:
            it = _entry_item(e, "search")
            if not it:
                continue
            old = items.get(it["video_id"])
            if old:  # keep the index row's channel, fill in what the search knows
                for k in ("views", "year", "duration_sec"):
                    old[k] = old[k] or it[k]
                old["sources"] = sorted(set(old["sources"]) | {"search"})
            else:
                items[it["video_id"]] = it
    return list(items.values()), errors


# --- ranking ----------------------------------------------------------------------------------

def known_channels(rows: list[dict]) -> set[str]:
    """Anil Chauhan, plus every channel Neel saved a karaoke track from."""
    return {"anil chauhan karaoke", youtube._channel_key(preferred_channel_url())} | \
        {r["karaoke_channel"].strip().lower() for r in rows if r["karaoke_channel"].strip()}


def _is_known(it: dict, known: set[str]) -> bool:
    ch = (it.get("channel") or "").strip().lower()
    return bool(ch and ch in known) or (it.get("channel_key") or "") in known or "anil chauhan" in ch


def hints(title: str, version: str) -> list[str]:
    t = unicodedata.normalize("NFKC", title or "").lower()
    out = []
    if "scrolling lyrics" in t:
        out.append("scrolling lyrics")
    elif re.search(r"\blyrics?\b", t):
        out.append("with lyrics")
    if re.search(r"\b(hd|hq|4k|1080p)\b", t):
        out.append("HD")
    if version in ("female", "male"):
        out.append(f"{version} version")
    return out


def _target_duration(row: dict | None, items: list[dict]) -> int | None:
    if row and str(row.get("duration_sec") or "").isdigit():
        return int(row["duration_sec"])
    anil = [it["duration_sec"] for it in items if "index" in it["sources"] and it["duration_sec"]]
    return anil[0] if anil else None


def rank(items: list[dict], *, title: str, version: str, row: dict | None, rejected: set[str],
         known: set[str], limit: int, pitch: str = "") -> list[dict]:
    want = versions.norm(version)
    saved = versions.parse_labels(row["karaoke_alt_labels"]) if row else {}
    current = youtube.video_id_from_url(row["karaoke_url"]) if row and row["karaoke_url"] else ""
    backups = _vids(row)[1:] if row and row["karaoke_url"] else (_vids(row) if row else [])
    target = _target_duration(row, items)
    medley_ok = want == "mashup"
    out = []
    for it in items:
        vid, t = it["video_id"], it["title"]
        low = unicodedata.normalize("NFKC", t).lower()
        if vid in rejected:
            continue
        if vid != current:
            if youtube.title_score(title, t) < SAME_SONG_SCORE:
                continue  # another song
            if not medley_ok and (youtube.classify_kind(t, it["duration_sec"]) == "jukebox"
                                  or any(w in low for w in youtube.MEDLEY_WORDS)):
                continue
            if it["duration_sec"] and it["duration_sec"] > MAX_TRACK_SEC:
                continue
            if it.get("is_short") or "#shorts" in low or (it["duration_sec"] and it["duration_sec"] < SHORT_SEC):
                continue
        v = versions.detect_version(t, title)
        p, steps = versions.detect_pitch(t, title)
        out.append(it | {"version": v, "version_label": versions.label(v),
                         "pitch": p, "pitch_steps": steps, "label": versions.track_label(t, title),
                         "saved_label": saved.get(vid, ""),
                         "known_channel": _is_known(it, known), "current": vid == current,
                         "backup": vid in backups, "hints": hints(t, v),
                         "embeddable": cache.embed_status(vid)})
    big = 10 ** 9
    # A lower-key search wants lower-key tracks first, whatever the channel.
    out.sort(key=lambda x: (bool(pitch) and x["pitch"] != pitch, not x["known_channel"], x["version"] != want,
                            abs(x["duration_sec"] - target) // 20 if target and x["duration_sec"] else big,
                            -(x["views"] or 0), x["title"].lower()))
    out = out[:limit]
    if row and row["karaoke_url"] and current and not any(x["current"] for x in out):
        out.insert(0, _current_item(row))  # always offer the track it has now
    return [{k: v for k, v in x.items() if k not in ("channel_key", "is_short")} for x in out]


def _current_item(row: dict) -> dict:
    vid = youtube.video_id_from_url(row["karaoke_url"])
    return {"video_id": vid, "url": youtube.watch_url(vid), "title": versions.display_title(row) + " (current track)",
            "channel": row["karaoke_channel"], "duration_sec": int(row["duration_sec"])
            if str(row["duration_sec"]).isdigit() else None, "views": None, "year": "", "sources": ["catalog"],
            "version": versions.norm(row["version"]), "version_label": versions.label(row["version"]),
            "known_channel": True, "current": True, "backup": False, "hints": [], "pitch": "", "pitch_steps": None,
            "label": "", "saved_label": versions.parse_labels(row["karaoke_alt_labels"]).get(vid, ""),
            "embeddable": cache.embed_status(vid)}


def _cache_key(key: str, title: str, film: str, version: str, pitch: str = "") -> str:
    return "|".join([key or "", youtube.normalize_title(title), (film or "").lower().strip(), version]
                    + ([pitch] if pitch else []))


def alternates(song: str, version: str | None = None, limit: int = DEFAULT_LIMIT, refresh: bool = False,
               title: str = "", film: str = "", pitch: str = "") -> dict:
    """pitch "lower" / "higher" also searches for transposed karaoke tracks."""
    pitch = (pitch or "").strip().lower()
    if pitch not in ("",) + versions.PITCHES:
        return fail("invalid_input", "pitch must be lower, higher or empty.")
    s = resolve(song, title, film)
    if not s["success"]:
        return s
    try:
        limit = max(1, min(int(limit), MAX_LIMIT))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    if version not in (None, "") and versions.norm(version) != (version or "").strip().lower():
        return fail("invalid_input", f"version must be one of {', '.join(vocab.VERSION)}.")
    want = versions.norm(version) if version else s["version"]
    row, key = s["row"], s["key"]
    ckey = _cache_key(key, s["title"], s["film"], want, pitch)
    hit = None if refresh else cache.alternates_get(ckey)
    errors = []
    if hit is None:
        items, errors = _collect(s["title"], s["film"], want, pitch)
        if len(errors) < len(_queries(s["title"], s["film"], want, pitch)):  # at least one search worked
            hit = cache.alternates_put(ckey, items)
        else:
            hit = {"at": time.time(), "items": items}
        cached = False
    else:
        cached = True
    rows = catalog.load_songs()
    rejected = rejected_ids([key, row["song_id"] if row else ""])
    results = rank(hit["items"], title=s["title"], version=want, row=row, rejected=rejected,
                   known=known_channels(rows), limit=limit, pitch=pitch)
    for n, r in enumerate(results, 1):
        r["n"] = n
    song_out = {"key": key, "song_id": row["song_id"] if row else "", "title": s["title"],
                "display_title": versions.display_title(row) if row else
                versions.display_title({"title": s["title"], "version": want}),
                "film": s["film"], "version": versions.norm(row["version"]) if row else want,
                "karaoke_url": row["karaoke_url"] if row else "",
                "karaoke_alt_urls": [u for u in row["karaoke_alt_urls"].split(";") if u] if row else [],
                "karaoke_locked": bool(row and row["karaoke_locked"] == "true"),
                "track_labels": versions.parse_labels(row["karaoke_alt_labels"]) if row else {}}
    return ok(song=song_out, wanted_version=want, wanted_pitch=pitch, results=results, count=len(results), cached=cached,
              searched_at=int(hit["at"]), errors=errors,
              notes=[] if not errors else ["Some searches failed; showing what the others found."])


# --- undo -------------------------------------------------------------------------------------

def _undo_path():
    return state_root() / "track_undo.json"


def _remember_undo(song_id: str, before: dict) -> str:
    token = secrets.token_hex(8)
    with locks.LOCK:
        try:
            data = json.loads(_undo_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        now = time.time()
        data = {k: v for k, v in data.items() if now - v.get("at", 0) < UNDO_TTL}
        data[token] = {"song_id": song_id, "before": before, "at": now}
        _undo_path().parent.mkdir(parents=True, exist_ok=True)
        catalog.atomic_write(_undo_path(), json.dumps(data, ensure_ascii=False))
    return token


def undo(token: str) -> dict:
    with locks.LOCK:
        try:
            data = json.loads(_undo_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        hit = data.pop(str(token or ""), None)
        if not hit:
            return fail("not_found", "Nothing to undo (it may have expired).")
        r = catalog.catalog_upsert({"song_id": hit["song_id"]} | hit["before"])
        if not r["success"]:
            return r
        catalog.atomic_write(_undo_path(), json.dumps(data, ensure_ascii=False))
    return ok(song_id=hit["song_id"], row=r["row"], display_title=r["display_title"])


# --- choosing a track ----------------------------------------------------------------------------

def _clean_url(url: str) -> tuple[str, str, dict | None]:
    clean, err = youtube._check_video_url(url)
    if err:
        return "", "", err
    return clean, youtube.video_id_from_url(clean), None


def _meta(url: str, meta: dict | None) -> dict:
    """channel / duration_sec / title for a video: from the search result the
    app sends, else one metadata call."""
    meta = dict(meta or {})
    if not meta.get("channel") or not meta.get("duration_sec"):
        info = youtube.youtube_info(url)
        if info.get("success"):
            meta.setdefault("title", info.get("title", ""))
            meta["channel"] = meta.get("channel") or info.get("channel", "")
            meta["duration_sec"] = meta.get("duration_sec") or info.get("duration_sec")
    return meta


def set_track(song: str, url: str, role: str = "main", meta: dict | None = None,
              reanalyse=None, label: str | None = None) -> dict:
    """role main: ✅ Use this track. backup: ➕ Save as backup.
    reanalyse(song_id) starts a background re-analysis (the app's job pool, or
    a process from the chat) and returns a job dict or None.
    label names the track in the player tabs ("Lower key −2"); None = from the
    video title, "" = none."""
    role = (role or "main").strip().lower()
    if role not in ("main", "backup"):
        return fail("invalid_input", "role must be main or backup.")
    clean, vid, err = _clean_url(url)
    if err:
        return err
    s = resolve(song)
    if not s["success"]:
        return s
    row = s["row"]
    if row is None:
        return fail("not_in_catalog", "That song isn't in the catalog yet; add it first "
                    "(the app's ✅ Use this track does that for outside songs).", key=s["key"])
    sid = row["song_id"]
    vids = _vids(row)
    main_vid = youtube.video_id_from_url(row["karaoke_url"]) if row["karaoke_url"] else ""
    alts = [u for u in row["karaoke_alt_urls"].split(";") if u]
    before = {k: row[k] for k in TRACK_FIELDS}
    meta = meta or {}
    if label is None and not meta.get("title"):  # the title says what the track is
        info = youtube.youtube_info(clean)
        if info.get("success"):
            meta = dict(meta, title=info.get("title", ""), channel=meta.get("channel") or info.get("channel", ""),
                        duration_sec=meta.get("duration_sec") or info.get("duration_sec"))
    lbl = (versions.track_label(meta.get("title") or "", row["title"], row["version"]) if label is None
           else re.sub(r"\s+", " ", label).replace(";", ",").strip()[:versions.MAX_LABEL])
    labels = versions.parse_labels(row["karaoke_alt_labels"])
    labels.pop(vid, None)
    if lbl:
        labels[vid] = lbl
    if role == "main":
        if vid == main_vid:
            return ok(action="unchanged", song_id=sid, row=row, display_title=versions.display_title(row),
                      undo_token="", job=None, reply=f"That's already the track for {versions.display_title(row)}.")
        meta = _meta(clean, meta)
        new_alts = [row["karaoke_url"]] if row["karaoke_url"] else []
        new_alts += [a for a in alts if youtube.video_id_from_url(a) != vid]
        new_alts = list(dict.fromkeys(new_alts))[:vocab.MAX_ALT_URLS]
        fields = {"karaoke_url": clean, "karaoke_alt_urls": ";".join(new_alts), "karaoke_locked": "true",
                  "karaoke_channel": (meta.get("channel") or "")[:200],
                  "karaoke_alt_labels": versions.render_labels(labels)}
        if str(meta.get("duration_sec") or "").isdigit():
            fields["duration_sec"] = int(meta["duration_sec"])
    else:
        if vid in vids:
            return ok(action="unchanged", song_id=sid, row=row, display_title=versions.display_title(row),
                      undo_token="", job=None, reply="That track is already saved for this song.")
        new_alts = list(dict.fromkeys([clean] + alts))[:vocab.MAX_ALT_URLS]
        fields = {"karaoke_alt_urls": ";".join(new_alts), "karaoke_alt_labels": versions.render_labels(labels)}
        if not row["karaoke_url"]:  # no main track yet: a backup is better than nothing
            fields = {"karaoke_url": clean, "karaoke_locked": "true",
                      "karaoke_alt_labels": versions.render_labels(labels)}
            role = "main"
    r = catalog.catalog_upsert({"song_id": sid} | fields)
    if not r["success"]:
        return r
    token = _remember_undo(sid, before)
    job, warnings = None, list(r.get("warnings") or [])
    title = versions.display_title(r["row"])
    if role == "main":
        if row["my_key_change"]:
            catalog.review_add(sid, clean, "metadata-conflict",
                               f"check key: karaoke track changed; my_key_change {row['my_key_change']} "
                               "was set for the old track and may need adjusting.")
            warnings.append("my_key_change kept; logged a 'check key' review because the new track "
                            "may be in a different key.")
        if reanalyse:
            try:
                job = reanalyse(sid)
            except Exception as e:  # the track is saved; analysis can be re-run from Edit
                warnings.append(f"Re-analysis not started: {e}")
    reply = (f"Saved as main track for {title} ✓" + (" · re-analysing" if job else "")) if role == "main" \
        else f"Saved as {lbl} for {title} ✓" if lbl else f"Saved as backup for {title} ✓"
    return ok(action=role, song_id=sid, row=r["row"], display_title=title, undo_token=token,
              job=job, warnings=warnings, reply=reply, label=lbl)


def reject(song: str, url: str, reason: str = "", title: str = "") -> dict:
    clean, vid, err = _clean_url(url)
    if err:
        return err
    s = resolve(song, title)
    if not s["success"]:
        return s
    key = s["row"]["song_id"] if s["row"] else s["key"]
    if not key:
        return fail("invalid_input", "Give a catalog song or yt:<video id> for an outside song.")
    with locks.LOCK:
        rows = load_rejected()
        if any(r["song_id"] == key and r["video_id"] == vid for r in rows):
            return ok(song_key=key, video_id=vid, added=False, reply="Already hidden for this song.")
        rows.append({"song_id": key, "video_id": vid, "reason": re.sub(r"\s+", " ", reason or "")[:200],
                     "rejected_on": date.today().isoformat()})
        _save_rejected(rows)
        catalog.append_log("track-reject", key, vid)
    warn = []
    if s["row"] and vid == youtube.video_id_from_url(s["row"]["karaoke_url"] or ""):
        warn.append("This is the song's current main track; pick another with Use this track.")
    return ok(song_key=key, video_id=vid, added=True, warnings=warn,
              reply="Hidden from this song's track searches 👎")


def unreject(song: str, url: str, title: str = "") -> dict:
    clean, vid, err = _clean_url(url)
    if err:
        return err
    s = resolve(song, title)
    if not s["success"]:
        return s
    key = s["row"]["song_id"] if s["row"] else s["key"]
    with locks.LOCK:
        rows = load_rejected()
        keep = [r for r in rows if not (r["song_id"] == key and r["video_id"] == vid)]
        if len(keep) != len(rows):
            _save_rejected(keep)
            catalog.append_log("track-unreject", key, vid)
    return ok(song_key=key, video_id=vid, removed=len(rows) - len(keep))


def save_version(song: str, url: str, version: str, meta: dict | None = None, reanalyse=None) -> dict:
    """➕ Save as <version>: the linked version row of the song's base, with
    this video as its karaoke track (status wishlist), then re-analysed."""
    v = versions.norm(version)
    if v == versions.ORIGINAL or (version or "").strip().lower() not in vocab.VERSION:
        return fail("invalid_input", f"version must be one of {', '.join(vocab.VERSION[1:])}.")
    clean, vid, err = _clean_url(url)
    if err:
        return err
    s = resolve(song)
    if not s["success"]:
        return s
    if s["row"] is None:
        return fail("not_in_catalog", "Add the original song to the catalog first.")
    rows = catalog.load_songs()
    base_id = versions.family_key(s["row"])
    base = next((r for r in rows if r["song_id"] == base_id), s["row"])
    existing = versions.find_version(rows, base_id, v)
    if existing:
        r = set_track(existing["song_id"], clean, "main", meta, reanalyse)
        return r | {"created": False} if r["success"] else r
    meta = _meta(clean, meta)
    fields = {"title": base["title"], "version": v, "version_of": base_id, "karaoke_url": clean,
              "karaoke_channel": (meta.get("channel") or "")[:200], "karaoke_locked": "true",
              "status": "wishlist", "added_from": "youtube-link", "confidence": "medium"}
    if str(meta.get("duration_sec") or "").isdigit():
        fields["duration_sec"] = int(meta["duration_sec"])
    r = catalog.catalog_upsert(fields)
    if not r["success"]:
        return r
    job = None
    if reanalyse:
        try:
            job = reanalyse(r["song_id"])
        except Exception as e:
            r["warnings"].append(f"Re-analysis not started: {e}")
    return ok(action="version", created=True, song_id=r["song_id"], row=r["row"],
              display_title=r["display_title"], undo_token="", job=job, warnings=r["warnings"],
              reply=f"Saved {r['display_title']} as a new version ✓ (wishlist)")


def link_item(song: str, url: str, title: str = "") -> dict:
    """A pasted YouTube link, shaped like an alternates result (one metadata call)."""
    clean, vid, err = _clean_url(url)
    if err:
        return err
    s = resolve(song, title)
    if not s["success"]:
        return s
    info = youtube.youtube_info(clean)
    if not info.get("success"):
        return fail(info.get("error_code") or "lookup_failed", f"Couldn't read that video: {info.get('error')}")
    it = {"video_id": vid, "url": clean, "title": info["title"], "channel": info["channel"],
          "channel_key": youtube._channel_key(info.get("channel_url") or ""),
          "duration_sec": info["duration_sec"], "views": None,
          "year": (info.get("upload_date") or "")[:4], "is_short": False, "sources": ["link"]}
    row = s["row"]
    v = versions.detect_version(it["title"], s["title"])
    rows = catalog.load_songs()
    cur = youtube.video_id_from_url(row["karaoke_url"]) if row and row["karaoke_url"] else ""
    out = it | {"version": v, "version_label": versions.label(v),
                "known_channel": _is_known(it, known_channels(rows)), "current": vid == cur,
                "backup": bool(row) and vid in _vids(row)[1:], "hints": hints(it["title"], v),
                "embeddable": cache.embed_status(vid), "n": 0}
    out.pop("channel_key")
    out.pop("is_short")
    return ok(item=out, same_song=youtube.title_score(s["title"], it["title"]) >= SAME_SONG_SCORE)


# --- naming tracks saved before karaoke_alt_labels ------------------------------------------------

OEMBED = "https://www.youtube.com/oembed"


def _video_title(url: str, index: dict[str, str]) -> str:
    """The video's title: the local Anil Chauhan index, else oEmbed (one light
    request), else yt-dlp. "" when YouTube doesn't answer."""
    vid = youtube.video_id_from_url(url)
    if vid in index:
        return index[vid]
    try:
        import requests
        r = requests.get(OEMBED, params={"url": youtube.watch_url(vid), "format": "json"}, timeout=10)
        if r.status_code == 200:
            return r.json().get("title") or ""
    except Exception as e:  # noqa: BLE001 — fall through to yt-dlp
        log(f"[tracks] oembed {vid}: {e!r}")
    info = youtube.youtube_info(url)
    return info.get("title", "") if info.get("success") else ""


def backfill_labels(apply: bool = False, pause: float = 0.3, title_of=None, progress=None) -> dict:
    """Names for main and backup tracks saved before karaoke_alt_labels existed
    ("Lower key −2", "Female Version"...), read from each video's title. Tracks
    that already have a label are skipped; plain tracks stay unnamed (Backup N).
    apply=False only reports. With apply, each song is saved as soon as it's
    looked up, so an interrupted run keeps what it did and a re-run continues."""
    index = {r["video_id"]: r["title"] for r in youtube.load_index()}
    title_of = title_of or (lambda u: _video_title(u, index))
    rows = catalog.load_songs()
    todo = [r for r in rows if r["karaoke_url"] or r["karaoke_alt_urls"]]
    changes, failed, looked, missing = [], [], 0, 0
    for i, row in enumerate(todo, 1):
        urls = ([row["karaoke_url"]] if row["karaoke_url"] else []) + \
            [u for u in row["karaoke_alt_urls"].split(";") if u]
        labels = versions.parse_labels(row["karaoke_alt_labels"])
        new = {}
        for u in urls:
            vid = youtube.video_id_from_url(u)
            if not vid or vid in labels:
                continue
            t = title_of(u)
            looked += 1
            if vid not in index and pause:
                time.sleep(pause)
            if not t:
                missing += 1
                continue
            lbl = versions.track_label(t, row["title"], row["version"])
            if lbl:
                new[vid] = lbl
        if new:
            changes.append({"song_id": row["song_id"], "labels": new})
            if apply:
                cur = catalog.catalog_get(row["song_id"])["row"]
                r = catalog.catalog_upsert({"song_id": row["song_id"], "karaoke_alt_labels":
                                            versions.parse_labels(cur["karaoke_alt_labels"]) | new})
                if not r["success"]:
                    failed.append({"song_id": row["song_id"], "error": r["error"]})
        if progress and (i % 25 == 0 or i == len(todo)):
            progress(f"{i}/{len(todo)} songs, {len(changes)} named")
    return ok(applied=apply, looked_up=looked, no_title=missing, count=len(changes), changes=changes,
              failed=failed)
