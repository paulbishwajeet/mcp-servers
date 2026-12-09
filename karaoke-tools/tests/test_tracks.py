"""Alternate karaoke tracks and song versions, offline (search mocked):
detect_version, version rows, migration, ranking + cache, Use/backup/reject/
undo, karaoke_locked, suggestion de-duplication, and the /api/tracks endpoints."""

import time

import pytest
from fastapi.testclient import TestClient

import cache
import catalog
import challenge
import feedback
import suggest
import tracks
import versions
import vocab
import youtube
from app import jobs, main, similar

from test_app import HEADERS, init_data  # noqa: F401  (same signed initData)

PAL = "https://www.youtube.com/watch?v=pw6r-izZArA"


def vid(n: int) -> str:
    return f"vid{n:08d}"


def url(n: int) -> str:
    return f"https://www.youtube.com/watch?v={vid(n)}"


def add(**row):
    r = catalog.catalog_upsert(row)
    assert r["success"], r
    return r["song_id"]


@pytest.fixture
def pal(wiki):
    return add(title="Pal Pal Dil Ke Paas", film="Blackmail", year=1973, singers="Kishore Kumar",
               music_director="Kalyanji-Anandji", lyricist="Rajendra Krishan", genre="romantic-ballad",
               mood="romantic;longing", status="ready", karaoke_url=PAL,
               karaoke_channel="ANIL CHAUHAN KARAOKE", duration_sec=300)


def entry(n, title, channel="Some Channel", duration=300, views=1000, uploader_id="@some"):
    return {"id": vid(n), "title": title, "channel": channel, "duration": duration, "view_count": views,
            "uploader_id": uploader_id, "url": url(n)}


@pytest.fixture
def search(monkeypatch):
    """tracks._search returns canned results; records the queries."""
    calls, results = [], {}

    def fake(q):
        calls.append(q)
        return results.get(q, results.get("*", []))
    monkeypatch.setattr(tracks, "_search", fake)
    fake.calls, fake.results = calls, results
    return fake


# --- detect_version ---------------------------------------------------------------------------

TITLES = [
    ("Pal Pal Dil Ke Paas Unplugged Karaoke with Lyrics | Arijit", "unplugged"),
    ("Tum Hi Ho Remix by DJ Chetas Karaoke", "remix"),
    ("Lag Ja Gale Female Karaoke Version", "female"),
    ("Pal Pal Dil Ke Paas Karaoke with Scrolling Lyrics HD", "original"),
    ("Channa Mereya karaoke with female vocals", "original"),
    ("Tum Se Hi (Unplugged) Karaoke", "unplugged"),
    ("Raabta Reprise Karaoke", "reprise"),
    ("Kesariya Lofi Slowed + Reverb Karaoke", "lofi"),
    ("Kesariya lo-fi karaoke", "lofi"),
    ("Dil Diyan Gallan Live at MTV Karaoke", "live"),
    ("Kaise Hua (Live) Karaoke", "live"),
    ("Tujhe Dekha To Mashup Karaoke", "mashup"),
    ("Kabira Cover Karaoke", "cover"),
    ("Agar Tum Saath Ho Sad Version Karaoke", "sad"),
    ("Zara Zara Male Version Karaoke", "male"),
    ("Zara Zara Karaoke for Female", "female"),
    ("Ae Dil Hai Mushkil karaoke [HD] lyrics", "original"),
    ("Bheegi Bheegi Raaton Mein Acoustic Karaoke", "unplugged"),
    ("Saki Saki Remixed Karaoke", "remix"),
    ("Chaiyya Chaiyya DJ Mix Karaoke Track", "remix"),
    ("Tere Bina UNPLUGGED KARAOKE", "unplugged"),
    ("Hawayein Karaoke | Arijit Singh | Jab Harry Met Sejal", "original"),
    ("From D# (-4) scale | Pal Pal Dil Ke Paas | Karaoke | Male, Female version", "original"),
    ("Mera Dil Bhi Kitna Pagal Hai (Female) Karaoke", "female"),
]


@pytest.mark.parametrize("title,version", TITLES)
def test_detect_version(title, version):
    assert versions.detect_version(title) == version


def test_detect_version_ignores_words_of_the_song_title():
    assert versions.detect_version("Dj Waley Babu Karaoke", "DJ Waley Babu") == "original"
    assert versions.detect_version("Dj Waley Babu Remix Karaoke", "DJ Waley Babu") == "remix"


@pytest.mark.parametrize("title,base,version", [
    ("Tum Se Hi (Unplugged)", "Tum Se Hi", "unplugged"),
    ("Kaise Hua unplugged", "Kaise Hua", "unplugged"),
    ("Zaalima Remix", "Zaalima", "remix"),
    ("Tu Jaane Na - Female Version", "Tu Jaane Na", "female"),
    ("Ikk Kudi (Reprise)", "Ikk Kudi", "reprise"),
    ("Aapka Kya Hoga (Dhanno)", "Aapka Kya Hoga (Dhanno)", "original"),
    ("Karaoke Medley: X (Unplugged)", "Karaoke Medley: X (Unplugged)", "original"),
    ("Khamoshiyan - Teri Deewani - Janam Janam (Mashup)", "Khamoshiyan - Teri Deewani - Janam Janam (Mashup)", "original"),
    ("Live", "Live", "original"),
])
def test_split_suffix(title, base, version):
    assert versions.split_suffix(title) == (base, version)


def test_display_title():
    assert versions.display_title({"title": "Pal Pal Dil Ke Paas", "version": "unplugged"}) == \
        "Pal Pal Dil Ke Paas (Unplugged)"
    assert versions.display_title({"title": "Kesariya", "version": "lofi"}) == "Kesariya (Lo-fi)"
    assert versions.display_title({"title": "Pal Pal Dil Ke Paas", "version": ""}) == "Pal Pal Dil Ke Paas"


# --- version rows ---------------------------------------------------------------------------------

def test_add_by_words_creates_linked_version_row(pal):
    r = catalog.catalog_upsert({"title": "Pal Pal Dil Ke Paas unplugged", "karaoke_url": url(1)})
    assert r["success"], r
    row = r["row"]
    assert r["song_id"] == "pal-pal-dil-ke-paas-1973-unplugged"
    assert (row["title"], row["version"], row["version_of"]) == ("Pal Pal Dil Ke Paas", "unplugged", pal)
    assert row["film"] == "Blackmail" and row["year"] == "1973" and row["singers"] == "Kishore Kumar"
    assert row["music_director"] == "Kalyanji-Anandji" and row["mood"] == "romantic;longing"
    assert r["display_title"] == "Pal Pal Dil Ke Paas (Unplugged)"
    assert not any("duplicate" in w.lower() for w in r["warnings"])
    g = catalog.catalog_get("pal-pal-dil-ke-paas-1973-unplugged")
    assert g["found"] and g["row"]["version_of"] == pal and g["display_title"].endswith("(Unplugged)")
    base = catalog.catalog_get(pal)
    assert [m["song_id"] for m in base["versions"]] == ["pal-pal-dil-ke-paas-1973-unplugged"]


def test_explicit_version_and_bad_links(pal):
    r = catalog.catalog_upsert({"title": "Pal Pal Dil Ke Paas", "version": "remix", "version_of": pal})
    assert r["success"] and r["song_id"] == f"{pal}-remix"
    bad = catalog.catalog_upsert({"title": "X", "version": "remix", "version_of": "no-such-song"})
    assert not bad["success"] and "not in the catalog" in bad["error"]
    bad = catalog.catalog_upsert({"title": "Y", "version_of": pal})
    assert not bad["success"]
    bad = catalog.catalog_upsert({"title": "Z", "version": "acapella"})
    assert not bad["success"]


def test_older_version_id_found_by_new_style_alias(pal):
    rows = catalog.load_songs()
    old = {c: "" for c in vocab.SONG_COLUMNS} | {"song_id": "pal-pal-dil-ke-paas-unplugged-1973",
                                                 "title": "Pal Pal Dil Ke Paas", "version": "unplugged",
                                                 "version_of": pal, "status": "practicing"}
    catalog.save_songs(rows + [old])
    g = catalog.catalog_get("pal-pal-dil-ke-paas-1973-unplugged")
    assert g["found"] and g["row"]["song_id"] == "pal-pal-dil-ke-paas-unplugged-1973"


def test_version_reuses_base_lyrics_unless_it_has_its_own(pal):
    assert catalog.lyrics_save(pal, "Pal pal dil ke paas tum rehti ho", "neel")["success"]
    vid_ = add(title="Pal Pal Dil Ke Paas (Unplugged)")
    got = catalog.lyrics_get(vid_)
    assert got["success"] and "tum rehti ho" in got["text"] and got["reused_from"] == pal
    assert vid_ not in catalog.catalog_stats()["missing_lyrics_ids"]
    assert catalog.lyrics_save(vid_, "Reprise words here", "neel")["success"]
    assert catalog.lyrics_get(vid_)["reused_from"] == ""


def test_migration_adds_columns_and_moves_title_suffixes(wiki):
    path = wiki / "catalog/songs.csv"
    old = vocab.SONG_COLUMNS_V2
    rows = [{c: "" for c in old} | {"song_id": "tum-se-hi-2007", "title": "Tum Se Hi", "film": "Jab We Met",
                                    "year": "2007", "status": "ready"},
            {c: "" for c in old} | {"song_id": "tum-se-hi-2007-2", "title": "Tum Se Hi", "film": "Jab We Met",
                                    "year": "2007", "status": "retired"},
            {c: "" for c in old} | {"song_id": "tum-se-hi-unplugged-2007", "title": "Tum Se Hi (Unplugged)",
                                    "film": "Jab We Met", "year": "2007"},
            {c: "" for c in old} | {"song_id": "lag-ja-gale-unplugged-1964", "title": "Lag Ja Gale (Unplugged)",
                                    "film": "Woh Kaun Thi?", "year": "1964"},
            {c: "" for c in old} | {"song_id": "medley-a-b", "title": "Karaoke Medley: A / B (Unplugged)"}]
    path.write_text(catalog.render_csv(old, rows, vocab.NUMERIC_COLUMNS))
    with pytest.raises(Exception, match="migrate.py"):
        catalog.load_songs()
    assert catalog.migrate_songs_csv()["added_columns"] == ["version", "version_of", "karaoke_alt_labels", "karaoke_locked"]
    dry = catalog.migrate_versions(apply=False)
    assert dry["count"] == 2 and catalog.catalog_get("tum-se-hi-unplugged-2007")["row"]["version"] == ""
    done = catalog.migrate_versions(apply=True)
    by = {c["song_id"]: c for c in done["changes"]}
    assert by["tum-se-hi-unplugged-2007"]["version_of"] == "tum-se-hi-2007"  # ready beats retired
    assert by["lag-ja-gale-unplugged-1964"]["version_of"] == ""
    row = catalog.catalog_get("tum-se-hi-unplugged-2007")["row"]
    assert (row["title"], row["version"]) == ("Tum Se Hi", "unplugged")
    assert catalog.catalog_get("medley-a-b")["row"]["version"] == ""
    assert catalog.migrate_versions(apply=True)["count"] == 0  # idempotent


# --- alternates: ranking, filtering, cache -----------------------------------------------------------

def write_index(wiki, rows):
    (wiki / "index").mkdir(exist_ok=True)
    (wiki / youtube.INDEX_REL).write_text(catalog.render_csv(vocab.INDEX_COLUMNS, rows, {"duration_sec"}))


def test_alternates_rank_and_filter(pal, wiki, search):
    add(title="Some Other Song", karaoke_channel="Sur Karaoke", karaoke_url=url(90))
    write_index(wiki, [{"video_id": vid(1), "title": "Pal Pal Dil Ke Paas Karaoke", "url": url(1),
                        "duration_sec": "310", "indexed_on": "2026-12-01"}])
    search.results["*"] = [
        entry(2, "Pal Pal Dil Ke Paas Karaoke with Lyrics HD", views=900_000, duration=420),
        entry(3, "Pal Pal Dil Ke Paas Karaoke", views=5_000, duration=305),
        entry(4, "Pal Pal Dil Ke Paas Unplugged Karaoke", views=2_000_000, duration=300),
        entry(5, "Pal Pal Dil Ke Paas Karaoke", channel="Sur Karaoke", views=10, duration=290),
        entry(6, "Kishore Kumar Jukebox Karaoke", duration=3000),
        entry(7, "Pal Pal Dil Ke Paas Karaoke Full", duration=1000),
        entry(8, "Pal Pal Dil Ke Paas #shorts karaoke", duration=40),
        entry(9, "Mere Sapno Ki Rani Karaoke"),
        entry(10, "Pal Pal Dil Ke Paas Karaoke", views=70_000, duration=301),
        {"id": "pw6r-izZArA", "title": "Pal Pal Dil Ke Paas Karaoke Anil", "channel": "ANIL CHAUHAN KARAOKE",
         "duration": 300, "uploader_id": "@AnilChauhankaraoke"},
    ]
    tracks.reject(pal, url(10), "out of tune")
    r = tracks.alternates(pal)
    assert r["success"], r
    ids = [x["video_id"] for x in r["results"]]
    assert vid(6) not in ids and vid(7) not in ids and vid(8) not in ids and vid(9) not in ids
    assert vid(10) not in ids  # rejected for this song
    # known channels first (Anil Chauhan index + the current track, Sur Karaoke saved before), then
    # same version, then duration closeness, then views
    assert set(ids[:3]) == {"pw6r-izZArA", vid(1), vid(5)}
    assert ids.index(vid(3)) < ids.index(vid(2)) < ids.index(vid(4))
    by = {x["video_id"]: x for x in r["results"]}
    assert by["pw6r-izZArA"]["current"] and by[vid(4)]["version"] == "unplugged"
    assert set(by[vid(2)]["hints"]) == {"with lyrics", "HD"}
    assert by[vid(1)]["known_channel"] and not by[vid(3)]["known_channel"]
    assert search.calls == ["Pal Pal Dil Ke Paas karaoke", "Pal Pal Dil Ke Paas Blackmail karaoke"]
    unpl = tracks.alternates(pal, "unplugged")
    assert "Pal Pal Dil Ke Paas unplugged karaoke" in search.calls
    assert unpl["results"][0]["known_channel"]
    non_known = [x["video_id"] for x in unpl["results"] if not x["known_channel"]]
    assert non_known[0] == vid(4)  # the wanted version first among the rest


def test_alternates_cached_24h_and_refresh(pal, search, monkeypatch):
    search.results["*"] = [entry(3, "Pal Pal Dil Ke Paas Karaoke")]
    tracks.alternates(pal)
    n = len(search.calls)
    again = tracks.alternates(pal)
    assert again["cached"] and len(search.calls) == n
    tracks.alternates(pal, refresh=True)
    assert len(search.calls) == 2 * n
    real = time.time
    monkeypatch.setattr(cache.time, "time", lambda: real() + 25 * 3600)
    assert not tracks.alternates(pal)["cached"]


def test_alternates_for_words_with_a_version(pal, search):
    search.results["*"] = [entry(4, "Pal Pal Dil Ke Paas Unplugged Karaoke")]
    r = tracks.alternates("Pal Pal Dil Ke Paas unplugged")
    assert r["wanted_version"] == "unplugged" and r["song"]["song_id"] == pal


def test_failed_searches_are_not_cached(pal, monkeypatch):
    def boom(q):
        raise RuntimeError("HTTP Error 429: Too Many Requests")
    monkeypatch.setattr(tracks, "_search", boom)
    r = tracks.alternates(pal)
    assert r["success"] and r["notes"] and not r["cached"]
    assert not tracks.alternates(pal)["cached"]


# --- choosing a track ---------------------------------------------------------------------------

def test_use_this_track_rotates_locks_and_reanalyses(pal):
    catalog.catalog_upsert({"song_id": pal, "karaoke_alt_urls": [url(11), url(12)], "my_key_change": -2,
                            "bpm": 90, "musical_key": "D major", "energy": 2})
    started = []
    r = tracks.set_track(pal, url(13), "main", {"channel": "Sur Karaoke", "duration_sec": 280},
                         reanalyse=lambda sid: started.append(sid) or {"job_id": "abc123abc123"})
    assert r["success"] and r["reply"].startswith("Saved as main track for Pal Pal Dil Ke Paas")
    row = r["row"]
    assert row["karaoke_url"] == url(13) and row["karaoke_locked"] == "true"
    assert row["karaoke_alt_urls"].split(";") == [PAL, url(11), url(12)]
    assert (row["karaoke_channel"], row["duration_sec"], row["my_key_change"]) == ("Sur Karaoke", "280", "-2")
    assert started == [pal]
    rev = catalog.review_list()["items"]
    assert rev and rev[-1]["song_id"] == pal and rev[-1]["details"].startswith("check key")
    # a fourth: the oldest backup drops off (max 3)
    r2 = tracks.set_track(pal, url(14), "main", {"channel": "X", "duration_sec": 250})
    assert r2["row"]["karaoke_alt_urls"].split(";") == [url(13), PAL, url(11)]
    # Undo restores the previous main, backups, channel and measured numbers
    u = tracks.undo(r2["undo_token"])
    assert u["success"] and u["row"]["karaoke_url"] == url(13)
    u = tracks.undo(r["undo_token"])
    row = u["row"]
    assert (row["karaoke_url"], row["karaoke_alt_urls"], row["karaoke_locked"]) == (PAL, f"{url(11)};{url(12)}", "")
    assert (row["bpm"], row["musical_key"], row["duration_sec"]) == ("90.0", "D major", "300")
    assert not tracks.undo(r["undo_token"])["success"]  # one use


def test_save_as_backup_and_bad_track(pal):
    r = tracks.set_track(pal, url(21), "backup")
    assert r["success"] and r["row"]["karaoke_url"] == PAL and r["row"]["karaoke_alt_urls"] == url(21)
    assert r["row"]["karaoke_locked"] == ""
    assert tracks.set_track(pal, url(21), "backup")["action"] == "unchanged"
    j = tracks.reject(pal, url(22), "no lyrics")
    assert j["success"] and j["added"]
    assert tracks.rejected_ids([pal]) == {vid(22)}
    assert not tracks.reject(pal, url(22))["added"]
    assert tracks.unreject(pal, url(22))["removed"] == 1 and not tracks.rejected_ids([pal])


def test_locked_track_kept_by_automatic_updates(pal, wiki, monkeypatch):
    tracks.set_track(pal, url(31), "main", {"channel": "X", "duration_sec": 300})
    # a link refresh by the agent (dead-link fix, playlist triage) doesn't replace it ...
    r = catalog.catalog_upsert({"song_id": pal, "karaoke_url": url(32), "notes": "x"})
    assert r["success"] and r["row"]["karaoke_url"] == url(31) and r["row"]["notes"] == "x"
    assert any("locked" in w for w in r["warnings"])
    # ... karaoke_find says so ...
    write_index(wiki, [{"video_id": vid(33), "title": "Pal Pal Dil Ke Paas Karaoke", "url": url(33),
                        "duration_sec": "300", "indexed_on": "2026-12-01"}])
    f = youtube.karaoke_find("Pal Pal Dil Ke Paas", "Blackmail")
    assert f["locked"] == [{"song_id": pal, "karaoke_url": url(31)}] and "by hand" in f["notes"][-1]
    # ... check_links still reports it when it dies ...
    monkeypatch.setattr(youtube, "youtube_info", lambda u: {"success": False, "error_code": "not_found",
                                                             "error": "Video unavailable", "availability": ""})
    dead = youtube.check_links()["dead"]
    assert dead[0]["song_id"] == pal and dead[0]["locked"]
    # ... and a deliberate change (karaoke_locked passed) works.
    r = catalog.catalog_upsert({"song_id": pal, "karaoke_url": url(32), "karaoke_locked": "false"})
    assert r["row"]["karaoke_url"] == url(32)


def test_save_as_version_creates_then_updates(pal):
    calls = []
    r = tracks.save_version(pal, url(41), "unplugged", {"channel": "Sur", "duration_sec": 260},
                            reanalyse=lambda sid: calls.append(sid) or {"job_id": "j"})
    assert r["success"] and r["created"] and r["song_id"] == f"{pal}-unplugged"
    row = r["row"]
    assert (row["version"], row["version_of"], row["status"], row["karaoke_url"]) == ("unplugged", pal, "wishlist", url(41))
    assert row["karaoke_locked"] == "true" and row["singers"] == "Kishore Kumar"
    assert r["display_title"] == "Pal Pal Dil Ke Paas (Unplugged)" and calls == [f"{pal}-unplugged"]
    # from the version row itself, or again from the base: updates the same row
    r2 = tracks.save_version(f"{pal}-unplugged", url(42), "unplugged", {"channel": "Sur", "duration_sec": 250})
    assert r2["success"] and not r2["created"] and r2["row"]["karaoke_url"] == url(42)
    assert len([x for x in catalog.load_songs() if x["version"] == "unplugged"]) == 1
    assert not tracks.save_version(pal, url(43), "original")["success"]


# --- suggestions: one version per list -------------------------------------------------------------

def _songs_for_suggest():
    ref = add(title="Yeh Shaam Mastani", film="Kati Patang", year=1970, era="1970s", mood="romantic",
              energy=3, status="ready")
    base = add(title="Pal Pal Dil Ke Paas", film="Blackmail", year=1973, era="1970s", mood="romantic",
               energy=2, status="wishlist", singers="Kishore Kumar")
    ver = add(title="Pal Pal Dil Ke Paas (Unplugged)", status="ready", my_rating=9)
    return ref, base, ver


def test_suggest_shows_one_version_with_also_chip(wiki):
    ref, base, ver = _songs_for_suggest()
    W, _ = suggest.load_weights()
    out = suggest.rank("like", [suggest._resolve(ref)], [], "", [], [], W, use_mix=False)
    keys = [i["song_key"] for i in out["catalog"]]
    assert keys == [ver]  # the better-ranked one (ready, ⭐9), not both
    item = out["catalog"][0]
    assert item["title"] == "Pal Pal Dil Ke Paas (Unplugged)"
    assert [m["song_id"] for m in item["also"]] == [base] and "also: Original" in item["reasons"]


def test_singing_a_version_excludes_the_whole_song_tonight(wiki):
    ref, base, ver = _songs_for_suggest()
    W, _ = suggest.load_weights()
    out = suggest.rank("like", [suggest._resolve(ref)], [], "", [base], [], W, use_mix=False)
    assert out["catalog"] == []


def test_relations_fall_back_to_the_base_at_half_weight(wiki):
    ref, base, ver = _songs_for_suggest()
    W, _ = suggest.load_weights()
    rows = [{"logged_at": "2026-12-01 10:00:00", "reference_key": ref, "reference_title": "", "song_key": base,
             "song_title": "", "verdict": "like", "request_type": "like", "request_text": ""}]
    base_of = {ver: base}
    full = suggest.relation_score([ref], base, rows, W, True, base_of=base_of)
    half = suggest.relation_score([ref], ver, rows, W, True, base_of=base_of)
    assert full[0] == W["like_link"] and half[0] == W["like_link"] / 2 and half[3]
    # a version with relations of its own doesn't borrow
    rows.append(rows[0] | {"song_key": ver, "verdict": "unlike", "logged_at": "2026-12-02 10:00:00"})
    assert suggest.relation_score([ref], ver, rows, W, True, base_of=base_of)[0] == 0


def test_challenge_picks_one_version_per_song(wiki):
    _songs_for_suggest()
    add(title="Pal Pal Dil Ke Paas (Remix)")
    picks = challenge.catalog_picks("2026-12-08", 5, catalog.load_songs(), [])
    fams = [versions.family_key(catalog.catalog_get(p["song_key"])["row"]) for p in picks]
    assert len(fams) == len(set(fams)) and len(picks) == 2  # Yeh Shaam + one Pal Pal (not base and remix)


# --- API -------------------------------------------------------------------------------------------

@pytest.fixture
def client(wiki, telegram, monkeypatch):
    similar._sessions.clear()
    similar.added_keys.clear()
    jobs._jobs.clear()
    monkeypatch.setenv("APP_URL", "https://kg.example.ts.net")
    monkeypatch.setattr(jobs, "start_reanalyse", lambda sid: {"job_id": "aaaaaaaaaaaa", "kind": "reanalyse"})
    return TestClient(main.app)


def test_tracks_api_needs_init_data(client, pal):
    for method, path in (("get", f"/api/tracks?key={pal}"), ("post", "/api/tracks/use"), ("post", "/api/tracks/undo"),
                         ("post", "/api/tracks/reject"), ("post", "/api/tracks/version"), ("post", "/api/tracks/link")):
        r = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 401, path


def test_tracks_api_flow(client, pal, search):
    search.results["*"] = [entry(3, "Pal Pal Dil Ke Paas Karaoke"), entry(4, "Pal Pal Dil Ke Paas Unplugged Karaoke")]
    g = client.get(f"/api/tracks?key={pal}", headers=HEADERS).json()
    assert g["success"] and g["song"]["display_title"] == "Pal Pal Dil Ke Paas"
    assert g["results"][0]["current"]
    body = {"key": pal, "url": url(3), "channel": "Some Channel", "duration_sec": 305}
    u = client.post("/api/tracks/use", json=body, headers=HEADERS).json()
    assert u["success"] and u["job_id"] == "aaaaaaaaaaaa" and u["row"]["karaoke_url"] == url(3)
    assert u["row"]["karaoke_alt_urls"] == [PAL] and u["reply"].endswith("re-analysing")
    undo = client.post("/api/tracks/undo", json={"token": u["undo_token"]}, headers=HEADERS).json()
    assert undo["success"] and undo["row"]["karaoke_url"] == PAL
    b = client.post("/api/tracks/backup", json=body, headers=HEADERS).json()
    assert b["row"]["karaoke_alt_urls"] == [url(3)]
    rj = client.post("/api/tracks/reject", json={"key": pal, "url": url(4)}, headers=HEADERS).json()
    assert rj["success"]
    ids = [x["video_id"] for x in client.get(f"/api/tracks?key={pal}", headers=HEADERS).json()["results"]]
    assert vid(4) not in ids
    v = client.post("/api/tracks/version", json=body | {"url": url(5), "version": "unplugged"}, headers=HEADERS).json()
    assert v["success"] and v["created"] and v["row"]["title"] == "Pal Pal Dil Ke Paas (Unplugged)"
    s = client.get(f"/api/song/{pal}", headers=HEADERS).json()
    assert [m["label"] for m in s["family"]] == ["Unplugged"]
    assert client.post("/api/tracks/use", json={"key": pal, "url": "https://vimeo.com/1"}, headers=HEADERS).status_code == 400
    assert client.post("/api/tracks/undo", json={"token": "nope"}, headers=HEADERS).status_code == 400


def test_paste_a_link(client, pal, monkeypatch):
    monkeypatch.setattr(youtube, "youtube_info", lambda u: {"success": True, "title": "Pal Pal Dil Ke Paas Reprise Karaoke",
                                                             "channel": "Sur", "channel_url": "", "duration_sec": 280,
                                                             "upload_date": "20190301"})
    r = client.post("/api/tracks/link", json={"key": pal, "url": url(7)}, headers=HEADERS).json()
    assert r["success"] and r["same_song"] and r["item"]["version"] == "reprise" and r["item"]["year"] == "2019"


def test_use_this_track_for_an_outside_song_starts_the_add(client, monkeypatch):
    started = []
    monkeypatch.setattr(jobs, "start_add", lambda key, fields, rating: started.append((key, fields))
                        or {"job_id": "bbbbbbbbbbbb"})
    body = {"key": "yt:outsideid01", "url": url(8), "title": "Kesariya", "film": "Brahmastra"}
    r = client.post("/api/tracks/use", json=body, headers=HEADERS).json()
    assert r["success"] and r["action"] == "adding" and r["job_id"] == "bbbbbbbbbbbb"
    key, fields = started[0]
    assert key == "yt:outsideid01" and fields["karaoke_url"] == url(8) and fields["karaoke_locked"] == "true"
    assert fields["status"] == "wishlist"
    again = client.post("/api/tracks/use", json=body | {"url": url(9)}, headers=HEADERS).json()
    assert again["success"] and len(started) == 1  # one add per song; the new pick waits as the chosen track
    import collections_store
    assert collections_store.pending()["yt:outsideid01"]["chosen_track"] == url(9)


def test_add_job_uses_the_chosen_track_and_detects_the_version(pal, monkeypatch):
    import collections_store
    import lookup
    import lyrics
    monkeypatch.setattr(lookup, "song_lookup", lambda *a, **k: {"success": True, "found": False})
    monkeypatch.setattr(lyrics, "lyrics_search", lambda *a, **k: {"success": True, "found": False})
    monkeypatch.setattr(jobs, "analyse", lambda job, sid, u: None)
    monkeypatch.setattr(youtube, "youtube_info", lambda u: {"success": True, "title": "Pal Pal Dil Ke Paas Unplugged Karaoke"})
    collections_store.set_pending("yt:outsideid02", {"title": "Pal Pal Dil Ke Paas", "chosen_track": url(52)})
    tracks.reject("yt:outsideid02", url(53), title="Pal Pal Dil Ke Paas")
    job = jobs._new("add", "yt:outsideid02")
    jobs._run(job, jobs._add, {"title": "Pal Pal Dil Ke Paas", "karaoke_url": url(51)}, None)
    assert job["status"] == "done", job
    row = catalog.catalog_get(job["song_id"])["row"]
    assert (row["version"], row["version_of"]) == ("unplugged", pal)  # a linked version, not a duplicate
    assert row["karaoke_url"] == url(52) and row["karaoke_locked"] == "true"
    assert tracks.rejected_ids([row["song_id"]]) == {vid(53)}


def test_open_app_tracks_view(wiki, telegram, monkeypatch, pal):
    import appstart
    monkeypatch.setenv("APP_URL", "https://kg.example.ts.net")
    r = appstart.open_app("tracks", "Pal Pal Dil Ke Paas")
    assert r["success"] and telegram.messages[-1]["text"].startswith("🔄 Karaoke tracks for Pal Pal Dil Ke Paas")
    assert appstart.get_code(r["code"]) == {"view": "tracks", "seed": pal, "url": ""}
    r = appstart.open_app("tracks", "Pal Pal Dil Ke Paas unplugged")
    assert appstart.get_code(r["code"])["seed"] == f"{pal}#unplugged"
    assert not appstart.open_app("tracks", "")["success"]


def test_resolve_endpoint(client, pal):
    r = client.get("/api/tracks/resolve?ref=Pal Pal Dil Ke Paas", headers=HEADERS).json()
    assert r["success"] and r["item"]["catalog_id"] == pal and r["item"]["karaoke_url"] == PAL


def test_embeddable_answers_are_shared(client, pal, monkeypatch):
    class R:
        status_code = 401
    monkeypatch.setattr(main.requests, "get", lambda *a, **k: R())
    client.get(f"/api/embeddable?url={url(61)}", headers=HEADERS)
    assert cache.embed_status(vid(61)) is False


def test_mcp_tools(wiki, pal, search, monkeypatch):
    import server
    monkeypatch.setattr(server, "_spawn_reanalyse", lambda sid: {"job_id": "", "spawned": True})
    search.results["*"] = [entry(3, "Pal Pal Dil Ke Paas Karaoke")]
    r = server.TOOLS["karaoke_alternates"]("Pal Pal Dil Ke Paas")
    assert r["success"] and r["count"] >= 2
    r = server.TOOLS["karaoke_set_track"](pal, url(3), "backup")
    assert r["success"] and r["row"]["karaoke_alt_urls"] == url(3)
    assert server.TOOLS["karaoke_reject"](pal, url(4))["success"]
    assert not server.TOOLS["karaoke_set_track"](pal, url(3), "sideways")["success"]
    up = server.TOOLS["catalog_upsert"]({"title": "Pal Pal Dil Ke Paas", "version": "unplugged", "version_of": pal})
    assert up["success"]
    g = server.TOOLS["catalog_get"]("pal-pal-dil-ke-paas-1973-unplugged")
    assert g["row"]["version_of"] == pal


def test_feedback_has_relations():
    rows = [{"reference_key": "a", "song_key": "b"}]
    assert feedback.has_relations("a", rows) and feedback.has_relations("b", rows)
    assert not feedback.has_relations("c", rows)


# --- lower key tracks and track labels ---------------------------------------------------------

PITCH_TITLES = [
    ("Pal Pal Dil Ke Paas Karaoke Lower Key", ("lower", None)),
    ("Pal Pal Dil Ke Paas Karaoke Low Scale with Lyrics", ("lower", None)),
    ("Pal Pal Dil Ke Paas Karaoke -2 Scale", ("lower", 2)),
    ("Pal Pal Dil Ke Paas Karaoke (-3)", ("lower", 3)),
    ("Pal Pal Dil Ke Paas karaoke | key −1", ("lower", 1)),
    ("Pal Pal Dil Ke Paas Karaoke 2 Semitones Lower", ("lower", 2)),
    ("Pal Pal Dil Ke Paas Karaoke Lower Key -2 Semitone", ("lower", 2)),
    ("Pal Pal Dil Ke Paas Karaoke lowered by 2 steps", ("lower", 2)),
    ("Pal Pal Dil Ke Paas Karaoke in low pitch", ("lower", None)),
    ("Pal Pal Dil Ke Paas Karaoke +2 Higher Key", ("higher", 2)),
    ("Pal Pal Dil Ke Paas Karaoke High Scale", ("higher", None)),
    ("Pal Pal Dil Ke Paas Karaoke Lyrics Scale Lowered", ("lower", None)),
    ("Lag Ja Gale Karaoke with lyrics | Scale Down Karaoke", ("lower", None)),
    ("Lag ja gale lower key 2 karaoke singing track", ("lower", 2)),
    ("From D# (-4) scale | Pal Pal Dil Ke Paas | Karaoke", ("lower", 4)),
    ("Tum hi ho | karaoke from A minor scale | +4 scale", ("higher", 4)),
    ("Lag Ja Gale Karaoke with lyrics | Original Scale", ("", None)),
    ("Pal Pal Dil Ke Paas Karaoke - 2019", ("", None)),
    ("Dhoom-2 Karaoke", ("", None)),
    ("Kal Ho Naa Ho Karaoke 1080p HD", ("", None)),
    ("Pal Pal Dil Ke Paas Karaoke | Blackmail (1973)", ("", None)),
]


@pytest.mark.parametrize("title,want", PITCH_TITLES)
def test_detect_pitch(title, want):
    assert versions.detect_pitch(title, "Pal Pal Dil Ke Paas") == want


def test_track_label():
    assert versions.track_label("Pal Pal Dil Ke Paas Karaoke -2 Scale", "Pal Pal Dil Ke Paas") == "Lower key −2"
    assert versions.track_label("Pal Pal Dil Ke Paas Karaoke Low Scale") == "Lower key"
    assert versions.track_label("Pal Pal Dil Ke Paas Remix Karaoke") == "Remix"
    assert versions.track_label("Pal Pal Dil Ke Paas Karaoke HD") == ""
    assert versions.track_label("Pal Pal Dil Ke Paas Unplugged Karaoke", "", "unplugged") == ""
    assert versions.track_label("Pal Pal Dil Ke Paas Unplugged Lower Key", "", "unplugged") == "Lower key"
    assert versions.parse_labels("abcdefghijk:Lower key −2;bad:x;;zzzzzzzzzzz:") == {"abcdefghijk": "Lower key −2"}
    assert versions.parse_labels({url(1): "Female"}) == {vid(1): "Female"}


def test_lower_key_track_saved_as_named_backup(pal):
    r = tracks.set_track(pal, url(71), "backup", {"title": "Pal Pal Dil Ke Paas Karaoke -2 Scale"})
    assert r["success"] and r["label"] == "Lower key −2"
    assert r["reply"] == "Saved as Lower key −2 for Pal Pal Dil Ke Paas ✓"
    assert versions.parse_labels(r["row"]["karaoke_alt_labels"]) == {vid(71): "Lower key −2"}
    # promoted to main and back: the name travels with the video
    r = tracks.set_track(pal, url(71), "main", {"title": "x", "channel": "X", "duration_sec": 300}, label=None)
    assert versions.parse_labels(r["row"]["karaoke_alt_labels"]) == {}  # "x" says nothing: label dropped
    r = tracks.set_track(pal, url(72), "main", {"title": "Pal Pal Dil Ke Paas Low Scale Karaoke", "channel": "X",
                                                 "duration_sec": 300})
    assert versions.parse_labels(r["row"]["karaoke_alt_labels"]) == {vid(72): "Lower key"}
    tracks.set_track(pal, url(73), "backup", {"title": "plain"}, label="My favourite")
    labels = versions.parse_labels(catalog.catalog_get(pal)["row"]["karaoke_alt_labels"])
    assert labels == {vid(72): "Lower key", vid(73): "My favourite"}
    # Undo restores the labels too
    assert tracks.undo(r["undo_token"])["row"]["karaoke_alt_labels"] == ""


def test_labels_of_removed_links_are_dropped(pal):
    tracks.set_track(pal, url(74), "backup", {"title": "Pal Pal Dil Ke Paas Karaoke Lower Key"})
    r = catalog.catalog_upsert({"song_id": pal, "karaoke_alt_urls": []})
    assert r["success"] and r["row"]["karaoke_alt_labels"] == ""
    bad = catalog.catalog_upsert({"song_id": pal, "karaoke_alt_labels": ["x"]})
    assert not bad["success"]


def test_alternates_lower_key_search(pal, search):
    search.results["*"] = [entry(81, "Pal Pal Dil Ke Paas Karaoke"),
                           entry(82, "Pal Pal Dil Ke Paas Karaoke Lower Key -2", views=10),
                           entry(83, "Pal Pal Dil Ke Paas Karaoke", views=99)]
    tracks.set_track(pal, url(83), "backup", {"title": "Pal Pal Dil Ke Paas Karaoke"}, label="Clean audio")
    r = tracks.alternates(pal, pitch="lower")
    assert r["wanted_pitch"] == "lower"
    assert "Pal Pal Dil Ke Paas karaoke lower key" in search.calls
    assert "Pal Pal Dil Ke Paas karaoke low scale" in search.calls
    by = {x["video_id"]: x for x in r["results"]}
    assert (by[vid(82)]["pitch"], by[vid(82)]["pitch_steps"], by[vid(82)]["label"]) == ("lower", 2, "Lower key −2")
    assert by[vid(83)]["saved_label"] == "Clean audio" and by[vid(83)]["backup"]
    others = [x["video_id"] for x in r["results"] if not x["known_channel"]]
    assert others[0] == vid(82)
    assert not tracks.alternates(pal, pitch="sideways")["success"]


def test_tracks_api_pitch_and_labels(client, pal, search):
    search.results["*"] = [entry(91, "Pal Pal Dil Ke Paas Karaoke Low Scale")]
    g = client.get(f"/api/tracks?key={pal}&pitch=lower", headers=HEADERS).json()
    assert g["wanted_pitch"] == "lower" and any(x["pitch"] == "lower" for x in g["results"])
    b = client.post("/api/tracks/backup", json={"key": pal, "url": url(91), "channel": "S", "duration_sec": 300,
                                                 "video_title": "Pal Pal Dil Ke Paas Karaoke Low Scale"},
                    headers=HEADERS).json()
    assert b["reply"].startswith("Saved as Lower key") and b["row"]["karaoke_alt_labels"] == {vid(91): "Lower key"}
    s = client.get(f"/api/song/{pal}", headers=HEADERS).json()
    assert s["track_labels"] == {vid(91): "Lower key"}


def test_backfill_labels(pal):
    catalog.catalog_upsert({"song_id": pal, "karaoke_alt_urls": [url(1), url(2)],
                            "karaoke_alt_labels": {vid(2): "Mine"}})
    titles = {url(1): "Pal Pal Dil Ke Paas Karaoke Low Scale", url(2): "whatever",
              PAL: "Pal Pal Dil Ke Paas Karaoke"}
    dry = tracks.backfill_labels(title_of=lambda u: titles.get(u, ""), pause=0)
    assert dry["count"] == 1 and dry["changes"] == [{"song_id": pal, "labels": {vid(1): "Lower key"}}]
    assert dry["looked_up"] == 2  # main + the unnamed backup; "Mine" kept
    assert catalog.catalog_get(pal)["row"]["karaoke_alt_labels"] == f"{vid(2)}:Mine"
    tracks.backfill_labels(apply=True, title_of=lambda u: titles.get(u, ""), pause=0)
    assert versions.parse_labels(catalog.catalog_get(pal)["row"]["karaoke_alt_labels"]) == \
        {vid(2): "Mine", vid(1): "Lower key"}
