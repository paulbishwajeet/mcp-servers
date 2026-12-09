#!/usr/bin/env python3
"""media-download MCP server.

Downloads a video from an allowed site (Facebook only for now) with yt-dlp,
extracts a 16 kHz mono WAV for Whisper, and returns the post's metadata and
caption. Everything runs locally; nothing is sent to the LLM except the
returned text fields.

Tools:
  download_video(url)   -> metadata + caption + local video/audio paths
  cleanup_job(job_id)   -> deletes the job's temp folder

Env vars:
  MEDIA_ROOT        folder for temp downloads (default ~/.hermes/profiles/curator/media-tmp)
  ALLOWED_DOMAINS   comma-separated (default facebook.com,fb.watch)
  MAX_DURATION_SEC  skip videos longer than this (default 900 = 15 min)
  COOKIES_FILE      optional Netscape cookies.txt for login-only reels (use a throwaway account)
  FFMPEG_PATH       full path to ffmpeg (set /usr/local/bin/ffmpeg on an Intel Mac;
                    default "ffmpeg" on PATH)

Runs as a stdio MCP server: `python server.py`. stdout is the MCP protocol
channel, so every log line in this file goes to stderr.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import yt_dlp

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

MEDIA_ROOT = Path(
    os.environ.get("MEDIA_ROOT", "~/.hermes/profiles/curator/media-tmp")
).expanduser().resolve()
ALLOWED_DOMAINS = [
    d.strip().lower()
    for d in os.environ.get("ALLOWED_DOMAINS", "facebook.com,fb.watch").split(",")
    if d.strip()
]
MAX_DURATION_SEC = int(os.environ.get("MAX_DURATION_SEC", "900"))
COOKIES_FILE = os.environ.get("COOKIES_FILE") or None
FFMPEG = os.environ.get("FFMPEG_PATH", "ffmpeg")

# Query params that are tracking noise, not part of the content's identity.
TRACKING_PARAMS = {"mibextid", "rdid", "share_url", "s", "fs", "ref", "refsrc",
                   "__tn__", "__cft__", "sfnsn", "extid"}
# Short links from the Facebook app's Share button that yt-dlp can't match directly.
SHORT_LINK_RE = re.compile(r"^https://((www\.)?facebook\.com/share/[rv]/|(www\.)?fb\.watch/)")
# A real video page: /reel/<digits>, /watch, or /<page>/videos/...
VIDEO_URL_RE = re.compile(
    r"^https://(www\.|m\.)?facebook\.com/"
    r"(reel/\d+(/|\?|$)|watch/?(\?|$)|[^/?#]+/videos/)"
)
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
JOB_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{8}$")

# Every download_video result has these keys, success or not, so the agent
# always sees the same shape.
EMPTY_RESULT = {
    "success": False,
    "job_id": "",
    "captured_at": "",
    "url": "",
    "platform": "",
    "title": "",
    "caption": "",
    "uploader": "",
    "upload_date": "",
    "duration_sec": None,
    "thumbnail_url": "",
    "video_path": "",
    "audio_path": "",
    "has_audio": False,
    "error_code": "",
    "error": "",
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


class _StderrLogger:
    """yt-dlp must never write to stdout: stdout is the MCP protocol channel."""

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        log(f"[yt-dlp] {msg}")

    def error(self, msg):
        log(f"[yt-dlp] {msg}")


def _host_allowed(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS)


def normalize_url(url: str) -> str:
    """Strip tracking params and fragments so the same reel dedupes to one URL."""
    p = urlparse(url.strip())
    host = (p.hostname or "").rstrip(".")  # drops userinfo and port
    if host == "m.facebook.com":
        host = "www.facebook.com"
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if k.lower() not in TRACKING_PARAMS]
    return urlunparse(("https", host, p.path.rstrip("/") or "/", "", urlencode(query), ""))


def is_video_url(url: str) -> bool:
    return bool(VIDEO_URL_RE.match(url)) and _host_allowed(urlparse(url).hostname)


def resolve_short_link(url: str) -> str:
    """Follow facebook.com/share/r/... and fb.watch redirects to the real reel URL.

    Returns the original URL if the redirect doesn't land on a video page
    (for example when Facebook redirects to its login page instead).
    """
    if not SHORT_LINK_RE.match(url):
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
        with urllib.request.urlopen(req, timeout=20) as resp:
            final = resp.geturl()
    except urllib.error.HTTPError as e:
        # The redirect chain can end on a page that returns 4xx; its URL is still useful.
        final = e.geturl() or url
    except Exception as e:
        log(f"[resolve] {url}: {e}")
        return url
    final = normalize_url(final)
    if is_video_url(final):
        return final
    log(f"[resolve] {url} redirected to non-video page {final}; keeping original")
    return url


def _classify_ytdlp_error(msg: str) -> str:
    m = msg.lower()
    if "login" in m or "log in" in m or "cookies" in m or "private" in m:
        return "login_required"
    if "unsupported url" in m:
        return "unsupported_url"
    if "404" in m or "not available" in m or "removed" in m:
        return "not_found"
    if "429" in m or re.search(r"\brate[- ]?limit", m) or "too many requests" in m:
        return "rate_limited"
    return "download_failed"


def _base_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "noplaylist": True,
        "logger": _StderrLogger(),
        "socket_timeout": 30,
        "retries": 3,
    }
    # Hermes runs under launchd with a minimal PATH, so tell yt-dlp where ffmpeg is.
    ffmpeg = shutil.which(FFMPEG)
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    if COOKIES_FILE:
        opts["cookiefile"] = str(Path(COOKIES_FILE).expanduser())
    return opts


def _ytdlp_extract(url: str, opts: dict, download: bool) -> dict:
    # Belt and braces: anything yt-dlp prints despite the logger lands on stderr.
    with contextlib.redirect_stdout(sys.stderr), yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=download)
        info = ydl.sanitize_info(info)
    if info.get("_type") == "playlist" and info.get("entries"):
        info = next(iter(info["entries"]))
    return info


def _find_video_file(job_dir: Path, info: dict) -> Path | None:
    for d in info.get("requested_downloads") or []:
        path = d.get("filepath")
        if path and Path(path).is_file():
            return Path(path)
    # Fallback: skip partial downloads and unmerged per-format files (video.f123.mp4).
    for path in sorted(job_dir.glob("video.*")):
        if path.suffix not in (".part", ".ytdl") and not re.match(r"video\.f\d+", path.name):
            return path
    return None


def _extract_audio(video_path: Path, audio_path: Path) -> bool:
    """Extract 16 kHz mono WAV, the format Whisper wants. Returns has_audio."""
    try:
        proc = subprocess.run(
            [shutil.which(FFMPEG) or FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error",
             "-y", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(audio_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"[ffmpeg] could not run '{FFMPEG}': {e}")
        return False
    if proc.returncode != 0:
        # "No audio stream" is an expected outcome, not worth logging.
        if "does not contain any stream" not in proc.stderr \
                and "Output file does not contain" not in proc.stderr:
            log(f"[ffmpeg] {proc.stderr.strip()[:500]}")
        audio_path.unlink(missing_ok=True)
        return False
    return audio_path.exists() and audio_path.stat().st_size > 1000


def run_download(url: str) -> dict:
    """Core implementation of download_video, kept separate from the MCP wrapper."""

    def fail(code: str, message: str, job_dir: Path | None = None, **known) -> dict:
        if job_dir is not None:
            shutil.rmtree(job_dir, ignore_errors=True)
        return EMPTY_RESULT | known | {"success": False, "job_id": "",
                                       "error_code": code, "error": message[:500]}

    try:
        p = urlparse((url or "").strip())
        host = p.hostname
    except ValueError:
        return fail("invalid_url", "Could not parse URL.")
    if p.scheme.lower() not in ("http", "https") or not host:
        return fail("invalid_url", "URL must start with http(s):// and include a host.")
    if not _host_allowed(host):
        return fail("domain_not_allowed",
                    f"Host '{host}' is not in ALLOWED_DOMAINS {ALLOWED_DOMAINS}.")

    now = datetime.now().astimezone()
    captured_at = now.isoformat(timespec="seconds")
    clean_url = resolve_short_link(normalize_url(url))
    job_id = now.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(clean_url.encode()).hexdigest()[:8]
    job_dir = MEDIA_ROOT / job_id
    known = {"captured_at": captured_at, "url": clean_url}

    try:
        job_dir.mkdir(parents=True, exist_ok=True)

        # 1) Metadata only, so we can reject long videos before downloading.
        try:
            info = _ytdlp_extract(clean_url, _base_opts(), download=False)
        except Exception as e:  # yt_dlp.utils.DownloadError and friends
            return fail(_classify_ytdlp_error(str(e)), str(e), job_dir, **known)

        webpage_url = info.get("webpage_url") or clean_url
        known |= {
            "url": normalize_url(webpage_url),
            "platform": (info.get("extractor_key") or "").lower(),
            "title": info.get("title") or "",
            "caption": info.get("description") or "",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "upload_date": info.get("upload_date") or "",  # YYYYMMDD
            "duration_sec": info.get("duration"),
            "thumbnail_url": info.get("thumbnail") or "",
        }

        duration = info.get("duration") or 0
        if duration > MAX_DURATION_SEC:
            return fail("too_long", f"Video is {int(duration)}s; limit is {MAX_DURATION_SEC}s.",
                        job_dir, **known)

        # 2) Download the video (720p max is plenty; we only need the audio + frames).
        opts = _base_opts() | {
            "format": "bv*[height<=720]+ba/b[height<=720]/b",
            "merge_output_format": "mp4",
            "outtmpl": str(job_dir / "video.%(ext)s"),
        }
        try:
            dl_info = _ytdlp_extract(webpage_url, opts, download=True)
        except Exception as e:
            return fail(_classify_ytdlp_error(str(e)), str(e), job_dir, **known)

        video_path = _find_video_file(job_dir, dl_info)
        if video_path is None:
            return fail("download_failed", "yt-dlp finished but no video file was written.",
                        job_dir, **known)

        # 3) Audio for Whisper. No audio is still a success: the caption is useful on its own.
        audio_path = job_dir / "audio.wav"
        has_audio = _extract_audio(video_path, audio_path)

        result = EMPTY_RESULT | known | {
            "success": True,
            "job_id": job_id,
            "video_path": str(video_path),
            "audio_path": str(audio_path) if has_audio else "",
            "has_audio": has_audio,
        }
        (job_dir / "metadata.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
        return result
    except Exception as e:  # last-resort guard; must never raise through MCP
        log(f"[download_video] unexpected error: {e!r}")
        return fail("download_failed", f"Unexpected error: {e}", job_dir, **known)


def run_cleanup(job_id: str) -> dict:
    """Core implementation of cleanup_job."""
    if not isinstance(job_id, str) or not JOB_ID_RE.match(job_id):
        return {"success": False, "error": "Invalid job_id format."}
    job_dir = (MEDIA_ROOT / job_id).resolve()
    if job_dir.parent != MEDIA_ROOT:
        return {"success": False, "error": "job_id resolves outside MEDIA_ROOT."}
    if not job_dir.exists():
        return {"success": True, "error": "", "note": "already gone"}
    if not job_dir.is_dir():
        return {"success": False, "error": "job path is not a folder."}
    try:
        shutil.rmtree(job_dir)
    except OSError as e:
        return {"success": False, "error": f"Could not delete job folder: {e}"}
    return {"success": True, "error": ""}


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp = Server("media-download")


@mcp.tool()
def download_video(url: str) -> dict:
    """Download a Facebook reel/video and extract its audio for transcription.

    Returns {success, job_id, captured_at, url, platform, title, caption, uploader,
    upload_date, duration_sec, thumbnail_url, video_path, audio_path, has_audio,
    error_code, error}. `caption` is the post text written by the uploader.
    On failure, error_code is one of: invalid_url, domain_not_allowed,
    login_required, not_found, rate_limited, too_long, unsupported_url,
    download_failed. If ffmpeg can't extract audio, success stays true with
    has_audio false (the caption is still useful).
    Call cleanup_job(job_id) once the capture has been filed.
    """
    return run_download(url)


@mcp.tool()
def cleanup_job(job_id: str) -> dict:
    """Delete the temp folder for a job (video + audio). Returns {success, error}."""
    return run_cleanup(job_id)


if __name__ == "__main__":
    MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
    mcp.run()
