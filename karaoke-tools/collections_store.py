"""Named song collections (SCHEMA.md `collections/`): "🚗 Road trip",
"🎤 Next event", "📚 To learn"... Open-ended lists with no date and no feedback.

- collections/index.csv: one row per collection (permanent collection_id slug,
  name, emoji, description, created_on, sort_order, archived).
- collections/items.csv: one row per (collection, song): song_key, position,
  note, added_on, added_from.

Keys are catalog song_ids. An outside song (a YouTube link that isn't in the
catalog) is stored as yt:<video_id> while its "Add to catalog" job runs and is
re-keyed to the new song_id when the job finishes (rekey / on_song_added), the
same way relations are. Its title/film/links live meanwhile in STATE_ROOT
(collection_pending.json), outside the wiki.

All writes take the shared lock (locks.py), replace the whole file atomically
and append a line to log.md. Named collections_store (not collections) so it
never shadows the standard library module.
"""

import json
import re
import subprocess
import sys
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from rapidfuzz import fuzz

import catalog
import locks
import vocab
from common import fail, is_youtube_url, log, ok, state_root

INDEX_REL = "collections/index.csv"
ITEMS_REL = "collections/items.csv"
DEFAULTS = [("🎤", "Next event", "Songs for the next show."),
            ("🚗", "Road trip", "Singalongs for the car."),
            ("📚", "To learn", "Songs to learn and practise.")]
YT_KEY_RE = re.compile(r"^yt:[A-Za-z0-9_-]{11}$")
MAX_NAME, MAX_EMOJI, MAX_DESC, MAX_NOTE = 60, 16, 300, 200
SORTS = ("my", "rating", "energy", "recent")
DEFAULT_SONG_SEC = 270     # same estimate the Event Planner uses for songs with no duration
PENDING_TTL = 30 * 24 * 3600
JOB_GRACE_SEC = 15 * 60    # don't start a second add for the same link within this
ROOT = Path(__file__).resolve().parent

_lock = locks.LOCK


# --- small helpers -----------------------------------------------------------------------

def _clean(text, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _today() -> str:
    return date.today().isoformat()


def fold(text: str) -> str:
    """Lowercase letters and digits only: "🚗 Road trip" and "roadtrip" -> "roadtrip"."""
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", ascii_text.lower())


def _words(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text.lower()))


def key_ok(key: str) -> bool:
    return bool(catalog.SONG_ID_RE.match(key or "") or YT_KEY_RE.match(key or ""))


def label(c: dict) -> str:
    return f"{c['emoji']} {c['name']}".strip()


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# --- files ---------------------------------------------------------------------------------

def _index_path():
    return catalog.wiki_path(INDEX_REL)


def _items_path():
    return catalog.wiki_path(ITEMS_REL)


def _read(path, columns) -> list[dict]:
    return catalog.read_csv(path, columns)


def _save_index(rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: (_int(r["sort_order"]), r["collection_id"]))
    catalog.atomic_write(_index_path(), catalog.render_csv(vocab.COLLECTION_COLUMNS, rows,
                                                           vocab.COLLECTION_NUMERIC))


def _save_items(rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: (r["collection_id"], _int(r["position"])))
    catalog.atomic_write(_items_path(), catalog.render_csv(vocab.COLLECTION_ITEM_COLUMNS, rows,
                                                           vocab.COLLECTION_NUMERIC))


def ensure() -> bool:
    """Create the files on first run, seeded with the three default collections.
    Only when index.csv doesn't exist: deleting every collection later doesn't
    bring them back. Returns True when it seeded."""
    with _lock:
        seeded = False
        if not _index_path().exists():
            rows = [{"collection_id": catalog.slugify(name), "name": name, "emoji": emoji,
                     "description": desc, "created_on": _today(), "sort_order": i + 1,
                     "archived": "false"} for i, (emoji, name, desc) in enumerate(DEFAULTS)]
            _save_index(rows)
            catalog.append_log("collections-seed", INDEX_REL, ", ".join(label(r) for r in rows))
            seeded = True
        if not _items_path().exists():
            _save_items([])
        return seeded


def load() -> tuple[list[dict], list[dict]]:
    """(collections, items), seeding the files on first run."""
    with _lock:
        ensure()
        return (_read(_index_path(), vocab.COLLECTION_COLUMNS),
                _read(_items_path(), vocab.COLLECTION_ITEM_COLUMNS))


def memberships(include_archived: bool = False) -> dict[str, list[str]]:
    """song_key -> [collection_id, ...] in tab order. Read-only: {} before the
    first run (never seeds, so ranking and stats don't create files)."""
    try:
        if not _index_path().exists() or not _items_path().exists():
            return {}
        index = _read(_index_path(), vocab.COLLECTION_COLUMNS)
        items = _read(_items_path(), vocab.COLLECTION_ITEM_COLUMNS)
    except Exception as e:  # a broken file must not break suggestions
        log(f"[collections] unreadable: {e!r}")
        return {}
    order = {c["collection_id"]: _int(c["sort_order"]) for c in index
             if include_archived or c["archived"] != "true"}
    out: dict[str, list[str]] = {}
    for it in items:
        if it["collection_id"] in order:
            out.setdefault(it["song_key"], []).append(it["collection_id"])
    for k in out:
        out[k].sort(key=lambda cid: order[cid])
    return out


def saved_keys() -> set[str]:
    """Song keys in at least one (non-archived) collection, for the ranking."""
    return set(memberships())


# --- outside songs waiting for their catalog add (STATE_ROOT) --------------------------------

def _pending_path():
    return state_root() / "collection_pending.json"


def pending() -> dict:
    try:
        data = json.loads(_pending_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def set_pending(key: str, info: dict) -> None:
    with _lock:
        data = {k: v for k, v in pending().items() if time.time() - v.get("at", 0) < PENDING_TTL}
        old = data.get(key, {})
        data[key] = {"title": _clean(info.get("title") or old.get("title"), 200),
                     "film": _clean(info.get("film") or old.get("film"), 200),
                     "karaoke_url": info.get("karaoke_url") or old.get("karaoke_url", ""),
                     "video_url": info.get("video_url") or old.get("video_url", ""),
                     "job_at": info.get("job_at", old.get("job_at", 0)),
                     "chosen_track": info.get("chosen_track") or old.get("chosen_track", ""),
                     "at": time.time()}
        for u in ("karaoke_url", "video_url", "chosen_track"):
            if data[key][u] and not is_youtube_url(data[key][u]):
                data[key][u] = ""
        _pending_path().parent.mkdir(parents=True, exist_ok=True)
        catalog.atomic_write(_pending_path(), json.dumps(data, ensure_ascii=False))


def drop_pending(key: str) -> None:
    with _lock:
        data = pending()
        if data.pop(key, None) is not None:
            catalog.atomic_write(_pending_path(), json.dumps(data, ensure_ascii=False))


# --- collections ------------------------------------------------------------------------------

def get(cid: str) -> dict | None:
    index, _ = load()
    return next((c for c in index if c["collection_id"] == cid), None)


def _validate(fields: dict, index: list[dict], self_id: str = "") -> tuple[dict, dict]:
    out, errs = {}, {}
    if "name" in fields:
        name = _clean(fields["name"], MAX_NAME + 1)
        if not name:
            errs["name"] = "required."
        elif len(name) > MAX_NAME:
            errs["name"] = f"at most {MAX_NAME} characters."
        elif any(c["name"].lower() == name.lower() and c["collection_id"] != self_id for c in index):
            errs["name"] = "you already have a collection with this name."
        out["name"] = name
    if "emoji" in fields:
        emoji = str(fields["emoji"] or "").strip()
        if len(emoji) > MAX_EMOJI or re.search(r"[\sA-Za-z0-9\"',;]", emoji):
            errs["emoji"] = "one emoji, or empty."
        out["emoji"] = emoji
    if "description" in fields:
        out["description"] = _clean(fields["description"], MAX_DESC)
    if "archived" in fields:
        out["archived"] = "true" if fields["archived"] in (True, "true", "1", 1) else "false"
    return out, errs


def create(name: str, emoji: str = "", description: str = "") -> dict:
    with _lock:
        index, _ = load()
        values, errs = _validate({"name": name, "emoji": emoji, "description": description}, index)
        if errs:
            return fail("validation_failed", "; ".join(f"{k}: {v}" for k, v in errs.items()),
                        field_errors=errs)
        base = catalog.slugify(values["name"])[:50].strip("-") or "collection"
        ids = {c["collection_id"] for c in index}
        cid, n = base, 2
        while cid in ids:
            cid, n = f"{base}-{n}", n + 1
        row = {"collection_id": cid, "created_on": _today(), "archived": "false",
               "sort_order": max([_int(c["sort_order"]) for c in index] or [0]) + 1} | values
        index.append(row)
        _save_index(index)
        catalog.append_log("collection-new", f"collections/{cid}", label(row))
    return ok(collection=row)


def update(cid: str, fields: dict) -> dict:
    with _lock:
        index, _ = load()
        c = next((x for x in index if x["collection_id"] == cid), None)
        if not c:
            return fail("not_found", f"No collection '{cid}'.")
        allowed = {k: v for k, v in (fields or {}).items() if k in ("name", "emoji", "description", "archived")}
        values, errs = _validate(allowed, index, cid)
        if errs:
            return fail("validation_failed", "; ".join(f"{k}: {v}" for k, v in errs.items()),
                        field_errors=errs)
        changed = [k for k, v in values.items() if c[k] != v]
        if changed:
            before = label(c)
            c.update(values)
            _save_index(index)
            catalog.append_log("collection-edit", f"collections/{cid}",
                               ", ".join(changed) + (f" ({before} -> {label(c)})" if before != label(c) else ""))
    return ok(collection=c, changed=changed)


def delete(cid: str) -> dict:
    """Removes the collection and its item rows. Songs stay in the catalog."""
    with _lock:
        index, items = load()
        c = next((x for x in index if x["collection_id"] == cid), None)
        if not c:
            return fail("not_found", f"No collection '{cid}'.")
        kept = [it for it in items if it["collection_id"] != cid]
        _save_index([x for x in index if x["collection_id"] != cid])
        _save_items(kept)
        catalog.append_log("collection-delete", f"collections/{cid}",
                           f"{label(c)} ({len(items) - len(kept)} songs listed; songs kept)")
    return ok(deleted=cid, removed_items=len(items) - len(kept))


def reorder(ids: list) -> dict:
    with _lock:
        index, _ = load()
        if not isinstance(ids, list) or sorted(map(str, ids)) != sorted(c["collection_id"] for c in index):
            return fail("conflict", "The collections changed; reload.")
        pos = {cid: i + 1 for i, cid in enumerate(ids)}
        for c in index:
            c["sort_order"] = pos[c["collection_id"]]
        _save_index(index)
        catalog.append_log("collection-order", INDEX_REL, " ".join(ids))
    return ok()


# --- items ---------------------------------------------------------------------------------------

def _renumber(items: list[dict], cid: str) -> None:
    mine = sorted((it for it in items if it["collection_id"] == cid), key=lambda it: _int(it["position"]))
    for i, it in enumerate(mine):
        it["position"] = i + 1


def add_item(cid: str, key: str, added_from: str = "catalog", note: str = "", position=None,
             added_on: str = "") -> dict:
    """Save a song into a collection (no-op if it's already there). position:
    1-based place to insert at (an Undo puts a song back where it was)."""
    key = (key or "").strip()
    if not key_ok(key):
        return fail("invalid_input", "song_key must be a catalog song_id or yt:<video id>.")
    if added_from not in vocab.COLLECTION_ADDED_FROM:
        return fail("invalid_input", f"added_from must be one of {', '.join(vocab.COLLECTION_ADDED_FROM)}.")
    with _lock:
        index, items = load()
        c = next((x for x in index if x["collection_id"] == cid), None)
        if not c:
            return fail("not_found", f"No collection '{cid}'.")
        have = next((it for it in items if it["collection_id"] == cid and it["song_key"] == key), None)
        if have:
            return ok(added=False, item=have, collection=c)
        mine = [it for it in items if it["collection_id"] == cid]
        pos = len(mine) + 1
        if isinstance(position, int) and not isinstance(position, bool) and 1 <= position <= len(mine):
            pos = position
            for it in mine:
                if _int(it["position"]) >= pos:
                    it["position"] = _int(it["position"]) + 1
        d = added_on if catalog.DATE_RE.match(added_on or "") and catalog._valid_date(added_on) else _today()
        row = {"collection_id": cid, "song_key": key, "position": pos, "note": _clean(note, MAX_NOTE),
               "added_on": d, "added_from": added_from}
        items.append(row)
        _renumber(items, cid)
        _save_items(items)
        catalog.append_log("collection-add", f"collections/{cid}", f"{key} ({added_from})")
    return ok(added=True, item=row, collection=c)


def remove_item(cid: str, key: str) -> dict:
    """Returns the removed row (with its position), so the app can undo."""
    with _lock:
        index, items = load()
        it = next((x for x in items if x["collection_id"] == cid and x["song_key"] == key), None)
        if not it:
            return fail("not_found", "That song isn't in this collection.")
        items.remove(it)
        _renumber(items, cid)
        _save_items(items)
        catalog.append_log("collection-remove", f"collections/{cid}", key)
    return ok(removed=it)


def reorder_items(cid: str, keys: list) -> dict:
    with _lock:
        _, items = load()
        mine = {it["song_key"]: it for it in items if it["collection_id"] == cid}
        if not isinstance(keys, list) or sorted(map(str, keys)) != sorted(mine):
            return fail("conflict", "The collection changed; reload it.")
        for i, k in enumerate(keys):
            mine[k]["position"] = i + 1
        _save_items(items)
        catalog.append_log("collection-order", f"collections/{cid}", f"{len(keys)} songs")
    return ok()


def set_note(cid: str, key: str, note: str) -> dict:
    with _lock:
        _, items = load()
        it = next((x for x in items if x["collection_id"] == cid and x["song_key"] == key), None)
        if not it:
            return fail("not_found", "That song isn't in this collection.")
        note = _clean(note, MAX_NOTE)
        if it["note"] != note:
            it["note"] = note
            _save_items(items)
            catalog.append_log("collection-note", f"collections/{cid}", key)
    return ok(item=it)


def rekey(old_key: str, new_key: str) -> int:
    """An outside song was added: yt:<id> -> its song_id in every collection.
    If a collection already has the song_id, the yt: row is dropped."""
    if not old_key or not new_key or old_key == new_key:
        return 0
    with _lock:
        if not _items_path().exists():
            return 0
        _, items = load()
        n = 0
        for it in [x for x in items if x["song_key"] == old_key]:
            n += 1
            if any(x["collection_id"] == it["collection_id"] and x["song_key"] == new_key for x in items):
                items.remove(it)
                _renumber(items, it["collection_id"])
            else:
                it["song_key"] = new_key
        if n:
            _save_items(items)
            catalog.append_log("collection-rekey", ITEMS_REL, f"{old_key} -> {new_key} ({n} rows)")
        drop_pending(old_key)
        return n


def on_song_added(row: dict) -> int:
    """catalog_upsert hook for a new song: any yt:<id> of its karaoke links
    in a collection now points at the song_id."""
    import youtube
    urls = [row.get("karaoke_url") or ""] + (row.get("karaoke_alt_urls") or "").split(";")
    keys = {"yt:" + youtube.video_id_from_url(u) for u in urls if u and youtube.video_id_from_url(u)}
    return sum(rekey(k, row["song_id"]) for k in keys)


# --- views ------------------------------------------------------------------------------------

ROW_FIELDS = ("film", "year", "singers", "status", "energy", "tempo_class", "my_rating", "voice_type",
              "duration_sec", "my_key_change")


def item_view(it: dict, row: dict | None, info: dict | None, fam: dict | None = None) -> dict:
    import versions
    info = info or {}
    out = {"key": it["song_key"], "song_key": it["song_key"], "catalog_id": row["song_id"] if row else "",
           "title": versions.display_title(row) if row else (info.get("title") or it["song_key"]),
           "karaoke_url": (row["karaoke_url"] if row else "") or info.get("karaoke_url", ""),
           "video_url": info.get("video_url", ""), "group": "catalog" if row else "outside",
           "position": _int(it["position"]), "note": it["note"], "added_on": it["added_on"],
           "added_from": it["added_from"]}
    for k in ROW_FIELDS:
        out[k] = row[k] if row else (info.get(k, "") if k == "film" else "")
    if row:
        out |= versions.family_out(row, fam or {})
    return out


def _sort(items: list[dict], how: str) -> list[dict]:
    if how == "rating":
        return sorted(items, key=lambda x: (-_int(x["my_rating"], 0), x["position"]))
    if how == "energy":
        return sorted(items, key=lambda x: (-_int(x["energy"], 0), x["position"]))
    if how == "recent":
        return sorted(items, key=lambda x: (x["added_on"], x["position"]), reverse=True)
    return sorted(items, key=lambda x: x["position"])


def items_for(cid: str, sort: str = "my", added_keys: dict | None = None) -> list[dict]:
    import versions
    _, items = load()
    songs = catalog.load_songs()
    by_id, fam = {r["song_id"]: r for r in songs}, versions.families(songs)
    info = pending()
    added_keys = added_keys or {}
    out = []
    for it in items:
        if it["collection_id"] != cid:
            continue
        k = it["song_key"]
        row = by_id.get(k) or by_id.get(added_keys.get(k, ""))
        out.append(item_view(it, row, info.get(k), fam))
    return _sort(out, sort if sort in SORTS else "my")


def duration(items: list[dict]) -> tuple[int, bool]:
    total, estimated = 0, False
    for it in items:
        sec = _int(it.get("duration_sec"), 0)
        if not sec:
            sec, estimated = DEFAULT_SONG_SEC, True
        total += sec
    return total, estimated


def summaries(include_archived: bool = True) -> list[dict]:
    """Every collection with its song count and total duration, in tab order."""
    index, items = load()
    by_id = {r["song_id"]: r for r in catalog.load_songs()}
    out = []
    for c in sorted(index, key=lambda x: (_int(x["sort_order"]), x["collection_id"])):
        if c["archived"] == "true" and not include_archived:
            continue
        mine = [{"duration_sec": (by_id.get(it["song_key"]) or {}).get("duration_sec", "")}
                for it in items if it["collection_id"] == c["collection_id"]]
        total, est = duration(mine)
        out.append({"id": c["collection_id"], "name": c["name"], "emoji": c["emoji"],
                    "description": c["description"], "created_on": c["created_on"],
                    "sort_order": _int(c["sort_order"]), "archived": c["archived"] == "true",
                    "count": len(mine), "total_sec": total if mine else 0, "estimated": est})
    return out


def share_text(c: dict, items: list[dict]) -> str:
    """A numbered list with karaoke links, for pasting into a chat."""
    lines = [label(c)]
    for i, it in enumerate(items, 1):
        bits = ", ".join(x for x in (it["film"], it["year"]) if x)
        line = f"{i}. {it['title']}" + (f" ({bits})" if bits else "")
        link = it["karaoke_url"] or it["video_url"]
        if link:
            line += f" · {link}"
        if it["note"]:
            line += f" · {it['note']}"
        lines.append(line)
    if not items:
        lines.append("(no songs yet)")
    return "\n".join(lines)


def to_event(cid: str, name: str = "", date_: str = "", added_keys: dict | None = None) -> dict:
    """A new Event Planner draft whose playlist is this collection, in its order.
    The collection is left as it is."""
    import events
    c = get(cid)
    if not c:
        return fail("not_found", f"No collection '{cid}'.")
    items = items_for(cid, "my", added_keys)
    if not items:
        return fail("invalid_input", "This collection is empty.")
    d = date_ or (date.today() + timedelta(days=7)).isoformat()
    r = events.create({"name": name or c["name"], "date": d})
    if not r["success"]:
        return r
    by_id = {x["song_id"]: x for x in catalog.load_songs()}
    with _lock:
        ev = events.load(r["event_id"])
        for it in items:
            row = by_id.get(it["catalog_id"])
            if row:
                ev["songs"].append(events.new_entry(row["song_id"], row))
            else:
                ev["songs"].append(events.new_entry(it["key"], None, it["title"], it["film"],
                                                    it["karaoke_url"] or it["video_url"]))
        events.save(ev, f"playlist from collection {cid} ({len(items)} songs)")
    return ok(event_id=r["event_id"], songs=len(items), date=d)


# --- chat tools -------------------------------------------------------------------------------

def resolve(query: str, include_archived: bool = True) -> dict:
    """Fuzzy collection name: "roadtrip", "road trip", "🚗" -> 🚗 Road trip.
    ok(found=True, collection) on a clear match; otherwise found=False with
    ambiguous and candidates (never a guess)."""
    q = (query or "").strip()
    index, _ = load()
    pool = [c for c in index if include_archived or c["archived"] != "true"]
    if not q:
        return ok(found=False, ambiguous=False, candidates=[label(c) for c in pool])
    for c in pool:
        if q == c["collection_id"] or (c["emoji"] and q == c["emoji"]):
            return ok(found=True, collection=c)
    exact = [c for c in pool if fold(q) and fold(q) == fold(c["name"])]
    if len(exact) == 1:
        return ok(found=True, collection=exact[0])
    qw = _words(q)
    scored = []
    for c in pool:
        nw = _words(c["name"])
        s = max(fuzz.ratio(qw, nw), fuzz.ratio(fold(q), fold(c["name"])),
                fuzz.partial_ratio(qw, nw) if len(qw) >= 4 else 0)
        scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    if scored and scored[0][0] >= 85 and (len(scored) == 1 or scored[1][0] < scored[0][0] - 10):
        return ok(found=True, collection=scored[0][1])
    close = [label(c) for s, c in scored if s >= 60]
    return ok(found=False, ambiguous=len(close) > 1, candidates=close or [label(c) for c in pool])


def _need(name: str):
    r = resolve(name)
    if r["found"]:
        return r["collection"], None
    if r["ambiguous"]:
        return None, fail("ambiguous", f"'{name}' matches more than one collection; which one?",
                          candidates=r["candidates"])
    return None, fail("not_found", f"No collection matches '{name}'.", candidates=r["candidates"])


def _resolve_song(song: str) -> dict:
    """A catalog song by song_id or title, or a YouTube link (catalog or outside)."""
    import youtube
    song = (song or "").strip()
    if not song:
        return fail("invalid_input", "song must be a title or a YouTube link.")
    if is_youtube_url(song):
        vid = youtube.video_id_from_url(song)
        if not vid:
            return fail("invalid_url", "That YouTube link isn't a video.")
        for r in catalog.load_songs():
            links = [r["karaoke_url"]] + [u for u in r["karaoke_alt_urls"].split(";") if u]
            if any(youtube.video_id_from_url(u) == vid for u in links if u):
                return ok(key=r["song_id"], row=r, outside=False)
        return ok(key=f"yt:{vid}", row=None, outside=True, url=youtube.watch_url(vid))
    rows = catalog.load_songs()
    if catalog.SONG_ID_RE.match(song):
        hit = next((r for r in rows if r["song_id"] == song), None)
        if hit:
            return ok(key=hit["song_id"], row=hit, outside=False)
    same = [r for r in rows if _words(r["title"]) == _words(song) and r["status"] != "retired"]
    if len(same) == 1:
        return ok(key=same[0]["song_id"], row=same[0], outside=False)
    cands = lambda rs: [f"{r['title']} ({', '.join(x for x in (r['film'], r['year']) if x)}) [{r['song_id']}]"
                        for r in rs]
    if len(same) > 1:
        return fail("ambiguous", f"Several catalog songs are called '{song}'; give the song_id.",
                    candidates=cands(same))
    g = catalog.catalog_get(song)
    m = g.get("matches") or []
    if m and m[0]["score"] >= 90 and (len(m) == 1 or m[1]["score"] < m[0]["score"] - 5):
        row = next(r for r in rows if r["song_id"] == m[0]["song_id"])
        return ok(key=row["song_id"], row=row, outside=False)
    by_id = {r["song_id"]: r for r in rows}
    return fail("ambiguous" if m and m[0]["score"] >= 70 else "not_found",
                f"No clear catalog match for '{song}'. Give the song_id, or a YouTube link for a song "
                "outside the catalog.", candidates=cands([by_id[x["song_id"]] for x in m[:5]]))


def _spawn_add(key: str, fields: dict) -> dict:
    """Start the Mini App's "Add to catalog" job in its own process (the chat
    tool returns at once; the job re-keys the collections when it finishes)."""
    logf = state_root() / "add_jobs.log"
    logf.parent.mkdir(parents=True, exist_ok=True)
    with open(logf, "a", encoding="utf-8") as out:
        subprocess.Popen([sys.executable, "-m", "app.add_job", key, json.dumps(fields, ensure_ascii=False)],
                         cwd=str(ROOT), stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                         start_new_session=True)
    return {"spawned": True}


def start_outside_add(key: str, start):
    """Start the catalog add for an outside song (status wishlist) with
    start(fields), unless one started for this key in the last 15 minutes (from
    the chat or the app). Returns what start returned, or None."""
    info = pending().get(key) or {}
    if time.time() - info.get("job_at", 0) < JOB_GRACE_SEC or not info.get("title"):
        return None
    fields = {"title": info["title"], "film": info.get("film", ""), "status": "wishlist"}
    if info.get("chosen_track"):  # picked by hand in the player: it's the karaoke track, locked
        fields |= {"karaoke_url": info["chosen_track"], "karaoke_locked": "true"}
    elif info.get("karaoke_url"):
        fields["karaoke_url"] = info["karaoke_url"]
    set_pending(key, {"job_at": time.time()})
    return start(fields)


def tool_list() -> dict:
    return ok(collections=summaries())


def tool_show(name: str) -> dict:
    c, err = _need(name)
    if err:
        return err
    items = items_for(c["collection_id"])
    total, est = duration(items)
    keep = ("position", "song_key", "title", "film", "year", "singers", "status", "my_rating", "energy",
            "note", "added_on", "karaoke_url")
    return ok(collection={"id": c["collection_id"], "name": c["name"], "emoji": c["emoji"],
                          "description": c["description"], "archived": c["archived"] == "true",
                          "count": len(items), "total_min": round(total / 60), "estimated": est},
              items=[{k: it[k] for k in keep} | {"adding": it["group"] == "outside"} for it in items],
              text=share_text(c, items))


def tool_add(name: str, song: str) -> dict:
    c, err = _need(name)
    if err:
        return err
    s = _resolve_song(song)
    if not s["success"]:
        return s
    adding = False
    if s["outside"]:
        import youtube
        info = pending().get(s["key"]) or {}
        if not info.get("title"):
            yi = youtube.youtube_info(s["url"])
            if not yi.get("success"):
                return fail(yi.get("error_code") or "lookup_failed",
                            f"Couldn't read that YouTube video: {yi.get('error')}")
            title, film = youtube.parse_song_title(yi["title"])
            info = {"title": title or yi["title"], "film": film}
        set_pending(s["key"], info | {"karaoke_url": s["url"]})
    r = add_item(c["collection_id"], s["key"], "chat")
    if not r["success"]:
        return r
    if s["outside"]:
        adding = start_outside_add(s["key"], lambda fields: _spawn_add(s["key"], fields)) is not None
    title = s["row"]["title"] if s["row"] else pending().get(s["key"], {}).get("title", s["key"])
    note = "already there" if not r["added"] else "saved"
    return ok(added=r["added"], collection=label(c), song_key=s["key"], title=title,
              outside=s["outside"], adding_to_catalog=adding,
              reply=f"{title} → {label(c)} ({note})" + (" · adding it to the catalog (wishlist)" if adding else ""))


def tool_remove(name: str, song: str) -> dict:
    c, err = _need(name)
    if err:
        return err
    items = items_for(c["collection_id"])
    song = (song or "").strip()
    hit = None
    if is_youtube_url(song):
        s = _resolve_song(song)
        if s["success"]:
            hit = next((it for it in items if it["key"] == s["key"]), None)
    else:
        hit = next((it for it in items if song in (it["key"], it["catalog_id"])), None) or \
            next(iter([it for it in items if _words(it["title"]) == _words(song)][:1]), None)
        if not hit and items:
            scored = sorted(((fuzz.WRatio(song.lower(), it["title"].lower()), it) for it in items),
                            key=lambda x: -x[0])
            if scored[0][0] >= 85 and (len(scored) == 1 or scored[1][0] < scored[0][0] - 5):
                hit = scored[0][1]
    if not hit:
        return fail("not_found", f"'{song}' isn't in {label(c)}.", candidates=[it["title"] for it in items])
    r = remove_item(c["collection_id"], hit["key"])
    if not r["success"]:
        return r
    return ok(removed=hit["title"], collection=label(c), song_key=hit["key"],
              reply=f"Removed {hit['title']} from {label(c)} (the song stays in the catalog)")


def tool_create(name: str, emoji: str = "") -> dict:
    r = create(name, emoji)
    if not r["success"]:
        return r
    return r | {"reply": f"Created {label(r['collection'])}"}


def tool_rename(old: str, new: str, emoji: str | None = None) -> dict:
    c, err = _need(old)
    if err:
        return err
    fields = {"name": new} if (new or "").strip() else {}
    if emoji is not None and emoji != "":
        fields["emoji"] = emoji
    if not fields:
        return fail("invalid_input", "Give the new name (and/or emoji).")
    before = label(c)
    r = update(c["collection_id"], fields)
    if not r["success"]:
        return r
    return r | {"reply": f"Renamed {before} → {label(r['collection'])}"}
