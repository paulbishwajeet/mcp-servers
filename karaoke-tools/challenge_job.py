#!/usr/bin/env python3
"""The daily challenge job (launchd: com.bishpaul.karaoke-challenge).

    venv/bin/python challenge_job.py send            # what launchd runs daily
    venv/bin/python challenge_job.py send --force    # send again today
    venv/bin/python challenge_job.py install         # write + load the launchd job at the set time
    venv/bin/python challenge_job.py plist           # print the plist it would write

Reads the bot token from the Hermes profile's .env (like the app server), so
no secret is ever written into the plist.
"""

import json
import plistlib
import sys

from app.config import load_env_files

import challenge


def main(argv: list[str]) -> int:
    load_env_files()
    cmd = argv[1] if len(argv) > 1 else "send"
    if cmd == "send":
        r = challenge.challenge_send(force="--force" in argv)
        print(json.dumps({k: v for k, v in r.items() if k != "text"}, ensure_ascii=False))
        return 0 if r.get("success") else 1
    if cmd == "install":
        r = challenge.install_plist(challenge.load_settings()["time"])
        print(json.dumps(r, indent=1))
        return 0 if r["loaded"] else 1
    if cmd == "plist":
        sys.stdout.write(plistlib.dumps(challenge.plist_dict(challenge.load_settings()["time"])).decode())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
