"""Re-analyse one song's karaoke track in its own process:
`python -m app.track_job <song_id>`.

The chat tool karaoke_set_track starts this so the MCP call returns at once;
it is the Mini App's re-analysis (jobs._reanalyse: download, measure bpm,
key, energy and duration, clean up).
"""

import sys

from . import ROOT  # noqa: F401  (puts karaoke-tools on sys.path)
from .config import load_env_files


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    load_env_files()
    from common import log

    from . import jobs
    job = jobs._new("reanalyse", argv[1])
    jobs._run(job, jobs._reanalyse, argv[1])
    log(f"[track_job] {argv[1]}: {job['status']} {job['error']} "
        + "; ".join(f"{s['step']}={'ok' if s['ok'] else 'fail'}" for s in job["steps"]))
    return 0 if job["status"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
