"""Daily challenge, offline: picking (catalog pool, refresh fill, recent
exclusions, singers, seeds, YouTube picks), the files, sending (format, once a
day, force, paused, yesterday, the web_app button), settings + the launchd
plist, and the Mini App endpoints."""

import json
import plistlib
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import catalog
import challenge
import feedback
import tg
import youtube
from app import main, similar
from test_app import HEADERS

TODAY = date.today().isoformat()
YDAY = (date.today() - timedelta(days=1)).isoformat()


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def add(**row):
    r = catalog.catalog_upsert(row)
    assert r["success"], r
    return r["song_id"]


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_URL", "https://kg.example.ts.net")
    monkeypatch.setenv("CHALLENGE_LAUNCHAGENTS_DIR", str(tmp_path / "LaunchAgents"))
    similar.added_keys.clear()
    main._activity.clear()
    calls = []
    monkeypatch.setattr(challenge, "_launchctl", lambda args: calls.append(args) or type(
        "R", (), {"returncode": 0, "stderr": "", "stdout": ""})())
    return calls


def entry(rank, title, vid, in_catalog="", kind="original", karaoke=""):
    videos = [{"url": f"https://www.youtube.com/watch?v={vid}", "title": title, "channel": "X",
               "duration_sec": 300, "kind": kind}]
    if karaoke:
        videos.append({"url": f"https://www.youtube.com/watch?v={karaoke}", "title": title + " karaoke",
                       "channel": "Anil Chauhan", "duration_sec": 300, "kind": "karaoke"})
    return {"rank": rank, "song_title": title, "film": "", "kind": kind, "sources": ["youtube"],
            "in_catalog": in_catalog, "status": "", "match_score": 40.0, "videos": videos}


@pytest.fixture
def lib(wiki):
    """A small catalog: unrated, low-rated, ready 6-7, high-rated seeds, a retired song."""
    s = {}
    s["u1"] = add(title="Unrated One", year=1975, singers="Kishore Kumar", singalong=5, crowd_score=2.8)
    s["u2"] = add(title="Unrated Two", year=1982, singers="Kishore Kumar", singalong=3)
    s["u3"] = add(title="Unrated Three", year=1991, singers="Kishore Kumar", singalong=4)  # 3rd Kishore
    s["u4"] = add(title="Unrated Four", year=2005, singers="Sonu Nigam")
    s["low3"] = add(title="Low Three", year=1968, singers="Mohammed Rafi", my_rating=3, rated_on=days_ago(40))
    s["low5"] = add(title="Low Five", year=1960, singers="Mukesh", my_rating=5, rated_on=days_ago(80))
    s["ready6"] = add(title="Ready Six", year=1978, singers="Asha Bhosle", my_rating=6, rated_on=days_ago(20))
    s["ready7"] = add(title="Ready Seven", year=1979, singers="Lata Mangeshkar", my_rating=7, rated_on=days_ago(20))
    s["fav10"] = add(title="Fav Ten", year=1973, singers="Kishore Kumar", my_rating=10, rated_on=days_ago(5),
                     karaoke_url="https://www.youtube.com/watch?v=fav10vid000")
    s["fav9"] = add(title="Fav Nine", year=2013, singers="Arijit Singh", my_rating=9, rated_on=days_ago(5))
    s["old"] = add(title="Retired Song", year=1970, status="retired")
    return s


@pytest.fixture
def mixes(monkeypatch):
    """youtube_mix per seed title; karaoke_find knows a few titles."""
    by_seed = {
        "Fav Ten": [entry(1, "Shared Song", "sharedAAAA1"), entry(2, "In Catalog", "incatAAAAA1", in_catalog="fav9-x"),
                    entry(3, "Big Jukebox", "jukeAAAAAA1", kind="jukebox"), entry(4, "\"Ten Only\"", "tenOnlyAAA1"),  # quotes get stripped
                    entry(5, "Downed Song", "downedAAAA1"), entry(6, "No Karaoke", "nokaraokeA1")],
        "Fav Nine": [entry(2, "Shared Song", "sharedAAAA1"), entry(1, "Nine Only", "nineOnlyAA1", karaoke="nineKaraok01"),
                     entry(7, "Old Pick", "oldPickAAA1")],
    }
    calls = []

    def fake_mix(song="", url="", seed="karaoke", source="youtube", limit=25, film=""):
        calls.append(song or url)
        return {"success": True, "seed": {"video_id": "seedVIDEO01", "title": song, "song_title": song},
                "entries": by_seed.get(song, [])}

    def fake_find(title, film="", singers="", max_results=5):
        known = {"Shared Song": "sharedKar01", "Ten Only": "tenOnlyKar1", "Old Pick": "oldPickKar1",
                 "Downed Song": "downedKar01"}
        if title in known:
            return {"success": True, "candidates": [{"url": f"https://www.youtube.com/watch?v={known[title]}",
                                                     "title": f"{title} Karaoke", "channel": "Anil Chauhan",
                                                     "score": 95, "source": "index"}]}
        return {"success": True, "candidates": []}

    monkeypatch.setattr(youtube, "youtube_mix", fake_mix)
    monkeypatch.setattr(youtube, "karaoke_find", fake_find)
    return calls


def write_challenge(day, picks, seeds=()):
    p = catalog.wiki_path(f"challenges/{day}.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"date": day, "picks": picks, "settings": {"seeds": list(seeds)}}))


def pick(key, title="x", section="catalog", **kw):
    return {"song_key": key, "title": title, "film": "", "section": section, "reason": "", "seed_key": "",
            "seed_title": "", "karaoke_url": "", "original_url": "", "refresh": False} | kw


# --- catalog picks ------------------------------------------------------------------------------

def test_catalog_pool_unrated_first_then_low_rated(lib):
    picks = challenge.catalog_picks(TODAY, 5, catalog.load_songs(), [])
    keys = [p["song_key"] for p in picks]
    # unrated by singalong/crowd (u1, u3, u2 - but at most 2 Kishore), then ⭐3, ⭐5
    assert keys[:2] == [lib["u1"], lib["u3"]] or set(keys[:3]) >= {lib["u1"], lib["u4"]}
    assert sum(1 for k in keys if k in (lib["u1"], lib["u2"], lib["u3"], lib["fav10"])) <= 2  # max 2 Kishore
    assert lib["low3"] in keys and lib["low5"] in keys
    assert lib["old"] not in keys and not any(p["refresh"] for p in picks)
    reasons = {p["song_key"]: p["reason"] for p in picks}
    assert reasons[lib["u1"]].startswith("unrated · singalong 5 · crowd 2.8")
    assert reasons[lib["low3"]].startswith("⭐3, needs practice")
    assert keys.index(lib["low3"]) < keys.index(lib["low5"])  # lowest rating first


def test_short_pool_fills_with_refresh(lib):
    picks = challenge.catalog_picks(TODAY, 8, catalog.load_songs(), [])
    refresh = [p for p in picks if p["refresh"]]
    assert [p["song_key"] for p in refresh] == [lib["ready6"], lib["ready7"]]
    assert refresh[0]["reason"] == "refresh · ⭐6"


def test_recently_challenged_and_sung_go_last(lib, wiki):
    write_challenge(days_ago(3), [pick(lib["u1"])])
    write_challenge(days_ago(20), [pick(lib["u4"])])  # older than 14 days: fine again
    (wiki / f"events/{days_ago(5)}-party.md").write_text(
        f"---\nevent: Party\ndate: {days_ago(5)}\n---\n\n# Party\n\n## Set list\n\n"
        f"| # | song_id | Title | Outcome |\n|---|---|---|---|\n| 1 | {lib['low3']} | Low Three | good |\n")
    history = challenge._history(TODAY)
    keys = [p["song_key"] for p in challenge.catalog_picks(TODAY, 4, catalog.load_songs(), history)]
    assert lib["u1"] not in keys and lib["low3"] not in keys and lib["u4"] in keys
    # They're still used when nothing else is left, before the refresh fill.
    # (u1 would be a third Kishore Kumar song, so the singer cap keeps it out.)
    picks = challenge.catalog_picks(TODAY, 6, catalog.load_songs(), history)
    keys = [p["song_key"] for p in picks]
    assert lib["low3"] in keys and lib["u1"] not in keys
    assert keys.index(lib["low3"]) < keys.index(lib["ready6"]) and picks[-1]["refresh"]
    assert "recently challenged or sung" in picks[keys.index(lib["low3"])]["reason"]


def test_eras_are_mixed(lib):
    picks = challenge.catalog_picks(TODAY, 3, catalog.load_songs(), [])
    eras = [catalog.catalog_get(p["song_key"])["row"]["era"] for p in picks]
    assert len(set(eras)) == 3


# --- seeds + YouTube picks ----------------------------------------------------------------------------

def test_seeds_from_likes_and_high_ratings_avoiding_recent(lib):
    feedback.set_like(lib["u4"], "yt:likedSong01", True, "Unrated Four", "Liked Song")
    rows = feedback.load_relations()
    assert set(challenge.liked_keys(rows)) == {lib["u4"], "yt:likedSong01"}
    seeds = challenge.pick_seeds(TODAY, catalog.load_songs(), rows, [], n=10)
    assert {s["key"] for s in seeds} == {lib["fav10"], lib["fav9"], lib["u4"], "yt:likedSong01"}
    assert seeds == challenge.pick_seeds(TODAY, catalog.load_songs(), rows, [], n=10)  # same day, same seeds
    write_challenge(days_ago(2), [], seeds=[lib["fav10"]])
    seeds = challenge.pick_seeds(TODAY, catalog.load_songs(), rows, challenge._history(TODAY), n=10)
    assert lib["fav10"] not in {s["key"] for s in seeds}


def test_youtube_picks_filters_ranking_and_reasons(lib, mixes):
    feedback.set_like(lib["fav10"], "yt:downedAAAA1", False)
    with feedback._lock:
        feedback._append_relation({"logged_at": "2026-01-01 10:00:00", "reference_key": lib["fav10"],
                                   "reference_title": "Fav Ten", "song_key": "yt:downedAAAA1",
                                   "song_title": "Downed Song", "verdict": "down", "request_type": "like",
                                   "request_text": "x"})
    write_challenge(days_ago(30), [pick("yt:oldPickAAA1", "Old Pick", "youtube")])  # challenged before
    songs, rows = catalog.load_songs(), feedback.load_relations()
    seeds = [{"key": lib["fav10"], "title": "Fav Ten", "row": None}, {"key": lib["fav9"], "title": "Fav Nine", "row": None}]
    picks = challenge.youtube_picks(TODAY, 5, songs, rows, challenge._history(TODAY), seeds)
    titles = [p["title"] for p in picks]
    assert titles[0] == "Shared Song"           # in both seeds' mixes
    assert "Shared Song" in titles and "Ten Only" in titles and "Nine Only" in titles
    for gone in ("In Catalog", "Big Jukebox", "Downed Song", "No Karaoke", "Old Pick"):
        assert gone not in titles, gone
    shared = picks[0]
    assert shared["reason"].startswith("because you like Fav Ten (+1 more)")
    assert shared["seed_key"] == lib["fav10"] and shared["karaoke_url"].endswith("sharedKar01")
    assert shared["original_url"].endswith("sharedAAAA1")
    # A pick whose karaoke track a catalog song already uses is skipped (wrong match or not new).
    add(title="Something Else", karaoke_url="https://www.youtube.com/watch?v=tenOnlyKar1")
    again = challenge.youtube_picks(TODAY, 5, catalog.load_songs(), rows, challenge._history(TODAY), seeds)
    assert "Ten Only" not in [p["title"] for p in again]
    nine = next(p for p in picks if p["title"] == "Nine Only")
    assert nine["karaoke_url"].endswith("nineKaraok01") and nine["seed_title"] == "Fav Nine"  # from the mix


def test_build_writes_the_file_and_is_idempotent(lib, mixes, wiki):
    r = challenge.challenge_build(TODAY)
    assert r["success"] and r["built"]
    data = json.loads((wiki / f"challenges/{TODAY}.json").read_text())
    assert data["date"] == TODAY and data["settings"]["catalog_count"] == 5
    assert {p["section"] for p in data["picks"]} == {"catalog", "youtube"}
    for p in data["picks"]:
        assert set(p) >= {"song_key", "title", "section", "reason", "seed_key", "karaoke_url", "original_url"}
    assert f"challenges/{TODAY}.json" in (wiki / "log.md").read_text()
    n = len(mixes)
    again = challenge.challenge_build(TODAY)
    assert not again["built"] and again["challenge"] == data and len(mixes) == n


def test_no_seeds_means_no_youtube_picks(wiki, mixes):
    add(title="Only Song", year=1980)
    r = challenge.challenge_build(TODAY)
    assert [p["section"] for p in r["challenge"]["picks"]] == ["catalog"]
    assert any("no liked" in w for w in r["warnings"])


# --- sending ------------------------------------------------------------------------------------

def test_send_format_button_and_once_a_day(lib, mixes, telegram):
    write_challenge(YDAY, [pick(lib["u1"], "Unrated One"), pick(lib["u2"], "Unrated Two"),
                           pick("yt:tenOnlyAAA1", "Ten Only", "youtube",
                                karaoke_url="https://www.youtube.com/watch?v=tenOnlyKar1")])
    catalog.catalog_upsert({"song_id": lib["u1"], "my_rating": 7, "rated_on": TODAY})
    add(title="Ten Only", karaoke_url="https://www.youtube.com/watch?v=tenOnlyKar1")  # added from the app
    r = challenge.challenge_send()
    assert r["success"] and r["sent"]
    method, payload = telegram.calls[-1]
    assert method == "sendMessage" and payload["chat_id"] == "4242"
    d = date.today()
    lines = payload["text"].split("\n")
    assert lines[0] == f"🎤 Today's challenge ({d:%a} {d.day} {d:%b})"
    assert "Practise from your catalog:" in lines and "New for you (YouTube):" in lines
    assert any(ln.startswith("1. ") and "unrated" in ln for ln in lines)
    assert any("because you like" in ln for ln in lines)
    assert any(ln.strip().startswith("https://youtu.be/") for ln in lines)
    assert lines[-1] == "Yesterday: rated 1/3, added 1 to catalog"
    button = payload["reply_markup"]["inline_keyboard"][0][0]
    assert button["text"] == "🎯 Open challenge" and button["web_app"]["url"].startswith("https://kg.example.ts.net/?start=")
    code = button["web_app"]["url"].rsplit("=", 1)[1]
    import appstart
    assert appstart.get_code(code) == {"view": "challenge", "seed": TODAY, "url": ""}
    n = len(telegram.calls)
    again = challenge.challenge_send()
    assert again["sent"] is False and again["reason"] == "already sent today" and len(telegram.calls) == n
    assert challenge.challenge_send(force=True)["sent"] and len(telegram.calls) == n + 1


def test_paused_skips_unless_forced(lib, mixes, telegram):
    challenge.challenge_settings(paused=True)
    r = challenge.challenge_send()
    assert r["sent"] is False and r["reason"] == "paused" and telegram.calls == []
    assert challenge.challenge_send(force=True)["sent"]


def test_send_needs_app_url(lib, telegram, monkeypatch):
    monkeypatch.delenv("APP_URL")
    assert challenge.challenge_send()["error_code"] == "app_not_configured"
    assert telegram.calls == []


def test_only_allowed_bot_methods(lib, mixes, telegram):
    challenge.challenge_send()
    assert {m for m, _ in telegram.calls} <= {"sendMessage"}
    assert tg._call("getUpdates", {})["error_code"] == "not_allowed"


def test_status_shows_progress(lib, mixes):
    challenge.challenge_build(TODAY)
    st = challenge.challenge_status()
    assert st["exists"] and st["progress"]["rated"] == 0 and st["progress"]["total"] == len(st["picks"])
    first = st["picks"][0]
    sid = catalog.catalog_get(first["title"])["matches"][0]["song_id"] if not catalog.catalog_get(first["title"]).get("found") else catalog.catalog_get(first["title"])["row"]["song_id"]
    catalog.catalog_upsert({"song_id": sid, "my_rating": 4, "rated_on": TODAY})
    assert challenge.challenge_status()["progress"]["rated"] == 1
    assert challenge.challenge_status(days_ago(9))["exists"] is False


# --- settings + launchd ---------------------------------------------------------------------------

def test_settings_validate_and_time_rewrites_the_plist(wiki, env, tmp_path):
    assert challenge.challenge_settings(catalog_count=99)["error_code"] == "invalid_input"
    assert challenge.challenge_settings(time="9am")["error_code"] == "invalid_input"
    r = challenge.challenge_settings(catalog_count=3, youtube_count=0, paused="false")
    assert r["settings"]["catalog_count"] == 3 and r["settings"]["youtube_count"] == 0 and r["settings"]["paused"] is False
    assert "schedule" not in r  # time unchanged: no reload
    # The app server's plist supplies the environment (without secrets).
    agents = tmp_path / "LaunchAgents"
    agents.mkdir(exist_ok=True)
    (agents / "com.bishpaul.karaoke-app.plist").write_bytes(plistlib.dumps({"EnvironmentVariables": {
        "WIKI_ROOT": "/w", "STATE_ROOT": str(tmp_path / "prof/state"), "APP_URL": "https://kg.example.ts.net",
        "KARAOKE_APP_ENV_FILES": "/s/.env", "TELEGRAM_BOT_TOKEN": "123:SECRET"}}))
    r = challenge.challenge_settings(time="07:45")
    assert r["schedule"]["loaded"] and r["settings"]["time"] == "07:45"
    pl = plistlib.loads((agents / "com.bishpaul.karaoke-challenge.plist").read_bytes())
    assert pl["Label"] == "com.bishpaul.karaoke-challenge"
    assert pl["StartCalendarInterval"] == {"Hour": 7, "Minute": 45}
    assert pl["ProgramArguments"][-2:] == [str(challenge.ROOT / "challenge_job.py"), "send"]
    assert pl["EnvironmentVariables"]["APP_URL"] == "https://kg.example.ts.net"
    assert pl["EnvironmentVariables"]["KARAOKE_APP_ENV_FILES"] == "/s/.env"
    assert "TELEGRAM_BOT_TOKEN" not in pl["EnvironmentVariables"]  # never in a plist
    assert pl["StandardOutPath"] == str(tmp_path / "prof/logs/karaoke-challenge.log")
    assert [c[0] for c in env] == ["bootout", "bootstrap"]
    assert json.loads((challenge.state_root() / "challenge.json").read_text())["time"] == "07:45"


def test_plist_reload_failure_gives_the_command(wiki, monkeypatch):
    monkeypatch.setattr(challenge, "_launchctl", lambda args: type(
        "R", (), {"returncode": 5, "stderr": "Bootstrap failed: 5", "stdout": ""})())
    r = challenge.challenge_settings(time="10:30")
    assert r["schedule"]["loaded"] is False and "launchctl bootstrap" in r["schedule"]["run_this"]


# --- Mini App ----------------------------------------------------------------------------------------

@pytest.fixture
def client(wiki, telegram):
    return TestClient(main.app)


def test_challenge_api_latest_by_date_and_auth(client, lib, mixes):
    assert client.get("/api/challenge").status_code == 401
    assert client.post("/api/challenge/build").status_code == 401
    r = client.get("/api/challenge", headers=HEADERS).json()
    assert r["empty"]
    r = client.post("/api/challenge/build", headers=HEADERS).json()
    assert r["date"] == TODAY and r["progress"]["rated"] == 0
    write_challenge(YDAY, [pick(lib["u4"], "Unrated Four")])
    r = client.get("/api/challenge", headers=HEADERS).json()
    assert r["date"] == TODAY and r["dates"][:2] == [TODAY, YDAY]
    cat = [i for i in r["items"] if i["section"] == "catalog"]
    yt = [i for i in r["items"] if i["section"] == "youtube"]
    assert cat and all(i["group"] == "catalog" and i["catalog_id"] for i in cat)
    assert yt and all(i["group"] == "outside" and i["seed_key"] and i["reasons"].startswith("because you like") for i in yt)
    r2 = client.get(f"/api/challenge?date={YDAY}", headers=HEADERS).json()
    assert [i["song_key"] for i in r2["items"]] == [lib["u4"]]
    assert client.get("/api/challenge?date=2001-01-01", headers=HEADERS).status_code == 404
    assert client.get("/api/challenge?date=../../x", headers=HEADERS).status_code == 400
    home = client.get("/api/home", headers=HEADERS).json()
    assert home["challenge"] == {"date": TODAY, "unrated": len(r["items"]), "total": len(r["items"])}


def test_rating_and_like_from_the_challenge(client, lib, mixes, telegram):
    r = client.post("/api/challenge/build", headers=HEADERS).json()
    cat = next(i for i in r["items"] if i["section"] == "catalog")
    yt = next(i for i in r["items"] if i["section"] == "youtube")
    client.post("/api/rating", headers=HEADERS, json={"song_key": cat["catalog_id"], "rating": 4})
    # ♥ on a YouTube pick links the seed that suggested it to the song.
    client.post("/api/like", headers=HEADERS, json={"seed_key": yt["seed_key"], "song_key": yt["song_key"], "liked": True})
    assert feedback.is_liked(yt["seed_key"], yt["song_key"], feedback.load_relations())
    r = client.get("/api/challenge", headers=HEADERS).json()
    assert r["progress"]["rated"] == 1
    assert next(i for i in r["items"] if i["song_key"] == cat["song_key"])["rated"]
    assert next(i for i in r["items"] if i["song_key"] == yt["song_key"])["liked"]
    # Rating an outside pick asks to add it first (the app's Add to catalog flow).
    assert client.post("/api/rating", headers=HEADERS, json={"song_key": yt["song_key"], "rating": 8}).json()["needs_add"]
    close = client.post("/api/session/close", headers=HEADERS).json()
    assert close["sent"] and close["text"] == "Challenge: rated 1, 1 like"


def test_added_youtube_pick_counts_as_added_and_rated(client, lib, mixes):
    r = client.post("/api/challenge/build", headers=HEADERS).json()
    yt = next(i for i in r["items"] if i["section"] == "youtube")
    add(title=yt["title"], karaoke_url=yt["karaoke_url"], my_rating=9, rated_on=TODAY)  # what the add job does
    r = client.get("/api/challenge", headers=HEADERS).json()
    it = next(i for i in r["items"] if i["song_key"] == yt["song_key"])
    assert it["catalog_id"] and it["group"] == "catalog" and it["rated"]
    assert r["progress"]["added"] == 1


def test_open_app_challenge_view(wiki, telegram):
    import appstart
    r = appstart.open_app("challenge")
    assert r["sent"] and telegram.messages[-1]["text"] == "🎤 Today's challenge"
