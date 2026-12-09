#!/usr/bin/env python3
"""Migration of the repertoire's catalog/songs.csv to the current SCHEMA.md.

1. Header: adds my_rating, rated_on (V1) and version, version_of,
   karaoke_locked (V2), karaoke_alt_labels (V3). Safe to run again: nothing happens when it's current.
2. Versions: rows made before versions existed carry the version in the
   title ("Tum Se Hi (Unplugged)"). With --versions it lists what would move
   to version/version_of; with --versions --apply it moves them. Ids never
   change.
3. Labels: tracks saved before karaoke_alt_labels get a name from their
   YouTube title ("Lower key −2", "Female Version"); --labels lists them,
   --labels --apply saves them. Needs the network (oEmbed, ~0.3 s a link).

Stop the Hermes gateway first: a karaoke-tools process started before the
upgrade still expects the old header.

Usage: WIKI_ROOT=... venv/bin/python migrate.py [--versions | --labels] [--apply]
"""

import json
import sys

import catalog
from common import SchemaError


def main(argv: list[str]) -> int:
    try:
        result = catalog.migrate_songs_csv()
        if "--versions" in argv:
            result = {"header": result, "versions": catalog.migrate_versions(apply="--apply" in argv)}
        elif "--labels" in argv:
            import tracks
            import logging

            import youtube
            youtube._StderrLogger.warning = lambda self, msg: None  # yt-dlp format/signature noise: titles still come
            logging.getLogger("yt_dlp").setLevel(logging.ERROR)
            result = {"header": result, "labels": tracks.backfill_labels(
                apply="--apply" in argv, progress=lambda m: print(m, file=sys.stderr, flush=True))}
    except SchemaError as e:
        print(json.dumps({"success": False, "error": str(e)}))
        return 1
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
