# media-download

A local MCP (Model Context Protocol) server that downloads a Facebook reel
or video with [yt-dlp](https://github.com/yt-dlp/yt-dlp), extracts a
16 kHz mono WAV with [ffmpeg](https://ffmpeg.org/) for Whisper, and hands
back the post's caption and metadata as plain text.

It is the first half of the **Curator** Hermes profile's pipeline:

```
Telegram link -> media-download (video + audio.wav + caption)
              -> whisper-transcribe (transcript)
              -> LLM classifies/summarizes text -> wiki note
              -> cleanup_job (temp files deleted)
```

## Why local-only

- Video and audio are downloaded to a temp folder on this Mac and never
  leave it. They are never uploaded anywhere or returned to the LLM.
- Only text comes back from the tools: caption, title, uploader, dates,
  and local file paths that the `whisper-transcribe` server reads.
- The only network traffic is to the allowed sites themselves
  (`ALLOWED_DOMAINS`): yt-dlp fetching the video, plus one redirect lookup
  for Share-button links.
- Logs (to stderr only) contain yt-dlp/ffmpeg warnings and errors, never
  captions or transcripts.

## What it exposes

Two MCP tools.

### `download_video(url: str) -> dict`

1. Validates the URL: `http`/`https` only, and the host must be in
   `ALLOWED_DOMAINS` (exact host or a subdomain of it, so
   `facebook.com.evil.com` is rejected). Bad URLs fail without any network
   request.
2. Normalizes it: forces https, strips tracking params (`mibextid`,
   `rdid`, `share_url`, `s`, `fs`, `ref`, `refsrc`, `__tn__`, `__cft__`,
   `sfnsn`, `extid`), drops the fragment and trailing slash, maps
   `m.facebook.com` to `www.facebook.com`. The same reel shared twice
   gives the same URL, which is what makes dedupe work.
3. Resolves Share-button links (`facebook.com/share/r/<code>`,
   `/share/v/<code>`, `fb.watch/<code>`), which yt-dlp can't handle
   directly, by following the redirect with a desktop browser User-Agent.
   The final URL is used only if it's a video page (`/reel/<digits>`,
   `/watch`, `/<page>/videos/`) on an allowed host; otherwise the original
   is kept (Facebook sometimes redirects to its login page).
4. Creates `MEDIA_ROOT/<job_id>/`, where
   `job_id = YYYYMMDD-HHMMSS-<first 8 hex of sha1(clean_url)>`.
5. Runs a yt-dlp metadata pass first; videos longer than
   `MAX_DURATION_SEC` are rejected before downloading.
6. Downloads at most 720p, merged to `video.mp4`.
7. Extracts `audio.wav` (`-vn -ac 1 -ar 16000`). If there's no audio
   stream, the call still succeeds with `has_audio: false`.
8. Writes the result to `metadata.json` in the job folder.

Success:

```json
{
  "success": true,
  "job_id": "20261011-183012-3fa9c1d2",
  "captured_at": "2026-10-11T18:30:12-07:00",
  "url": "https://www.facebook.com/reel/1234567890123456",
  "platform": "facebook",
  "title": "…",
  "caption": "The post text written by the uploader…",
  "uploader": "Some Page",
  "upload_date": "20261009",
  "duration_sec": 47.3,
  "thumbnail_url": "https://scontent…",
  "video_path": "/Users/…/media-tmp/20261011-183012-3fa9c1d2/video.mp4",
  "audio_path": "/Users/…/media-tmp/20261011-183012-3fa9c1d2/audio.wav",
  "has_audio": true,
  "error_code": "",
  "error": ""
}
```

Failure: the same keys, with `success: false`, `job_id: ""`, an
`error_code`, an `error` message (max 500 chars), and whatever metadata was
already known (for `too_long`, the full caption and duration). The job
folder is deleted on any failure.

| `error_code` | Meaning |
|---|---|
| `invalid_url` | Not an `http(s)://` URL with a host |
| `domain_not_allowed` | Host not in `ALLOWED_DOMAINS` |
| `login_required` | Facebook wants a login (or the post is private); see `COOKIES_FILE` |
| `not_found` | 404, removed, or "not available" |
| `rate_limited` | HTTP 429 / rate limit; try again later |
| `too_long` | `duration_sec > MAX_DURATION_SEC` |
| `unsupported_url` | yt-dlp has no extractor for this URL (often an unresolved share link) |
| `download_failed` | Anything else (often an outdated yt-dlp) |

### `cleanup_job(job_id: str) -> dict`

Deletes `MEDIA_ROOT/<job_id>/`. `job_id` must match
`^[0-9]{8}-[0-9]{6}-[0-9a-f]{8}$` and resolve to a direct child of
`MEDIA_ROOT` (no `../`, no symlinks pointing elsewhere).

```json
{"success": true, "error": ""}
{"success": true, "error": "", "note": "already gone"}
{"success": false, "error": "Invalid job_id format."}
```

## Environment variables

See `.env.example`. Hermes sets these in the `env:` block of
`config.yaml`; the server does not read a `.env` file.

| Var | Default | Purpose |
|---|---|---|
| `MEDIA_ROOT` | `~/.hermes/profiles/curator/media-tmp` | Temp job folders (created on startup) |
| `ALLOWED_DOMAINS` | `facebook.com,fb.watch` | Comma-separated host allowlist |
| `MAX_DURATION_SEC` | `900` | Skip longer videos |
| `COOKIES_FILE` | unset | Optional Netscape cookies.txt from a **throwaway** Facebook account |
| `FFMPEG_PATH` | `ffmpeg` | Full path recommended: `/usr/local/bin/ffmpeg` |

## Install

### 1. Homebrew dependencies

```bash
brew install ffmpeg python@3.12
```

Verify:

```bash
which ffmpeg        # /usr/local/bin/ffmpeg on an Intel Mac
python3.12 --version
```

### 2. Python virtual environment

Like the other servers here, this one has its own venv, separate from
Hermes Agent's environment.

```bash
cd media-download
python3.12 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/pip install -r requirements-dev.txt   # pytest, for the test suite
```

`yt-dlp` is deliberately unpinned. Facebook changes often and yt-dlp
releases fixes quickly, so you'll want to upgrade it regularly (see
Troubleshooting).

## Testing (three stages)

### A. Unit tests (offline)

```bash
venv/bin/python -m pytest
```

These need no internet: URL validation, normalization, share-link
handling, `cleanup_job` path safety, error classification, and an MCP
protocol test that starts `server.py` over stdio and checks the tool list.

### B. A real download, outside MCP

```bash
MEDIA_ROOT=/tmp/curator-test FFMPEG_PATH=/usr/local/bin/ffmpeg \
  venv/bin/python try_download.py "https://www.facebook.com/reel/<number>"
```

This prints the JSON result to stdout and the file sizes to stderr. Check
that `caption` is filled in and `has_audio` is `true`. The job folder is
left in place for you to inspect; delete it when you're done:

```bash
rm -rf /tmp/curator-test/<job_id>
```

### C. MCP Inspector

```bash
npx @modelcontextprotocol/inspector \
  -e MEDIA_ROOT=/tmp/curator-test -e FFMPEG_PATH=/usr/local/bin/ffmpeg \
  venv/bin/python server.py
```

This opens the Inspector in your browser. Under **Tools**, call
`download_video` with a reel URL, then `cleanup_job` with the returned
`job_id`. Hermes gets exactly the same JSON.

## Wiring into Hermes

In `~/.hermes/profiles/curator/config.yaml`:

```yaml
mcp_servers:
  media_download:
    command: "/Users/bishpaul/workspace/github/mcp-servers/media-download/venv/bin/python"
    args: ["/Users/bishpaul/workspace/github/mcp-servers/media-download/server.py"]
    env:
      MEDIA_ROOT: "/Users/bishpaul/.hermes/profiles/curator/media-tmp"
      ALLOWED_DOMAINS: "facebook.com,fb.watch"
      MAX_DURATION_SEC: "900"
      FFMPEG_PATH: "/usr/local/bin/ffmpeg"
```

Use the venv's own `python` so this server's dependencies are the ones
loaded. Use absolute paths everywhere: Hermes runs under launchd and
doesn't share your shell's PATH or working directory.

## Troubleshooting

- **`login_required` on most reels.** Facebook increasingly hides reels
  from logged-out clients. Export cookies (Netscape `cookies.txt` format)
  from a browser logged in to a **throwaway** Facebook account and set
  `COOKIES_FILE` to its path. Never use your main account: automated
  downloads can get the account flagged or locked. `cookies*.txt` is
  gitignored, but keep the file outside this repo anyway.
- **Downloads that used to work now fail** (`download_failed`, "Cannot
  parse data", "Unsupported URL" on a normal reel). Facebook changed
  something; upgrade yt-dlp and restart the gateway:

  ```bash
  venv/bin/pip install -U yt-dlp
  launchctl stop <hermes-gateway-label>
  launchctl start <hermes-gateway-label>
  ```

  Use `launchctl stop` / `launchctl start`, not `launchctl kickstart`,
  which doesn't actually restart the gateway on this machine.
- **Share links fail** (`unsupported_url` or `login_required` for a
  `facebook.com/share/r/...` or `fb.watch/...` link). The redirect landed
  on a login page. Open the link in a browser and send the
  `facebook.com/reel/<number>` URL instead.
- **`has_audio: false` on everything.** ffmpeg isn't being found. Set
  `FFMPEG_PATH` to the full path (`/usr/local/bin/ffmpeg`); under launchd,
  a bare `ffmpeg` usually isn't on PATH.
- **The server connects and then dies, or Hermes reports JSON/protocol
  errors.** Something printed to stdout. stdout is the MCP protocol
  channel, so any `print()` without `file=sys.stderr`, or a library writing
  to stdout, breaks it. All logging in `server.py` goes to stderr; keep it
  that way when editing.
