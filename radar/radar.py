#!/usr/bin/env python3
"""Radar command line. No LLM calls.

  radar.py check [--discover]     fetch every source once, print a table of working and failed feeds
  radar.py collect [--force]      collect, dedup, pre-score (Hermes cron runs this every 3 hours)
  radar.py gate daily|weekly      wake gate for the digest cron jobs (prints {"wakeAgent": false} to skip)
  radar.py shortlist daily|weekly print what the judge would see (for testing; marks nothing)
  radar.py preview                format a fake digest from the current shortlist (sends nothing)
  radar.py polls                  close polls older than 20h and apply the votes
  radar.py status                 counts, failing feeds, learned weights, spend today
  radar.py telegram-test          send one test message to your chat
  radar.py init                   create the database and check the wiki files
  radar.py app-menu               put a "Radar" button (opens the Mini App) next to the chat's text box

Env: RADAR_HOME (default ~/.hermes/profiles/radar), RADAR_CONFIG (default $RADAR_HOME/radar-wiki/config.toml)
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import radar_core as C  # noqa: E402
import radar_lib as L  # noqa: E402


def cmd_check(cfg, args):
    con = L.db(cfg)
    states = {r["source_id"]: r for r in con.execute("SELECT * FROM feed_state")}
    ok, bad = [], []
    for s in L.load_sources(cfg):
        if not s.enabled:
            print(f"  -    {s.id:<24} disabled")
            continue
        try:
            items, meta = C.fetch_source(cfg, s, None, discover=True)
            note = f" (discovered: {meta['url_used']})" if meta.get("discovered") else ""
            ok.append(s.id)
            print(f"  OK   {s.id:<24} {len(items):>3} items  {meta.get('url_used', '')}{note}")
            if meta.get("discovered"):
                con.execute("INSERT INTO feed_state(source_id, url_used) VALUES(?,?) ON CONFLICT(source_id) "
                            "DO UPDATE SET url_used=excluded.url_used", (s.id, meta["url_used"]))
        except Exception as e:  # noqa: BLE001
            bad.append(s.id)
            print(f"  FAIL {s.id:<24} {type(e).__name__}: {str(e)[:150]}")
    con.commit()
    print(f"\n{len(ok)} working, {len(bad)} failed: {', '.join(bad) or 'none'}")
    print("Discovered feeds are remembered. Copy them into sources.toml as url = \"...\" to make them permanent.")
    _ = states
    return 0 if ok else 1


def cmd_gate(cfg, args):
    mode = args[0] if args else "daily"
    try:
        wake, why = C.gate(cfg, mode)
    except Exception as e:  # noqa: BLE001 - never wake the agent on a broken gate
        L.log(cfg, f"gate {mode} error: {e}")
        print(f"radar gate error: {e}")
        print(json.dumps({"wakeAgent": False}))
        return 0
    L.log(cfg, f"gate {mode}: wake={wake} ({why})")
    print(f"radar {mode}: {why}")
    print(json.dumps({"wakeAgent": bool(wake)}))
    return 0


def cmd_collect(cfg, args):
    res = C.collect(cfg, force="--force" in args)
    if sys.stdout.isatty() or "--verbose" in args:
        print(json.dumps(res, indent=2))
    # Hermes no-agent cron: empty stdout = silent. Speak up only when most feeds are failing.
    elif res["sources_run"] and len(res["errors"]) > res["sources_run"] / 2:
        print(f"Radar collector: {len(res['errors'])} of {res['sources_run']} feeds failed. "
              f"Run `radar.py check` on the Mac.")
    return 0


def cmd_shortlist(cfg, args):
    mode = args[0] if args else "daily"
    con = L.db(cfg)
    rows = C.candidates(cfg, con, mode)
    for r in rows:
        print(f"#{r['id']:<5} {r['prescore']:>5}  {r['source_name'][:22]:<22} {r['title'][:80]}")
        print(f"       {' '.join(json.loads(r['reasons']))}")
    print(f"\n{len(rows)} items ({mode})")
    return 0


def cmd_preview(cfg, args):
    con = L.db(cfg)
    rows = C.candidates(cfg, con, "daily")[:5]
    for r in rows:
        r.update(tag="Read", why="(the judge writes this line)")
    print(L.to_markdown(L.format_daily(cfg, rows, "(post angle from the judge)", "preview, nothing sent")))
    return 0


def cmd_init(cfg, args):
    L.db(cfg)
    missing = [f for f in ("config.toml", "interest-profile.md", "sources.toml", "reading-list.md")
               if not (cfg.wiki / f).exists()]
    print(f"database: {cfg.state / 'radar.db'}")
    print(f"wiki: {cfg.wiki}  missing: {missing or 'nothing'}")
    terms = L.load_profile(cfg)
    print(f"interest profile: {len(terms)} terms; sources: {len(L.load_sources(cfg))}")
    s = L.load_secrets(cfg)
    print("secrets: " + ", ".join(f"{k}={'set' if s.get(k) else 'MISSING'}"
                                  for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "OPENROUTER_API_KEY")))
    print(f"ideas file: {cfg.ideas_file or 'NOT SET (idea N will refuse until you set it)'}")
    return 0 if not missing else 1


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cfg = L.load_config()
    cmd, args = argv[0], argv[1:]
    if cmd == "check":
        return cmd_check(cfg, args)
    if cmd == "collect":
        return cmd_collect(cfg, args)
    if cmd == "gate":
        return cmd_gate(cfg, args)
    if cmd == "shortlist":
        return cmd_shortlist(cfg, args)
    if cmd == "preview":
        return cmd_preview(cfg, args)
    if cmd == "polls":
        print(json.dumps(C.collect_polls(cfg, force="--force" in args), indent=2))
        return 0
    if cmd == "status":
        print(json.dumps(C.status(cfg), indent=2))
        return 0
    if cmd == "telegram-test":
        L.tg_send(L.load_secrets(cfg), "<b>Radar</b> test message: sending works.")
        print("sent")
        return 0
    if cmd == "init":
        return cmd_init(cfg, args)
    if cmd == "app-menu":
        url = cfg.raw.get("app", {}).get("url", "").strip()
        if not url.startswith("https://"):
            print("Set [app] url = \"https://...\" in config.toml first (your Tailscale Funnel address).")
            return 1
        s = L.load_secrets(cfg)
        if not s.get("TELEGRAM_CHAT_ID", "").isdigit():
            print("TELEGRAM_CHAT_ID in secrets/radar.env is empty or not a number. Put your numeric Telegram id there.")
            return 1
        L.tg_call(s, "setChatMenuButton", {"chat_id": int(s["TELEGRAM_CHAT_ID"]),
                                           "menu_button": {"type": "web_app", "text": "Radar", "web_app": {"url": url}}})
        print(f"menu button set: {url}")
        return 0
    print(f"unknown command {cmd}\n{__doc__}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
