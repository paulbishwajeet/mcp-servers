#!/usr/bin/env python3
"""Manual smoke test: run download_video once, outside MCP.

Usage:
  venv/bin/python try_download.py <url>

Prints the JSON result to stdout and file sizes to stderr. Env vars
(MEDIA_ROOT, FFMPEG_PATH, COOKIES_FILE, ...) are read the same way as the
server. The job folder is left in place so you can inspect it; delete it
with cleanup_job or `rm -rf`.
"""

import json
import sys
from pathlib import Path

import server


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    server.MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
    result = server.run_download(sys.argv[1])
    print(json.dumps(result, indent=2, ensure_ascii=False))
    for key in ("video_path", "audio_path"):
        if result.get(key):
            size = Path(result[key]).stat().st_size
            print(f"{key}: {size / 1_000_000:.1f} MB", file=sys.stderr)
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
