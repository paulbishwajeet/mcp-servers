#!/usr/bin/env python3
"""Manual smoke test: run transcribe_audio once, outside MCP.

Usage:
  venv/bin/python try_transcribe.py <audio-or-video-file>

Treats the file's own folder as MEDIA_ROOT for this run only, so any local
file works. Prints the JSON result to stdout.
"""

import json
import os
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(sys.argv[1]).expanduser().resolve()
    language = sys.argv[2] if len(sys.argv) == 3 else ""
    os.environ["MEDIA_ROOT"] = str(path.parent)  # must be set before server is imported

    import server

    result = server.run_transcribe(str(path), language)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
