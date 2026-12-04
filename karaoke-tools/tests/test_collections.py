"""Collections (SCHEMA.md `collections/`, spec §5B), offline: the CSV files and
the shared lock, seeding the defaults once, create/rename/archive/delete,
items (add/remove/reorder/note, one song in several collections), outside
songs (save -> add job -> yt: re-keyed to the song_id), fuzzy names, the API
behind initData, Turn into event, the chat tools, ranking and stats.
The Play-all queue logic is tested in tests/js/player.test.js."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

import appstart
import cache
import catalog
import collections_store as cs
import events
import locks
import server
import suggest
import vocab
import youtube
from app import jobs, main, similar
from test_app import HEADERS

OUT = "yt:outsideAAA1"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    similar.added_keys.clear()
    jobs._jobs.clear()
    main._activity.clear()
    monkeypatch.setenv("APP_URL", "https://kg.example.ts.net")


@pytest.fixture
def client(wiki, telegram):
    return TestClient(main.app)


def add(**row):
    r = catalog.catalog_upsert(row)
    assert r["success"], r
    return r["song_id"]


@pytest.fixture
def songs(wiki):
    return {
        "pal": add(title="Pal Pal Dil Ke Paas", film="Blackmail", year=1973, singers="Kishore Kumar",
                   energy=2, tempo_class="slow", status="ready", my_rating=9, rated_on="2026-11-01",
                   duration_sec=250, karaoke_url="https://www.youtube.com/watch?v=pw6r-izZArA"),
        "chain": add(title="O Mere Dil Ke Chain", film="Mere Jeevan Saathi", year=1972, energy=2,
                     status="wishlist", duration_sec=270),
        "aaj": add(title="Aaj Ki Raat", film="Don", year=1978, energy=5, tempo_class="fast", status="ready",
                   my_rating=6, rated_on="2026-11-01"),
    }


def ids():
    return [c["collection_id"] for c in cs.load()[0]]


def items(cid):
    return [(it["song_key"], it["position"]) for it in cs.load()[1] if it["collection_id"] == cid]


# --- files, lock, seeding ----------------------------------------------------------------------

def test_seeds_the_three_defaults_once(wiki):
    assert not (wiki / cs.INDEX_REL).exists()
    assert cs.memberships() == {}, "reading for ranking never creates files"
    assert not (wiki / cs.INDEX_REL).exists()
    assert ids() == ["next-event", "road-trip", "to-learn"]
    index = cs.load()[0]
    assert [cs.label(c) for c in index] == ["🎤 Next event", "🚗 Road trip", "📚 To learn"]
    for cid in ids():
        assert cs.delete(cid)["success"]
    assert ids() == [], "deleting every collection doesn't bring the defaults back"
    assert (wiki / "log.md").read_text().count("collections-seed") == 1


def test_csv_format_matches_schema(wiki, songs):
    cs.add_item("road-trip", songs["pal"], "similar", note='sing "low", -2')
    index_text = (wiki / cs.INDEX_REL).read_text()
    items_text = (wiki / cs.ITEMS_REL).read_text()
    assert index_text.splitlines()[0] == ",".join(vocab.COLLECTION_COLUMNS)
    assert items_text.splitlines()[0] == ",".join(vocab.COLLECTION_ITEM_COLUMNS)
    assert '"road-trip","🚗","Road trip","Singalongs for the car."' not in index_text  # column order
    assert '"road-trip","Road trip","🚗","Singalongs for the car.",' in index_text
    assert ',2,"false"' in index_text, "sort_order bare, text quoted"
    line = items_text.splitlines()[1]
    assert line.startswith(f'"road-trip","{songs["pal"]}",1,"sing ""low"", -2",')
    assert line.endswith(',"similar"')
    log = (wiki / "log.md").read_text()
    assert f"| collection-add | collections/road-trip | {songs['pal']} (similar)" in log


def test_writes_wait_for_the_shared_lock(wiki, songs):
    cs.ensure()
    done = []
    with locks.LOCK:
        t = threading.Thread(target=lambda: done.append(cs.add_item("road-trip", songs["pal"])["success"]))
        t.start()
        time.sleep(0.2)
        assert done == [], "another thread can't write while the lock is held"
        assert items("road-trip") == []
    t.join(5)
    assert done == [True] and items("road-trip") == [(songs["pal"], "1")]


# --- collections --------------------------------------------------------------------------------

def test_create_rename_archive_delete_leaves_songs_alone(wiki, songs):
    before = (wiki / "catalog/songs.csv").read_bytes()
    r = cs.create("Rainy evening", "🌧️")
    assert r["success"] and r["collection"]["collection_id"] == "rainy-evening"
    assert r["collection"]["sort_order"] == 4
    assert cs.create("rainy EVENING")["error_code"] == "validation_failed", "names are unique"
    assert cs.create("", "🎤")["field_errors"] == {"name": "required."}
    assert "emoji" in cs.create("Bad", "abc")["field_errors"]
    cs.add_item("rainy-evening", songs["pal"])
    cs.add_item("rainy-evening", songs["chain"])
    r = cs.update("rainy-evening", {"name": "Monsoon", "emoji": "🌊"})
    assert r["success"] and r["collection"]["collection_id"] == "rainy-evening", "the id is permanent"
    assert cs.get("rainy-evening")["name"] == "Monsoon"
    cs.update("rainy-evening", {"archived": True})
    assert cs.get("rainy-evening")["archived"] == "true"
    assert cs.memberships() == {}, "archived collections don't count"
    assert set(cs.memberships(include_archived=True)) == {songs["pal"], songs["chain"]}
    r = cs.delete("rainy-evening")
    assert r["success"] and r["removed_items"] == 2
    assert cs.get("rainy-evening") is None and items("rainy-evening") == []
    assert (wiki / "catalog/songs.csv").read_bytes() == before, "songs are never touched"
    log = (wiki / "log.md").read_text()
    assert "collection-new" in log and "collection-edit" in log and "collection-delete" in log


def test_reorder_collections(wiki):
    assert cs.reorder(["to-learn", "next-event", "road-trip"])["success"]
    assert ids() == ["to-learn", "next-event", "road-trip"]
    assert cs.reorder(["to-learn"])["error_code"] == "conflict"


# --- items --------------------------------------------------------------------------------------

def test_add_remove_reorder_note(wiki, songs):
    pal, chain, aaj = songs["pal"], songs["chain"], songs["aaj"]
    for k in (pal, chain, aaj):
        assert cs.add_item("road-trip", k, "similar")["added"]
    assert cs.add_item("road-trip", pal)["added"] is False, "a song is once per collection"
    assert items("road-trip") == [(pal, "1"), (chain, "2"), (aaj, "3")]
    assert cs.add_item("road-trip", "Not A Key!")["error_code"] == "invalid_input"
    assert cs.add_item("road-trip", pal, "somewhere")["error_code"] == "invalid_input"
    assert cs.add_item("nope", pal)["error_code"] == "not_found"

    assert cs.reorder_items("road-trip", [aaj, pal, chain])["success"]
    assert items("road-trip") == [(aaj, "1"), (pal, "2"), (chain, "3")]
    assert cs.reorder_items("road-trip", [aaj, pal])["error_code"] == "conflict"

    assert cs.set_note("road-trip", pal, "  in  C, -2  ")["item"]["note"] == "in C, -2"
    removed = cs.remove_item("road-trip", pal)["removed"]
    assert items("road-trip") == [(aaj, "1"), (chain, "2")]
    # Undo puts it back where it was, with its note and date.
    assert cs.add_item("road-trip", pal, removed["added_from"], removed["note"], int(removed["position"]),
                       "2026-01-02")["success"]
    assert items("road-trip") == [(aaj, "1"), (pal, "2"), (chain, "3")]
    it = next(x for x in cs.load()[1] if x["song_key"] == pal)
    assert it["note"] == "in C, -2" and it["added_on"] == "2026-01-02"


def test_one_song_in_several_collections(wiki, songs):
    pal = songs["pal"]
    cs.add_item("to-learn", pal)
    cs.add_item("road-trip", pal)
    cs.add_item("next-event", pal)
    assert cs.memberships()[pal] == ["next-event", "road-trip", "to-learn"], "in tab order"
    cs.remove_item("road-trip", pal)
    assert cs.memberships()[pal] == ["next-event", "to-learn"]


def test_sorting_and_duration(wiki, songs):
    for k in (songs["chain"], songs["aaj"], songs["pal"]):
        cs.add_item("road-trip", k)
    titles = lambda how: [it["title"] for it in cs.items_for("road-trip", how)]
    assert titles("my") == ["O Mere Dil Ke Chain", "Aaj Ki Raat", "Pal Pal Dil Ke Paas"]
    assert titles("rating") == ["Pal Pal Dil Ke Paas", "Aaj Ki Raat", "O Mere Dil Ke Chain"]
    assert titles("energy")[0] == "Aaj Ki Raat"
    s = next(c for c in cs.summaries() if c["id"] == "road-trip")
    assert s["count"] == 3 and s["total_sec"] == 250 + 270 + cs.DEFAULT_SONG_SEC and s["estimated"]


# --- outside songs --------------------------------------------------------------------------------

def _fake_pipeline(monkeypatch):
    import audio
    import lookup
    import lyrics
    monkeypatch.setattr(lookup, "song_lookup", lambda t, f="", y="": {"success": True, "found": False})
    monkeypatch.setattr(cache, "karaoke_many", lambda songs_: [None])
    monkeypatch.setattr(youtube, "youtube_fetch_audio", lambda url: {"success": False, "error": "offline"})
    monkeypatch.setattr(audio, "analyze_audio", lambda p: {"success": False, "error": "offline"})
    monkeypatch.setattr(lyrics, "lyrics_search", lambda *a: {"success": True, "found": False})


def wait_job(client, job_id):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job_id}", headers=HEADERS).json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job still running")


def test_outside_song_is_saved_at_once_then_added_and_rekeyed(client, songs, monkeypatch):
    _fake_pipeline(monkeypatch)
    started = threading.Event()
    real_start = jobs.start_add

    def slow_start(key, fields, rating):
        started.set()
        return real_start(key, fields, rating)

    monkeypatch.setattr(jobs, "start_add", slow_start)
    body = {"song_key": OUT, "added_from": "similar", "title": "Chalte Chalte", "film": "Chalte Chalte",
            "karaoke_url": "https://www.youtube.com/watch?v=karaokeCC01",
            "video_url": "https://www.youtube.com/watch?v=outsideAAA1"}
    r = client.post("/api/collections/road-trip/items", headers=HEADERS, json=body).json()
    assert r["success"] and r["added"] and r["job_id"] and started.is_set()
    assert r["membership"][OUT] == ["road-trip"], "saved straight away under its yt: key"
    # Saving it again elsewhere doesn't start a second add.
    r2 = client.post("/api/collections/to-learn/items", headers=HEADERS, json=body).json()
    assert r2["job_id"] in ("", r["job_id"])
    job = wait_job(client, r["job_id"])
    assert job["status"] == "done", job
    sid = job["song_id"]
    row = catalog.catalog_get(sid)["row"]
    assert row["status"] == "wishlist" and row["title"] == "Chalte Chalte"
    assert row["karaoke_url"].endswith("karaokeCC01")
    assert items("road-trip") == [(sid, "1")] and items("to-learn") == [(sid, "1")], "re-keyed everywhere"
    assert OUT not in cs.pending()
    assert any(s["step"] == "collections" for s in job["steps"])
    view = client.get("/api/collections/road-trip", headers=HEADERS).json()
    assert view["items"][0]["catalog_id"] == sid and view["items"][0]["status"] == "wishlist"


def test_outside_song_shows_with_its_title_while_adding(client, songs, monkeypatch):
    monkeypatch.setattr(jobs, "start_add", lambda key, fields, rating: {"job_id": "abcdefabcdef"})
    client.post("/api/collections/road-trip/items", headers=HEADERS, json={
        "song_key": OUT, "added_from": "challenge", "title": "Chalte Chalte", "film": "Chalte Chalte",
        "video_url": "https://www.youtube.com/watch?v=outsideAAA1"})
    it = client.get("/api/collections/road-trip", headers=HEADERS).json()["items"][0]
    assert it["title"] == "Chalte Chalte" and it["group"] == "outside" and it["catalog_id"] == ""
    assert it["video_url"].endswith("outsideAAA1")
    bad = client.post("/api/collections/road-trip/items", headers=HEADERS, json={"song_key": "yt:outsideBBB2"})
    assert bad.status_code == 400, "an outside song needs a title"
    bad = client.post("/api/collections/road-trip/items", headers=HEADERS, json={
        "song_key": "yt:outsideBBB2", "title": "X", "video_url": "https://evil.example/x"})
    assert bad.status_code == 400


def test_agent_adding_the_song_rekeys_too(wiki, songs):
    cs.set_pending(OUT, {"title": "Chalte Chalte"})
    cs.add_item("road-trip", OUT, "chat")
    sid = add(title="Chalte Chalte", film="Chalte Chalte", year=1976,
              karaoke_url="https://www.youtube.com/watch?v=outsideAAA1")
    assert items("road-trip") == [(sid, "1")]
    # Already there under its song_id: the yt: row is dropped, not duplicated.
    cs.add_item("to-learn", sid)
    cs.add_item("to-learn", "yt:outsideBBB2")
    assert cs.rekey("yt:outsideBBB2", sid) == 1
    assert items("to-learn") == [(sid, "1")]


def test_chat_add_of_a_youtube_link_starts_the_add(wiki, songs, monkeypatch):
    monkeypatch.setattr(youtube, "youtube_info", lambda url: {
        "success": True, "title": "Chalte Chalte (Title Song) | Chalte Chalte | Kishore Kumar"})
    spawned = []
    monkeypatch.setattr(cs, "_spawn_add", lambda key, fields: spawned.append((key, fields)) or {"spawned": True})
    r = server.TOOLS["collection_add"]("roadtrip", "https://youtu.be/outsideAAA1")
    assert r["success"] and r["outside"] and r["adding_to_catalog"], r
    assert r["song_key"] == OUT and items("road-trip") == [(OUT, "1")]
    assert spawned and spawned[0][0] == OUT and spawned[0][1]["status"] == "wishlist"
    assert spawned[0][1]["title"].startswith("Chalte Chalte")
    # Again within 15 minutes: no second add job.
    r = server.TOOLS["collection_add"]("to learn", "https://www.youtube.com/watch?v=outsideAAA1")
    assert r["success"] and not r["adding_to_catalog"] and len(spawned) == 1
    # A catalog song's karaoke link is just the catalog song.
    r = server.TOOLS["collection_add"]("road trip", "https://www.youtube.com/watch?v=pw6r-izZArA")
    assert r["song_key"] == songs["pal"] and not r["outside"]


def test_add_job_cli_runs_the_pipeline(wiki, songs, monkeypatch):
    from app import add_job
    _fake_pipeline(monkeypatch)
    cs.set_pending(OUT, {"title": "Chalte Chalte"})
    cs.add_item("road-trip", OUT, "chat")
    assert add_job.main(["add_job", OUT, '{"title": "Chalte Chalte", "status": "wishlist"}']) == 0
    sid = items("road-trip")[0][0]
    assert sid.startswith("chalte-chalte") and catalog.catalog_get(sid)["row"]["status"] == "wishlist"


# --- fuzzy names --------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ["roadtrip", "road trip", "Road Trip", "🚗", "road-trip", "road trp", "  ROAD   trip "])
def test_fuzzy_collection_names(wiki, q):
    r = cs.resolve(q)
    assert r["found"] and r["collection"]["collection_id"] == "road-trip", r


def test_ambiguous_and_unknown_names_return_candidates(wiki):
    cs.create("Road songs", "🛣️")
    r = cs.resolve("road")
    assert not r["found"] and r["ambiguous"]
    assert set(r["candidates"]) == {"🚗 Road trip", "🛣️ Road songs"}
    assert cs.resolve("road trip")["collection"]["collection_id"] == "road-trip", "exact still wins"
    r = cs.resolve("zzz qqq")
    assert not r["found"] and not r["ambiguous"] and len(r["candidates"]) == 4
    t = server.TOOLS["collection_show"]("road")
    assert t["error_code"] == "ambiguous" and len(t["candidates"]) == 2


# --- chat tools ----------------------------------------------------------------------------------------

def test_chat_tools(wiki, songs):
    r = server.TOOLS["collection_add"]("road trip", "Pal Pal Dil Ke Paas")
    assert r["success"] and r["added"] and r["song_key"] == songs["pal"], r
    assert "🚗 Road trip" in r["reply"]
    assert server.TOOLS["collection_add"]("roadtrip", "pal pal dil ke paas")["added"] is False
    server.TOOLS["collection_add"]("road trip", "aaj ki raat")
    show = server.TOOLS["collection_show"]("road trip")
    assert show["success"] and show["collection"]["count"] == 2
    assert [it["title"] for it in show["items"]] == ["Pal Pal Dil Ke Paas", "Aaj Ki Raat"]
    assert show["text"].splitlines()[:2] == [
        "🚗 Road trip", "1. Pal Pal Dil Ke Paas (Blackmail, 1973) · https://www.youtube.com/watch?v=pw6r-izZArA"]
    lst = server.TOOLS["collection_list"]()
    assert [c["name"] for c in lst["collections"]] == ["Next event", "Road trip", "To learn"]
    assert server.TOOLS["collection_create"]("Rainy evening", "🌧️")["collection"]["collection_id"] == "rainy-evening"
    r = server.TOOLS["collection_rename"]("rainy", "Monsoon nights", "🌊")
    assert r["success"] and r["reply"] == "Renamed 🌧️ Rainy evening → 🌊 Monsoon nights"
    r = server.TOOLS["collection_remove"]("road trip", "Aaj Ki Raat")
    assert r["success"] and catalog.catalog_get(songs["aaj"])["found"]
    assert server.TOOLS["collection_remove"]("road trip", "Aaj Ki Raat")["error_code"] == "not_found"
    unknown = server.TOOLS["collection_add"]("road trip", "Some Song Nobody Has")
    assert unknown["error_code"] in ("not_found", "ambiguous") and "YouTube link" in unknown["error"]


def test_same_title_twice_asks(wiki, songs):
    add(title="Pal Pal Dil Ke Paas", film="Pal Pal Dil Ke Paas", year=2019)
    r = server.TOOLS["collection_add"]("road trip", "Pal Pal Dil Ke Paas")
    assert r["error_code"] == "ambiguous" and len(r["candidates"]) == 2
    assert server.TOOLS["collection_add"]("road trip", songs["pal"])["success"]


def test_open_app_collection(wiki, songs, telegram):
    r = appstart.open_app("collection", "roadtrip")
    assert r["success"], r
    assert appstart.get_code(r["code"]) == {"view": "collection", "seed": "road-trip", "url": ""}
    assert telegram.messages[-1]["text"] == "📁 🚗 Road trip"
    assert appstart.open_app("collection", "")["error_code"] == "invalid_input"
    assert appstart.open_app("collections")["success"]


# --- API -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("GET", "/api/collections"), ("POST", "/api/collections"), ("PUT", "/api/collections/order"),
    ("GET", "/api/collections/road-trip"), ("PUT", "/api/collections/road-trip"),
    ("DELETE", "/api/collections/road-trip"), ("POST", "/api/collections/road-trip/items"),
    ("DELETE", "/api/collections/road-trip/items/x"), ("PUT", "/api/collections/road-trip/items/x/note"),
    ("PUT", "/api/collections/road-trip/order"), ("POST", "/api/collections/road-trip/event"),
    ("GET", "/api/collections/road-trip/text"),
])
def test_collections_api_needs_init_data(client, wiki, method, path):
    assert client.request(method, path).status_code == 401
    assert client.request(method, path, headers={"X-Telegram-Init-Data": "x"}, json={}).status_code == 401
    assert not (wiki / cs.INDEX_REL).exists(), "nothing was read or written"


def test_api_round_trip(client, songs, telegram):
    r = client.get("/api/collections", headers=HEADERS).json()
    assert [c["name"] for c in r["collections"]] == ["Next event", "Road trip", "To learn"]
    r = client.post("/api/collections", headers=HEADERS, json={"name": "Rainy evening", "emoji": "🌧️"}).json()
    assert r["created"] == "rainy-evening"
    bad = client.post("/api/collections", headers=HEADERS, json={"name": "rainy evening"})
    assert bad.status_code == 422 and "name" in bad.json()["field_errors"]
    for k in (songs["pal"], songs["aaj"], songs["chain"]):
        r = client.post("/api/collections/rainy-evening/items", headers=HEADERS,
                        json={"song_key": k, "added_from": "similar"}).json()
        assert r["added"]
    assert client.post("/api/collections/rainy-evening/items", headers=HEADERS,
                       json={"song_key": "no-such-song"}).status_code == 404
    v = client.put("/api/collections/rainy-evening/order", headers=HEADERS,
                   json={"keys": [songs["chain"], songs["pal"], songs["aaj"]]}).json()
    assert [it["key"] for it in v["items"]] == [songs["chain"], songs["pal"], songs["aaj"]]
    assert client.put(f"/api/collections/rainy-evening/items/{songs['pal']}/note", headers=HEADERS,
                      json={"note": "slow it down"}).json()["note"] == "slow it down"
    v = client.get("/api/collections/rainy-evening?sort=rating", headers=HEADERS).json()
    assert [it["key"] for it in v["items"]][0] == songs["pal"] and v["sort"] == "rating"
    assert v["collection"]["count"] == 3
    r = client.delete(f"/api/collections/rainy-evening/items/{songs['aaj']}", headers=HEADERS).json()
    assert r["removed"]["position"] == "3" and songs["aaj"] not in r["membership"]
    r = client.put("/api/collections/rainy-evening", headers=HEADERS, json={"fields": {"name": "Monsoon", "emoji": "🌊"}})
    assert r.status_code == 200
    text = client.get("/api/collections/rainy-evening/text", headers=HEADERS).json()["text"]
    assert text.splitlines()[0] == "🌊 Monsoon" and text.splitlines()[1].startswith("1. O Mere Dil Ke Chain")
    assert "slow it down" in text
    r = client.put("/api/collections/order", headers=HEADERS,
                   json={"ids": ["rainy-evening", "next-event", "road-trip", "to-learn"]}).json()
    assert r["collections"][0]["id"] == "rainy-evening"
    r = client.delete("/api/collections/rainy-evening", headers=HEADERS).json()
    assert r["removed_items"] == 2 and catalog.catalog_get(songs["pal"])["found"]
    assert client.get("/api/collections/rainy-evening", headers=HEADERS).status_code == 404
    # The close summary counts saves.
    line = client.post("/api/session/close", headers=HEADERS).json()["text"]
    assert "3 songs saved to collections" in line


def test_turn_into_event_keeps_the_order(client, songs):
    for k in (songs["aaj"], songs["chain"], songs["pal"]):
        client.post("/api/collections/next-event/items", headers=HEADERS, json={"song_key": k})
    cs.set_pending(OUT, {"title": "Chalte Chalte", "video_url": "https://www.youtube.com/watch?v=outsideAAA1"})
    cs.add_item("next-event", OUT, "chat", position=2)
    before = items("next-event")
    r = client.post("/api/collections/next-event/event", headers=HEADERS, json={}).json()
    assert r["success"] and r["songs"] == 4
    ev = events.load(r["event_id"])
    assert ev["status"] == "draft" and ev["meta"]["event"] == "Next event"
    assert [s["key"] for s in ev["songs"]] == [songs["aaj"], OUT, songs["chain"], songs["pal"]]
    assert ev["songs"][1]["title"] == "Chalte Chalte"
    assert items("next-event") == before, "the collection stays as it is"
    view = client.get(f"/api/events/{r['event_id']}", headers=HEADERS).json()
    assert [it["title"] for it in view["playlist"]][:2] == ["Aaj Ki Raat", "Chalte Chalte"]
    assert client.post("/api/collections/to-learn/event", headers=HEADERS, json={}).status_code == 400, "empty"


# --- ranking + stats ---------------------------------------------------------------------------------------

def test_in_collection_is_a_small_ranking_weight(wiki, songs):
    W, _ = suggest.load_weights()
    assert W["in_collection"] == 1
    c = {"key": songs["chain"], "group": "catalog", "title": "x", "sources": set(), "mixes": set()}
    row = catalog.catalog_get(songs["chain"])["row"]
    base, why = suggest.score_candidate(c, row, W, [], [], None, [], "like", saved=set())
    plus, why2 = suggest.score_candidate(c, row, W, [], [], None, [], "like", saved={songs["chain"]})
    assert plus == base + 1 and "📁 saved" in why2 and "📁 saved" not in why
    off, _ = suggest.score_candidate(c, row, W | {"in_collection": 0}, [], [], None, [], "like", saved={songs["chain"]})
    assert off == base
    # rank() reads the saved songs itself.
    cs.add_item("road-trip", songs["chain"])
    ranked = suggest.rank("next", [], [], "old", [], [], W)
    hit = next(x for x in ranked["catalog"] if x["song_key"] == songs["chain"])
    assert "📁 saved" in hit["reasons"]


def test_catalog_stats_counts_collections(wiki, songs):
    assert catalog.catalog_stats()["collections"]["collections"] == 0
    cs.add_item("road-trip", songs["pal"])
    cs.add_item("to-learn", songs["pal"])
    cs.add_item("to-learn", songs["aaj"])
    cs.update("next-event", {"archived": True})
    st = catalog.catalog_stats()["collections"]
    assert st == {"collections": 2, "archived": 1, "songs_saved": 2,
                  "by_collection": {"🎤 Next event": 0, "🚗 Road trip": 1, "📚 To learn": 2}}
