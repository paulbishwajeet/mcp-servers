"""
Offline tests for media-download (server.py).

Run with: venv/bin/python -m pytest (from inside media-download/).

Nothing here touches the network: URL checks, normalization, regexes,
cleanup_job and error classification are pure functions, and the MCP
protocol test only calls download_video with a disallowed host, which is
rejected before any request is made.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402


@pytest.fixture(autouse=True)
def media_root(tmp_path, monkeypatch):
    root = (tmp_path / "media-tmp").resolve()
    root.mkdir()
    monkeypatch.setattr(server, "MEDIA_ROOT", root)
    monkeypatch.setattr(server, "ALLOWED_DOMAINS", ["facebook.com", "fb.watch"])
    return root


@pytest.fixture
def no_network(monkeypatch):
    """Fail loudly if a test that shouldn't touch the network tries to."""
    def boom(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(server.urllib.request, "urlopen", boom)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", boom)


# --- URL validation ---------------------------------------------------------

@pytest.mark.parametrize("url", ["ftp://www.facebook.com/reel/1", "javascript:alert(1)",
                                 "www.facebook.com/reel/1", "", "https://"])
def test_bad_scheme_or_missing_host_is_invalid_url(url, no_network):
    result = server.run_download(url)
    assert result["success"] is False
    assert result["error_code"] == "invalid_url"


@pytest.mark.parametrize("url", ["https://www.youtube.com/watch?v=abc",
                                 "https://facebook.com.evil.com/reel/1",
                                 "https://evilfacebook.com/reel/1",
                                 "https://facebook.com@evil.com/reel/1"])
def test_disallowed_and_lookalike_hosts_rejected(url, no_network, media_root):
    result = server.run_download(url)
    assert result["success"] is False
    assert result["error_code"] == "domain_not_allowed"
    assert list(media_root.iterdir()) == []  # no job folder created


@pytest.mark.parametrize("host", ["facebook.com", "www.facebook.com", "m.facebook.com",
                                  "web.facebook.com", "fb.watch", "WWW.Facebook.COM"])
def test_allowed_hosts_and_subdomains(host):
    assert server._host_allowed(host)


def test_failure_result_has_full_shape(no_network):
    result = server.run_download("https://example.com/x")
    assert set(result) == set(server.EMPTY_RESULT)


# --- normalize_url ----------------------------------------------------------

def test_normalize_strips_tracking_params_and_fragment():
    url = "https://www.facebook.com/reel/123456/?mibextid=abc&rdid=x&s=1&fs=e&__tn__=R#frag"
    assert server.normalize_url(url) == "https://www.facebook.com/reel/123456"


def test_normalize_keeps_meaningful_params():
    url = "https://www.facebook.com/watch/?v=987&mibextid=zz&ref=sharing"
    assert server.normalize_url(url) == "https://www.facebook.com/watch?v=987"


def test_normalize_mobile_to_www_and_forces_https():
    assert server.normalize_url("http://m.facebook.com/reel/42/") == \
        "https://www.facebook.com/reel/42"


def test_normalize_trailing_slash_and_dedupe():
    a = server.normalize_url("https://www.facebook.com/reel/42/?mibextid=1")
    b = server.normalize_url("https://m.facebook.com/reel/42?rdid=2#x")
    assert a == b == "https://www.facebook.com/reel/42"


# --- share-link and video-page regexes ---------------------------------------

@pytest.mark.parametrize("url", ["https://www.facebook.com/share/r/1AbCdEfG",
                                 "https://www.facebook.com/share/v/1AbCdEfG",
                                 "https://facebook.com/share/r/xyz",
                                 "https://fb.watch/aBcD123"])
def test_short_link_regex_matches_share_links(url):
    assert server.SHORT_LINK_RE.match(url)


@pytest.mark.parametrize("url", ["https://www.facebook.com/reel/123",
                                 "https://www.facebook.com/share/p/abc",
                                 "https://www.facebook.com/watch?v=1"])
def test_short_link_regex_ignores_real_pages(url):
    assert not server.SHORT_LINK_RE.match(url)


@pytest.mark.parametrize("url", ["https://www.facebook.com/reel/123",
                                 "https://www.facebook.com/reel/123?x=1",
                                 "https://www.facebook.com/watch?v=55",
                                 "https://www.facebook.com/SomePage/videos/987654"])
def test_video_url_regex_accepts_video_pages(url):
    assert server.VIDEO_URL_RE.match(url)


@pytest.mark.parametrize("url", ["https://www.facebook.com/login",
                                 "https://www.facebook.com/login/?next=x",
                                 "https://www.facebook.com/reel/abc",
                                 "https://www.facebook.com/watchparty",
                                 "https://www.facebook.com/share/r/abc",
                                 "https://evil.com/reel/123"])
def test_video_url_regex_rejects_other_pages(url):
    assert not server.VIDEO_URL_RE.match(url)


def test_resolve_short_link_falls_back_when_redirected_to_login(monkeypatch):
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def geturl(self): return "https://www.facebook.com/login/?next=https%3A%2F%2Fwww.facebook.com%2Fshare%2Fr%2Fabc"

    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *a, **k: Resp())
    url = "https://www.facebook.com/share/r/abc"
    assert server.resolve_short_link(url) == url


def test_resolve_short_link_uses_reel_url(monkeypatch):
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def geturl(self): return "https://m.facebook.com/reel/1234567890/?mibextid=abc"

    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *a, **k: Resp())
    assert server.resolve_short_link("https://www.facebook.com/share/r/abc") == \
        "https://www.facebook.com/reel/1234567890"


def test_resolve_short_link_skips_non_share_urls(no_network):
    url = "https://www.facebook.com/reel/1"
    assert server.resolve_short_link(url) == url


# --- cleanup_job ------------------------------------------------------------

@pytest.mark.parametrize("job_id", ["../../etc", "20260101-120000-abcdef0/../..",
                                    "20260101-120000-ABCDEF01", "20260101-120000-abcdef0",
                                    "x", "", None])
def test_cleanup_rejects_bad_job_ids(job_id, media_root):
    result = server.run_cleanup(job_id)
    assert result["success"] is False
    assert media_root.exists()


def test_cleanup_deletes_real_job_folder(media_root):
    job_id = "20261011-181500-0123abcd"
    job = media_root / job_id
    job.mkdir()
    (job / "video.mp4").write_bytes(b"x" * 10)
    (job / "audio.wav").write_bytes(b"y" * 10)

    assert server.run_cleanup(job_id) == {"success": True, "error": ""}
    assert not job.exists()
    assert media_root.exists()


def test_cleanup_missing_folder_is_already_gone():
    result = server.run_cleanup("20261011-181500-0123abcd")
    assert result["success"] is True
    assert result["note"] == "already gone"


def test_cleanup_refuses_symlink_out_of_media_root(media_root, tmp_path):
    outside = tmp_path / "precious"
    outside.mkdir()
    (media_root / "20261011-181500-0123abcd").symlink_to(outside)
    result = server.run_cleanup("20261011-181500-0123abcd")
    assert result["success"] is False
    assert outside.exists()


# --- yt-dlp error classification -------------------------------------------

@pytest.mark.parametrize("msg,code", [
    ("ERROR: [facebook] 123: This video is only available for registered users. "
     "Use --cookies-from-browser or --cookies for the authentication.", "login_required"),
    ("ERROR: [facebook] 123: You must log in to continue", "login_required"),
    ("ERROR: This video is private", "login_required"),
    ("ERROR: Unsupported URL: https://www.facebook.com/share/r/abc", "unsupported_url"),
    ("ERROR: HTTP Error 404: Not Found", "not_found"),
    ("ERROR: [facebook] 1: This video is not available", "not_found"),
    ("ERROR: Video has been removed", "not_found"),
    ("ERROR: HTTP Error 429: Too Many Requests", "rate_limited"),
    ("ERROR: You have been rate-limited, try later", "rate_limited"),
    ("ERROR: Unable to generate signature for separate stream", "download_failed"),
    ("ERROR: Cannot parse data; please report this issue", "download_failed"),
])
def test_classify_ytdlp_error(msg, code):
    assert server._classify_ytdlp_error(msg) == code


# --- MCP protocol over stdio ------------------------------------------------

def _tool_payload(result) -> dict:
    if getattr(result, "structured_content", None) or getattr(result, "structuredContent", None):
        data = getattr(result, "structured_content", None) or result.structuredContent
        return data.get("result", data) if set(data) == {"result"} else data
    return json.loads(result.content[0].text)


def test_mcp_protocol_lists_tools_and_round_trips(media_root):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "server.py")],
        env={"MEDIA_ROOT": str(media_root), "ALLOWED_DOMAINS": "facebook.com,fb.watch",
             "PATH": "/usr/bin:/bin"},
        cwd=str(ROOT),
    )

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = sorted(t.name for t in tools.tools)
                result = await session.call_tool(
                    "download_video", {"url": "https://www.youtube.com/watch?v=x"})
                return names, _tool_payload(result)

    names, payload = asyncio.run(run())
    assert names == ["cleanup_job", "download_video"]
    assert payload["success"] is False
    assert payload["error_code"] == "domain_not_allowed"
