"""🔄 Find other tracks (the player's sheet) and song versions: /api/tracks/*.

Same tools as the chat (tracks.py). A song is a catalog song_id or, for a song
outside the catalog, yt:<video id> plus its title. ✅ Use this track on an
outside song saves the track for its "Add to catalog" job, starting that job
(status wishlist) when none is running: the collections/challenge auto-add rule.
"""

import re

from fastapi import APIRouter, Body, Query
from fastapi.responses import JSONResponse

import catalog
import collections_store
import tracks
import versions
from common import is_youtube_url

from . import jobs, similar

router = APIRouter(prefix="/tracks")
YT_KEY_RE = re.compile(r"^yt:[A-Za-z0-9_-]{11}$")


def _fail(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"success": False, "error": message} | extra)


def _key(key: str) -> tuple[str, bool]:
    """(song_id or yt key, in catalog). An outside song added in this run
    counts as its new song_id."""
    key = similar.added_keys.get(key, key)
    if catalog.SONG_ID_RE.match(key or "") and catalog.catalog_get(key).get("found"):
        return key, True
    return key, False


def _bad_key(key: str) -> bool:
    return not (catalog.SONG_ID_RE.match(key or "") or YT_KEY_RE.match(key or ""))


def _meta(body: dict) -> dict:
    d = body.get("duration_sec")
    return {"channel": str(body.get("channel") or "")[:200],
            "duration_sec": d if isinstance(d, int) and not isinstance(d, bool) and 0 < d < 100000 else None,
            "title": str(body.get("video_title") or "")[:300]}


def _reanalyse(song_id: str) -> dict:
    return jobs.start_reanalyse(song_id)


def _row_out(row: dict) -> dict:
    return {"song_id": row["song_id"], "title": versions.display_title(row), "karaoke_url": row["karaoke_url"],
            "karaoke_alt_urls": [u for u in row["karaoke_alt_urls"].split(";") if u],
            "karaoke_alt_labels": versions.parse_labels(row["karaoke_alt_labels"]),
            "karaoke_channel": row["karaoke_channel"], "karaoke_locked": row["karaoke_locked"] == "true",
            "duration_sec": row["duration_sec"], "version": versions.norm(row["version"]),
            "version_label": versions.label(row["version"]) if row["version"] else ""}


def _result(r: dict) -> dict:
    job = r.get("job")
    return {"success": True, "action": r.get("action"), "reply": r.get("reply", ""),
            "undo_token": r.get("undo_token", ""), "job_id": job["job_id"] if job else "",
            "song_id": r.get("song_id", ""), "created": r.get("created", False),
            "row": _row_out(r["row"]) if r.get("row") else None, "warnings": r.get("warnings", [])}


@router.get("")
def get_tracks(key: str = Query(..., max_length=120), title: str = Query("", max_length=200),
               film: str = Query("", max_length=200), version: str = Query("", max_length=20),
               pitch: str = Query("", max_length=10), refresh: bool = Query(False)):
    if _bad_key(key):
        return _fail(400, "key must be a song_id or yt:<video id>.")
    k, in_cat = _key(key)
    if not in_cat and not title.strip():
        return _fail(400, "title is required for a song outside the catalog.")
    r = tracks.alternates(k, version or None, refresh=refresh, title=title.strip(), film=film.strip(), pitch=pitch)
    if not r["success"]:
        return _fail(422 if r["error_code"] == "invalid_input" else 502, r["error"])
    job = jobs.running_for(r["song"]["song_id"]) if r["song"]["song_id"] else jobs.running_for(k)
    return {"success": True, "song": r["song"], "wanted_version": r["wanted_version"],
            "wanted_pitch": r["wanted_pitch"], "results": r["results"],
            "cached": r["cached"], "searched_at": r["searched_at"], "notes": r["notes"],
            "job": {"job_id": job["job_id"], "kind": job["kind"]} if job else None}


@router.get("/resolve")
def resolve(ref: str = Query(..., min_length=1, max_length=200)):
    """open_app(view="tracks", seed=...): the song to open the player on."""
    s = tracks.resolve(ref)
    if not s["success"]:
        return _fail(404, s["error"])
    row = s["row"]
    if not row:
        return _fail(404, f"'{ref}' isn't in the catalog.")
    return {"success": True, "item": {"song_key": row["song_id"], "catalog_id": row["song_id"],
                                      "title": versions.display_title(row), "film": row["film"],
                                      "year": row["year"], "singers": row["singers"], "status": row["status"],
                                      "karaoke_url": row["karaoke_url"], "video_url": "",
                                      "group": "catalog"} | versions.family_out(row, {}),
            "version": s["version"]}


def _need(body: dict) -> tuple[str, str, JSONResponse | None]:
    key, url = str(body.get("key", "")), str(body.get("url", "")).strip()
    if _bad_key(key):
        return "", "", _fail(400, "key must be a song_id or yt:<video id>.")
    if not is_youtube_url(url):
        return "", "", _fail(400, "url must be a YouTube link.")
    return key, url, None


@router.post("/use")
def use(body: dict = Body(...)):
    """✅ Use this track."""
    key, url, err = _need(body)
    if err:
        return err
    k, in_cat = _key(key)
    if in_cat:
        r = tracks.set_track(k, url, "main", _meta(body), reanalyse=_reanalyse)
        return _result(r) if r["success"] else _fail(422, r["error"])
    if not YT_KEY_RE.match(k):
        return _fail(404, "No such song in the catalog.")
    title = str(body.get("title") or "").strip()[:200]
    if not title:
        return _fail(400, "title is required for a song outside the catalog.")
    clean = tracks.youtube.watch_url(tracks.youtube.video_id_from_url(url))
    collections_store.set_pending(k, {"title": title, "film": str(body.get("film") or "")[:200],
                                      "karaoke_url": clean, "chosen_track": clean})
    running = jobs.running_for(k)
    if running:
        return {"success": True, "action": "pending", "job_id": running["job_id"], "undo_token": "",
                "reply": "Saved ✓ It becomes the karaoke track when the add finishes.", "row": None}
    job = collections_store.start_outside_add(k, lambda fields: jobs.start_add(k, fields, None))
    return {"success": True, "action": "adding", "job_id": job["job_id"] if job else "", "undo_token": "",
            "reply": "Adding to catalog with this track… (wishlist)" if job else
            "Saved ✓ It becomes the karaoke track when the add finishes.", "row": None}


@router.post("/backup")
def backup(body: dict = Body(...)):
    """➕ Save as backup."""
    key, url, err = _need(body)
    if err:
        return err
    k, in_cat = _key(key)
    if not in_cat:
        return _fail(409, "Add the song to the catalog first (✅ Use this track does that).")
    r = tracks.set_track(k, url, "backup", _meta(body), reanalyse=_reanalyse)
    return _result(r) if r["success"] else _fail(422, r["error"])


@router.post("/version")
def save_version(body: dict = Body(...)):
    """➕ Save as <version>: creates or updates the linked version row."""
    key, url, err = _need(body)
    if err:
        return err
    k, in_cat = _key(key)
    if not in_cat:
        return _fail(409, "Add the original song to the catalog first.")
    r = tracks.save_version(k, url, str(body.get("version") or ""), _meta(body), reanalyse=_reanalyse)
    return _result(r) if r["success"] else _fail(422, r["error"])


@router.post("/reject")
def reject(body: dict = Body(...)):
    """👎 Bad track: never offered again for this song."""
    key, url, err = _need(body)
    if err:
        return err
    k, _ = _key(key)
    r = tracks.reject(k, url, str(body.get("reason") or ""), str(body.get("title") or ""))
    return {"success": True, "reply": r["reply"], "warnings": r.get("warnings", [])} if r["success"] \
        else _fail(422, r["error"])


@router.post("/unreject")
def unreject(body: dict = Body(...)):
    key, url, err = _need(body)
    if err:
        return err
    k, _ = _key(key)
    r = tracks.unreject(k, url, str(body.get("title") or ""))
    return {"success": True, "removed": r.get("removed", 0)} if r["success"] else _fail(422, r["error"])


@router.post("/undo")
def undo(body: dict = Body(...)):
    token = str(body.get("token") or "")
    if not re.fullmatch(r"[0-9a-f]{16}", token):
        return _fail(400, "Bad undo token.")
    r = tracks.undo(token)
    if not r["success"]:
        return _fail(410 if r["error_code"] == "not_found" else 422, r["error"])
    return {"success": True, "row": _row_out(r["row"]), "reply": f"Restored the previous track for {r['display_title']}"}


@router.post("/link")
def link(body: dict = Body(...)):
    """Paste a link: the video as a result row, with the same three actions."""
    key, url, err = _need(body)
    if err:
        return err
    k, _ = _key(key)
    r = tracks.link_item(k, url, str(body.get("title") or ""))
    if not r["success"]:
        return _fail(422, r["error"])
    return {"success": True, "item": r["item"], "same_song": r["same_song"]}
