# radar

Collector, wake gate and MCP server for the Hermes `radar` profile (industry digest on Telegram).
No LLM calls in this code: the model only judges the shortlist through `radar_server.py`'s tools.

| File | What |
|---|---|
| `radar.py` | CLI: `check`, `collect`, `gate daily|weekly`, `shortlist`, `preview`, `polls`, `status`, `telegram-test`, `init` |
| `radar_server.py` | MCP server: `radar_shortlist`, `radar_publish_digest`, `radar_item`, `radar_feedback`, `radar_interest`, `radar_save`, `radar_idea`, `radar_add_link`, `radar_status` |
| `radar_core.py` | collect, dedup, shortlist, gate, publish, polls, profile edits |
| `radar_lib.py` | config, SQLite store, HTTP (public addresses only), scoring, Telegram send-only, formatting |
| `tests/` | offline tests: `venv/bin/python -m pytest -q tests` |

Env: `RADAR_HOME` (default `~/.hermes/profiles/radar`). Config is `$RADAR_HOME/radar-wiki/config.toml`,
secrets `$RADAR_HOME/secrets/radar.env`. Python 3.12, mcp 1.x or 2.x.

Test standalone before wiring into Hermes: `radar.py check`, then
`npx @modelcontextprotocol/inspector -e RADAR_HOME=$HOME/.hermes/profiles/radar venv/bin/python radar_server.py`.
