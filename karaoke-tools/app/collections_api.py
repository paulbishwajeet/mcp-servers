"""Collections API for the Mini App (spec §5B): the 📁 save sheet, the
Collections tab, one collection's page, Turn into event and Copy as text.

Every change is written to collections/*.csv straight away (collections_store),
so the chat tools see the same lists. Saving an outside song (yt:<video id>)
stores it at once and starts the usual "Add to catalog" job (status wishlist);
the job re-keys the entry to the new song_id when it finishes.
"""

from fastapi import APIRouter, Body, Header, Query
from fastapi.responses import JSONResponse

import catalog
import collections_store as cs
from common import is_youtube_url

from . import jobs, similar

router = APIRouter(prefix="/collections")


def _fail(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"success": False, "error": message} | extra)


def _from(r: dict, status_by_code: dict | None = None) -> JSONResponse:
    codes = {"not_found": 404, "conflict": 409, "validation_failed": 422} | (status_by_code or {})
    return _fail(codes.get(r.get("error_code"), 400), r["error"],
                 **({"field_errors": r["field_errors"]} if r.get("field_errors") else {}))


def overview() -> dict:
    return {"success": True, "collections": cs.summaries(), "membership": cs.memberships()}


def _view(cid: str, sort: str) -> dict:
    c = cs.get(cid)
    if not c:
        return None
    items = cs.items_for(cid, sort, similar.added_keys)
    for it in items:
        job = jobs.running_for(it["key"]) if it["group"] == "outside" else None
        it["job_id"] = job["job_id"] if job else ""
    total, est = cs.duration(items)
    return {"success": True, "collection": next(x for x in cs.summaries() if x["id"] == cid),
            "sort": sort if sort in cs.SORTS else "my", "items": items,
            "total_sec": total if items else 0, "estimated": est, "membership": cs.memberships()}


# --- list ------------------------------------------------------------------------------------

@router.get("")
def list_collections():
    return overview()


@router.post("")
def create(body: dict = Body(...)):
    r = cs.create(str(body.get("name", "")), str(body.get("emoji", "")), str(body.get("description", "")))
    if not r["success"]:
        return _from(r)
    return overview() | {"created": r["collection"]["collection_id"]}


@router.put("/order")
def reorder(body: dict = Body(...)):
    r = cs.reorder(body.get("ids"))
    return overview() if r["success"] else _from(r)


# --- one collection ------------------------------------------------------------------------------

@router.get("/{cid}")
def get_collection(cid: str, sort: str = Query("my", max_length=10)):
    v = _view(cid, sort)
    return v if v else _fail(404, "No such collection.")


@router.put("/{cid}")
def update(cid: str, body: dict = Body(...)):
    r = cs.update(cid, body.get("fields") or {})
    return overview() if r["success"] else _from(r)


@router.delete("/{cid}")
def delete(cid: str):
    r = cs.delete(cid)
    return overview() | {"removed_items": r["removed_items"]} if r["success"] else _from(r)


@router.post("/{cid}/items")
def add_item(cid: str, body: dict = Body(...), x_app_session: str = Header(default="")):
    """Save a song: {song_key, added_from, title?, film?, karaoke_url?,
    video_url?} (+ note/position/added_on when undoing a removal)."""
    key = str(body.get("song_key", "")).strip()
    key = similar.added_keys.get(key, key)  # an outside song added earlier in this run
    if not cs.key_ok(key):
        return _fail(400, "song_key must be a catalog song_id or yt:<video id>.")
    outside = bool(cs.YT_KEY_RE.match(key))
    if not outside and not catalog.catalog_get(key).get("found"):
        return _fail(404, "No such song in the catalog.")
    if outside:
        links = {u: str(body.get(u) or "") for u in ("karaoke_url", "video_url")}
        if any(v and not is_youtube_url(v) for v in links.values()):
            return _fail(400, "Links must be YouTube links.")
        title = str(body.get("title") or "").strip()
        if not title and not (cs.pending().get(key) or {}).get("title"):
            return _fail(400, "title is needed for a song outside the catalog.")
        cs.set_pending(key, {"title": title, "film": str(body.get("film") or "")} | links)
    r = cs.add_item(cid, key, str(body.get("added_from") or "catalog"), str(body.get("note") or ""),
                    body.get("position"), str(body.get("added_on") or ""))
    if not r["success"]:
        return _from(r)
    job_id = ""
    if outside:
        running = jobs.running_for(key)
        if running:
            job_id = running["job_id"]
        else:
            job = cs.start_outside_add(key, lambda fields: jobs.start_add(key, fields, None))
            job_id = job["job_id"] if job else ""
    from .main import _act
    a = _act(x_app_session)
    if a is not None and r["added"]:
        a["collected"].add((cid, key))
    return {"success": True, "added": r["added"], "song_key": key, "job_id": job_id,
            "collection": cs.label(r["collection"]), "membership": cs.memberships()}


@router.delete("/{cid}/items/{key}")
def remove_item(cid: str, key: str):
    r = cs.remove_item(cid, key)
    if not r["success"]:
        return _from(r)
    return {"success": True, "removed": r["removed"], "membership": cs.memberships()}


@router.put("/{cid}/items/{key}/note")
def set_note(cid: str, key: str, body: dict = Body(...)):
    r = cs.set_note(cid, key, str(body.get("note") or ""))
    return {"success": True, "note": r["item"]["note"]} if r["success"] else _from(r)


@router.put("/{cid}/order")
def reorder_items(cid: str, body: dict = Body(...), sort: str = Query("my", max_length=10)):
    r = cs.reorder_items(cid, body.get("keys"))
    return _view(cid, sort) if r["success"] else _from(r)


@router.post("/{cid}/event")
def to_event(cid: str, body: dict = Body(default={})):
    """Turn into event: a new Event Planner draft with these songs, same order."""
    r = cs.to_event(cid, str((body or {}).get("name") or ""), str((body or {}).get("date") or ""),
                    similar.added_keys)
    if not r["success"]:
        return _from(r) if r.get("error_code") != "validation_failed" else \
            _fail(422, r["error"], field_errors=r.get("field_errors", {}))
    return {"success": True, "event_id": r["event_id"], "songs": r["songs"], "date": r["date"]}


@router.get("/{cid}/text")
def as_text(cid: str):
    c = cs.get(cid)
    if not c:
        return _fail(404, "No such collection.")
    return {"success": True, "text": cs.share_text(c, cs.items_for(cid, "my", similar.added_keys))}
