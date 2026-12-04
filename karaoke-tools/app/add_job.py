"""Run one "Add to catalog" job in its own process:
`python -m app.add_job yt:<video id> '<json fields>'`.

The chat tools (collection_add with a YouTube link outside the catalog) start
this so the MCP call returns at once; it is the same pipeline the Mini App
runs (jobs._add: lookup, karaoke track, catalog_upsert, analysis, lyrics), and
it re-keys the song's collection entries, relations and event playlists from
yt:<id> to the new song_id when it finishes.
"""

import json
import sys

from . import ROOT  # noqa: F401  (puts karaoke-tools on sys.path)
from .config import load_env_files


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    load_env_files()
    from common import log

    from . import jobs
    key, fields = argv[1], json.loads(argv[2])
    job = jobs._new("add", key)
    jobs._run(job, jobs._add, dict(fields), None)
    log(f"[add_job] {key}: {job['status']} {job['song_id'] or job['error']} "
        + "; ".join(f"{s['step']}={'ok' if s['ok'] else 'fail'}" for s in job["steps"]))
    return 0 if job["status"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
