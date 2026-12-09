"""Daily challenge API for the Mini App's Challenge tab."""

from datetime import date, timedelta

from fastapi import APIRouter, Header, HTTPException, Query

import catalog
import challenge
import feedback
import versions

from . import similar

router = APIRouter(prefix="/challenge")
SHOW_DAYS = 7


def recent_dates() -> list[str]:
    """Challenges of the last 7 days (plus the latest, whenever it was), newest first."""
    all_dates = challenge.dates()
    cutoff = (date.today() - timedelta(days=SHOW_DAYS)).isoformat()
    out = [d for d in all_dates if d >= cutoff]
    return out or all_dates[:1]


def view(ch: dict) -> dict:
    songs = catalog.load_songs()
    by_id, fam = {r["song_id"]: r for r in songs}, versions.families(songs)
    rel = feedback.load_relations()
    pr = challenge.progress(ch, songs)
    marks = {i["song_key"]: i for i in pr["items"]}
    items = []
    for p in ch["picks"]:
        row = by_id.get(marks[p["song_key"]]["catalog_id"]) or by_id.get(similar.added_keys.get(p["song_key"], ""))
        it = {"group": "catalog" if row else "outside", "section": p["section"], "song_key": p["song_key"],
              "catalog_id": row["song_id"] if row else "", "title": versions.display_title(row) if row else p["title"],
              "film": (row or p)["film"], "karaoke_url": (row["karaoke_url"] if row else "") or p["karaoke_url"],
              "video_url": p.get("original_url", ""), "karaoke": "found", "reasons": p["reason"],
              "refresh": p.get("refresh", False), "seed_key": p.get("seed_key", ""),
              "seed_title": p.get("seed_title", ""), "rated": marks[p["song_key"]]["rated"]}
        for k in ("year", "singers", "status", "energy", "tempo_class", "my_rating", "my_key_change"):
            it[k] = row[k] if row else ""
        if row:
            it |= versions.family_out(row, fam)
        it["liked"] = bool(it["seed_key"]) and any(feedback.is_liked(it["seed_key"], k, rel)
                                                    for k in {p["song_key"], it["catalog_id"]} if k)
        items.append(it)
    return {"success": True, "date": ch["date"], "dates": recent_dates(), "items": items,
            "progress": {k: pr[k] for k in ("rated", "total", "added")},
            "seeds": (ch.get("settings") or {}).get("seed_titles", [])}


def summary(today_only: bool = True) -> dict | None:
    """For the Home badge: the latest challenge and how many picks aren't rated yet."""
    ds = challenge.dates()
    if not ds:
        return None
    ch = challenge.load(ds[0])
    if not ch:
        return None
    pr = challenge.progress(ch)
    return {"date": ch["date"], "unrated": pr["total"] - pr["rated"], "total": pr["total"]}


def _mark(act, ch_date: str):
    if act is not None:
        act["challenge"] = ch_date


@router.get("")
def get_challenge(date_: str = Query("", alias="date", max_length=10), x_app_session: str = Header(default="")):
    from .main import _act
    day = date_.strip() or (challenge.dates() or [""])[0]
    if not day:
        return {"success": True, "date": "", "dates": [], "items": [], "progress": {"rated": 0, "total": 0, "added": 0},
                "empty": True}
    if not challenge.DATE_RE.match(day):
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD.")
    ch = challenge.load(day)
    if not ch:
        raise HTTPException(status_code=404, detail=f"No challenge on {day}.")
    _mark(_act(x_app_session), day)
    return view(ch)


@router.post("/build")
def build(x_app_session: str = Header(default="")):
    """Today's challenge, built now if it doesn't exist yet (not sent to the chat)."""
    from .main import _act
    r = challenge.challenge_build()
    if not r["success"]:
        raise HTTPException(status_code=400, detail=r["error"])
    _mark(_act(x_app_session), r["challenge"]["date"])
    return view(r["challenge"]) | {"warnings": r.get("warnings", [])}
