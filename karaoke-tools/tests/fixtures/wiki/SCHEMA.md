# SCHEMA: KaraokeGayak repertoire

This file defines the data format. Any agent or tool that reads or writes this repo must follow it. Changes to this file need Neel's explicit approval.

## Files

| Path | What |
|---|---|
| `catalog/songs.csv` | One row per song. The source of truth. |
| `catalog/review.csv` | Problems waiting for Neel: unsure matches, missing lyrics, failed steps. |
| `catalog/rejected.csv` | Karaoke tracks Neel marked 👎 for a song: `song_id,video_id,reason,rejected_on`. Hidden from that song's alternate-track searches. |
| `lyrics/<song_id>.txt` | Hinglish lyrics for one song (plus chords if found). |
| `events/<YYYY-MM-DD>-<slug>.md` | One file per show, from `events/_TEMPLATE.md`. |
| `index/anilchauhan.csv` | Cached video list of the Anil Chauhan Karaoke channel: `video_id,title,url,duration_sec,indexed_on`. |
| `log.md` | Append-only change log. |
| `feedback/relations.csv` | Append-only 👍/👎 feedback on suggestion pairs: does song Y fit after/with reference X. |
| `ranking.yaml` | Weights the `suggest` tool ranks with. Git-tracked; tune freely. |
| `collections/index.csv` | Named song collections ("🚗 Road trip", "📚 To learn"): open-ended lists with no date and no feedback. One row per collection. |
| `collections/items.csv` | The songs in each collection, one row per (collection, song). |
| `challenges/<YYYY-MM-DD>.json` | One daily practice challenge (written by karaoke-tools' `challenge_send`/`challenge_build`): `date`, `picks` (`song_key`, `title`, `section` catalog/youtube, `reason`, `seed_key`/`seed_title` for YouTube picks, `karaoke_url`, `original_url`), and the `settings` used. Never edited by hand. |

## CSV format rules

- UTF-8, comma-separated, every text field double-quoted, header row exactly as below.
- Multi-value fields use `;` with no spaces around it: `romantic;longing`.
- Empty means unknown. Never write `N/A`, `none`, or `?`.
- Rows are sorted by `song_id`. Writes replace the whole file atomically (write temp file, then rename).
- `song_id` is permanent: lowercase ASCII slug of the title, plus `-<year>` when the year is known, plus `-2`, `-3` on collision. Example: `pal-pal-dil-ke-paas-1973`. Never change an existing id; it links lyrics and events.
- A version of a song (unplugged, remix, ...) gets its own id: the base song's id plus the version, e.g. `pal-pal-dil-ke-paas-1973-unplugged`. Rows created before versions existed keep their older ids (`pal-pal-dil-ke-paas-unplugged-1973`).

## `songs.csv` columns

| Column | Type | Meaning / allowed values |
|---|---|---|
| song_id | slug | see above |
| title | text | Song title in Hinglish, common spelling ("Pal Pal Dil Ke Paas"), without a version suffix |
| version | enum | `original`, `unplugged`, `remix`, `reprise`, `lofi`, `female`, `male`, `sad`, `live`, `mashup`, `cover`. Empty means `original`. |
| version_of | slug | song_id of the base song for a version row; empty for `original` |
| film | text | Film or album name; `non-film` for private albums/singles |
| year | int | Film release year |
| singers | multi | Original singers, full names ("Kishore Kumar;Lata Mangeshkar") |
| music_director | multi | ("Kalyanji-Anandji" counts as one value) |
| lyricist | multi | |
| language | enum | `hindi`, `urdu`, `punjabi`, `bengali`, `english`, `mixed` |
| voice_type | enum | `solo-male`, `solo-female`, `duet-mf`, `duet-mm`, `duet-ff`, `group` |
| era | enum | `pre-1960`, `1960s`, `1970s`, `1980s`, `1990s`, `2000s`, `2010s`, `2020s` (from year) |
| bpm | number | Measured from the karaoke track, one decimal |
| tempo_class | enum | `slow` (< ~85 BPM felt), `medium`, `fast` (> ~120 BPM felt). The *felt* tempo, checked against knowledge of the song, because measured BPM can be half or double. |
| musical_key | text | Key of the karaoke track as measured, e.g. `D major`, `A minor` |
| energy | int 1-5 | 1 = very soft, 5 = full-on dance/party |
| duration_sec | int | Of the karaoke track |
| genre | multi | `romantic-ballad`, `sad`, `peppy`, `dance-party`, `disco`, `qawwali`, `sufi`, `ghazal`, `classical-based`, `folk`, `bhangra-punjabi`, `bhajan-devotional`, `patriotic`, `cabaret`, `item`, `rock`, `lullaby`, `comedy` |
| mood | multi | `romantic`, `happy`, `playful`, `sad`, `longing`, `nostalgic`, `energetic`, `calm`, `devotional`, `philosophical`, `celebratory`, `inspirational` |
| emotion | multi | Finer-grained feeling from the lyrics, free text but short: `first-love`, `heartbreak`, `separation`, `yearning`, `friendship-bond`, `teasing`, `gratitude`, `hope`, `pride`, `loneliness`, `devotion`, `joy-of-life` |
| theme | multi | `love`, `separation`, `friendship`, `rain-monsoon`, `nature`, `travel-journey`, `night-moon`, `youth-college`, `family-mother`, `wedding`, `festival`, `patriotism`, `life-philosophy`, `dance`, `beauty-praise`, `farewell` |
| situation | multi | `wedding`, `sangeet`, `anniversary`, `birthday`, `farewell`, `reunion`, `holi`, `diwali`, `navratri`, `independence-day`, `valentines`, `new-year`, `house-party`, `opener`, `closer`, `late-evening`, `rainy-day`, `road-trip`, `antakshari` |
| singalong | int 1-5 | How readily a mixed Indian crowd sings along |
| karaoke_url | url | Best YouTube karaoke link (Anil Chauhan preferred) |
| karaoke_alt_urls | multi | Up to 3 backup links, newest first |
| karaoke_alt_labels | text | What the main and backup tracks are, for the player tabs: `<video id>:<label>` joined with `;`, e.g. `AbCdEfGhIjK:Lower key −2`. Labels of links no longer on the row are dropped |
| karaoke_channel | text | Channel of `karaoke_url` |
| karaoke_locked | bool | `true` when Neel picked `karaoke_url` by hand: tools never replace it automatically (dead-link checks still report it) |
| lyrics_file | path | `lyrics/<song_id>.txt`, empty if missing |
| lyrics_source | enum | `genius`, `smule`, `ultimate-guitar`, `musixmatch`, `geetmanjusha`, `hindigeetmala`, `lyricsindia`, `other-web`, `neel`, `transliterated` |
| lyrics_url | url | Page the lyrics came from |
| added_from | enum | `local-mp3`, `youtube-link`, `song-name` |
| added_on | date | YYYY-MM-DD |
| status | enum | `ready`, `practicing`, `wishlist`, `retired`. New songs from the local folder start as `practicing` until Neel confirms; everything else starts as `wishlist`. |
| my_key_change | int | Semitones Neel shifts from the karaoke track, e.g. `-2`. Empty = unknown, `0` = as is. |
| notes | text | Neel's performance notes |
| times_performed | int | From events |
| crowd_score | number | Average outcome across events: standout = 3, good = 2, weak = 1 |
| my_rating | int 1-10 | Neel's personal rating of the song, 10 = favourite and most comfortable, 5 and below = needs practice. Empty = unrated. Setting it sets `status`: 6-10 = ready, 1-5 = practicing (clearing it leaves status alone). |
| rated_on | date | When my_rating was last set |
| last_performed | date | From events |
| confidence | enum | `high`, `medium`, `low`: confidence in the song identification and metadata |
| needs_review | bool | `true` if anything in the row is uncertain; a matching row exists in review.csv |

## `review.csv` columns

`logged_at, song_id, source_ref, problem, details, resolved`
- `problem` is one of `unsure-match`, `no-lyrics`, `lyrics-mismatch`, `no-karaoke-link`, `dead-link`, `analysis-failed`, `metadata-conflict`.
- `source_ref` is the mp3 path, YouTube URL or song name that started it.
- `resolved` is `false` until fixed, then `true` (rows are not deleted).

## Versions

A version (Unplugged, Remix, Reprise, Lo-fi, female/male, ...) is a different song to sing: its own karaoke track, tempo, key, rating, status and event history. So it is its **own row**, never a tab of the original:

- `version` says which version; `version_of` points at the base song's `song_id`.
- `title` is stored without a suffix; every display adds it: `Pal Pal Dil Ke Paas (Unplugged)`.
- A version without its own lyrics file uses the base song's (`lyrics/<base song_id>.txt`); reprises often have their own.
- Suggestion lists show one version of a song at a time; an event or collection can hold any version on purpose.

## `rejected.csv` columns

`song_id, video_id, reason, rejected_on`
- One row per 👎 Bad track: that video is never offered again as a karaoke track for that song. `song_id` may be `yt:<video_id>` for a song still being added (rewritten to its `song_id` when the add finishes).
- `rejected_on` is `YYYY-MM-DD`; `reason` is optional free text. Rows are deleted only by Undo.

## `feedback/relations.csv` columns

`logged_at, reference_key, reference_title, song_key, song_title, verdict, request_type, request_text`
- One row per 👍/👎 tap on a suggestion: is `song_key` a good pick after/with `reference_key`? It is about the pair, never about the song alone.
- `verdict` is one of `up`, `down`, `like`, `unlike`. `like`/`unlike` come from the Mini App's ♥: a pair is liked when its latest `like`/`unlike` row is `like` (older `up` rows count as likes). `up`/`down` are the older chat-poll feedback.
- `request_type` is one of `like`, `after`, `next`, `plan`.
- Keys: a catalog `song_id`; `yt:<video_id>` for a song outside the catalog (rewritten to its `song_id` when the song is added); `query:<words>` for a request with no reference song (lowercase words, sorted, stopwords removed, e.g. `query:old peppy`).
- Append-only, except that a second tap on the same pair within the same request replaces the first.
- Session state (which number maps to which song in the last suggestion list) lives outside this repo, in the karaoke-tools `STATE_ROOT`.

## `collections/` files

`collections/index.csv` columns: `collection_id, name, emoji, description, created_on, sort_order, archived`
- `collection_id` is a permanent slug of the first name (`road-trip`, plus `-2`, `-3` on collision); renaming keeps it.
- `name` is unique (ignoring case); `emoji` is one emoji or empty; `created_on` is `YYYY-MM-DD`.
- `sort_order` (int) is the order on the Collections tab, smallest first; rows are sorted by it.
- `archived` is `true` or `false`. Archived collections are hidden from the save sheet but keep their songs.
- When the file doesn't exist yet, the tools create it with 🎤 Next event, 🚗 Road trip and 📚 To learn.

`collections/items.csv` columns: `collection_id, song_key, position, note, added_on, added_from`
- `song_key` is a catalog `song_id`, or `yt:<video_id>` while an outside song is being added to the catalog (rewritten to its `song_id` when the add finishes, like relations). A song is at most once per collection, and can be in several collections.
- `position` (int, from 1) is Neel's order within the collection; `note` is a short free-text note; `added_on` is `YYYY-MM-DD`.
- `added_from` is one of `similar`, `challenge`, `event`, `catalog`, `chat`, `pinned`.
- Rows are sorted by `collection_id`, then `position`. Deleting a collection removes its rows here and never touches `songs.csv`.
- Saving an outside song (a YouTube link not in the catalog) adds it to the catalog automatically with status `wishlist`.

## Lyrics files

```
# Pal Pal Dil Ke Paas
# Blackmail (1973) | Kishore Kumar | source: genius | https://...

<lyrics in Hinglish, verses separated by a blank line>

## Chords (optional, from ultimate-guitar)
...
```

## Event files

Copy `events/_TEMPLATE.md`. After an event, update `times_performed`, `crowd_score` and `last_performed` for every song in the set.

The Mini App's Event Planner reads and writes the same files. It adds these front-matter keys (all optional):

- `time`: `HH:MM` (24 h).
- `song_count`: how many songs are planned.
- `theme`: `;`-separated, usually `situation`/`theme` values, plus free text.
- `instructions`: Neel's plain-English brief, as a quoted string.
- `parsed_filters`: what the app read from the instructions, as one-line JSON.
- `hidden`: `;`-separated song keys marked "not for this event".
- `status`: `draft` (being built), `planned` (locked in), or `performed` (feedback done).

The set-list table gains `Skipped` (`yes` when the song wasn't sung) and `Comment` (how it went) columns. A `song_id` cell may hold `yt:<video_id>` for a song outside the catalog. The app rewrites only the front matter, the set-list table, and the bullets under "Audience requests" and "What worked / what I'd change"; any other text is kept.

`event_apply` counts events whose `status` is `performed` or missing (older files), never `draft` or `planned`, and leaves out skipped songs. Applying a draft or planned event marks it `performed`.

## Rules for any agent

1. Read the file before writing; never rely on memory of its contents.
2. Never delete a song row. Use `status: retired`.
3. Only use values from the allowed lists. If a new value is really needed, propose it to Neel; don't invent it.
4. Never store audio in this repo.
5. Log every add, update and event in `log.md`.
