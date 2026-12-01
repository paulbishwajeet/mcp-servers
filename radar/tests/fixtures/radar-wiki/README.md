# radar-wiki

Durable memory for the Hermes `radar` profile (industry digest). Private repo.

| File | What | Who writes it |
|---|---|---|
| `config.toml` | windows, weights, budget | you |
| `interest-profile.md` | keyword tiers for the pre-score | you, and the bot on `more`/`less` |
| `sources.toml` | feeds and APIs with group weights | you |
| `reading-list.md` | `save N` | the bot (append only) |
| `digests/` | every digest sent, as markdown | the bot |
| `log.md` | profile edits the bot made | the bot (append only) |

The SQLite store (`../state/radar.db`) is not in git: it's rebuilt from the feeds, and learned weights
can be re-learned. Back it up with the daily sync script if you want to keep them.
