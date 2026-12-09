# KaraokeGayak Mini App: Specification v1

Based on Neel's spec of 2026-11-06 (Suggest Similar, then Event Planner), refined. Items marked **[change]** or **[added]** are my suggestions; everything else is Neel's original intent. Open questions are in §9.

## 1. Overview

A Telegram Mini App inside the KaraokeGayak bot. It's backed by the Hermes agent and the `karaoke-tools` code running on Neel's MacBook. It helps a karaoke singer build and use a catalog of songs/tracks, discover similar songs, and plan and review events.

The app and the chat agent share the same data (`karaoke-gayak-wiki` repo: songs.csv, lyrics, events, feedback) and the same ranking code. The chat stays for natural requests (adding songs, shayari, questions). The app is for anything with lists and taps.

## 2. Scope

| Feature | Version | Notes |
|---|---|---|
| Suggest Similar | **v1** | §4 |
| Song edit / save to catalog | **v1** | part of Suggest Similar (§4.6) |
| Home screen with search **[added]** | **v1** | §3.2 |
| Event Planner: list, create, edit | **v1** | §5 |
| Event Feedback | **v1** | §5.6, part of the Event Planner |
| Daily challenge | added 2026-11-19 | §5A |
| Collections | added 2026-12-03 | §5B |

## 3. Opening the app

### 3.1 From a chat request
- Neel types e.g. "suggest similar songs of Pal Pal Dil Ke Paas", "give me songs like Tum Hi Ho", "let's plan an event", "feedback of last event". The agent opens the matching page: Suggest Similar, Events (new event form), or the Feedback view of the most recent past event.
- **[change] The agent can't open the app by itself.** Telegram only opens a Mini App when the user taps a button. So the agent replies with one short line and a button, e.g. *"Similar to Pal Pal Dil Ke Paas"* with **[🎵 Open]**. One tap opens the app directly on that page.
  - Technically this is a `web_app` button (or a `t.me/<bot>/<app>?startapp=<code>` link) sent by a new karaoke-tools tool, `open_app(view, seed)`. The start code can only be a short ID (64 safe characters max), so the server stores the request and passes its ID.
- **[change] No slash commands.** Hermes reserves `/...` for itself (that's what broke `/stats`), so `/event planner` won't reach the agent. Use plain words ("plan an event"), or the menu button below.

### 3.2 From the bot's menu button **[added]**
- Set the bot's menu button (bottom-left of the chat) to **🎵 KaraokeGayak**. It opens the app's **Home**: a search box, "recent seeds", and (in v2) Events.
- This means the app works without typing a command at all, which is handy at events.

## 4. Suggest Similar

### 4.1 Getting the results
Input: a seed song (title, or a YouTube link). The seed doesn't have to be in the catalog.

1. **Catalog section:** the 10 best catalog matches, using the existing `suggest` ranking (`ranking.yaml`): YouTube Mix overlap, your like-links (§4.4), rating, status, crowd score, and closeness in era / tempo / energy / mood / genre to the seed.
   **[change]** Title isn't a similarity signal (two songs with similar names aren't similar), so it's used only to *find* the seed, not to rank.
2. **YouTube Mix section** (decided: **seed with the original song, show karaoke tracks**): the seed's YouTube Mix is fetched from the *original* song video (better variety), then each result is turned into its **karaoke track**: taken from the catalog if the song is there, otherwise looked up as "<title> karaoke" (Anil Chauhan channel index first, which is instant, then a YouTube search). Songs with no karaoke track found stay in the list marked "no karaoke track". The 10 best songs (YouTube + YouTube Music) that are **not** in the catalog, ranked by mix position and your like-links.
3. Exclude the seed itself, duplicates, and jukebox/compilation videos.
4. **[added] Speed:** karaoke lookups run in parallel and are cached per song, so only new songs cost a search. The catalog section shows immediately. The YouTube Mix section fills in a few seconds later with a loading indicator. Mix results are cached per seed for 24 hours, so Next, Back and re-opening are instant.
5. **[added] 🎯 Your song, pinned on top.** However Suggest Similar opens (Home search, a chat `open_app` link, or ↪ Similar on a row), the seed itself is the first row, marked **🎯 Your song**, so you can play the exact track you had in mind straight away.
   - **In the catalog:** pinned at the top of *From your catalog*, with its catalog karaoke link. It's there at once, before the YouTube Mix loads. A pasted YouTube link that is a catalog song's karaoke link (or an alternate link) counts as that catalog song.
   - **Not in the catalog:** pinned at the top of *YouTube Mix (not in catalog)*, with its karaoke track found the usual way (`karaoke_find("<title> karaoke")`: Anil Chauhan index first, then a search). A pasted link plays that exact video. ↪ Similar on an outside row keeps the karaoke track that row was playing. The Original tab plays the original video the mix was seeded from.
   - **No karaoke track found:** the row still shows, marked "No karaoke track found", with a **Search on YouTube** button (a YouTube search for "<title> karaoke").
   - **Unsure match:** when the typed title closely matches more than one catalog song (the same title in another film, an unplugged or remix version), the best match is pinned and a small **Not this one?** link lists up to 3 alternatives. Picking one re-seeds the page. A seed given as an exact song id (↪ Similar on a catalog row) has no alternatives.
   - The pinned row doesn't count toward the 10 songs per section, isn't repeated on Next pages, and stays on top when you come Back to this seed.

### 4.2 The list
Two sections, **From your catalog** and **YouTube Mix (not in catalog)**, each 10 rows (plus the 🎯 pinned row on the first page, §4.1). Each row shows:

| Element | Behaviour |
|---|---|
| **Title** (link) | Plays the song inside the app (§4.3). **[added]** A small second line under the title: film · year · singer, plus a status badge (ready / practicing / wishlist) for catalog songs. **[changed 2026-12-09]** The tap always opens the player, even for a video known not to play inside the app, so 🔄 Find other tracks is always reachable (the player shows the Open in YouTube fallback). |
| **Energy** | 1–5 shown as a small bar or chip. **[added]** Plus a tempo label (slow / medium / fast). |
| **Like** ♥ | Toggle (§4.4). |
| **Favourite / rating** | Shows the current rating, e.g. ⭐8. Tap opens a 1–10 wheel picker (§4.5). |
| **Similar** ↪ | Opens Suggest Similar with this song as the new seed (§4.7). |
| **Edit** ✎ | Opens the edit sheet (§4.6). |
| **[added] Why** ⓘ | Tap shows the ranking reasons, e.g. "mix #2 · both sources · ⭐9 · liked after Pal Pal". Optional, but helps you trust and tune the ranking. |

**[added] The 🎯 pinned row** has play (title), rating, Edit (doubles as **Add to catalog** for outside songs) and **↗ Open in YouTube**. It has no ♥ Like (a song can't be linked to itself) and no ↪ Similar (it's already the seed).

### 4.3 Player
Songs play **inside the app**. The same player is used everywhere a song appears: Suggest Similar, Event Planner playlists and suggestions, and Event Feedback.

- Tapping the title opens a **player overlay** above the list (a YouTube IFrame player), with a fullscreen option. Closing it (✕ or the Back button) stops the song and returns to the list at the same scroll position.
- **Karaoke first:** the title plays the **karaoke track** (per the decision in §4.1). **[added]** An **Original** tab plays the original song video.
- **[added] Mini player:** ▾ shrinks the player to a bar at the bottom, and the song keeps playing while you like, rate or scroll the list behind it. ⤢ opens it again; ✕ stops it.
- **[added] Open in YouTube** is always visible in the overlay. It uses Telegram's `openLink`, so Telegram opens the YouTube app or the browser; the Mini App itself never navigates away.
- **[added] Automatic fallback:** when the player reports an error (100 removed/private, 101 or 150 embedding disabled, 153 no referrer) or isn't ready within ~8 seconds, the player is replaced by "This video can't play inside the app" and a big **Open in YouTube** button. The server's oEmbed check (401/403) triggers the same fallback. Videos that fail with 100/101/150 or oEmbed are remembered on the phone for 30 days, so next time the player shows the fallback at once (rows still open the player, never YouTube directly). A timeout or a referrer problem isn't remembered, because it's about the network or page, not the video.
- **[added] Webview details:** the page sends `Referrer-Policy: strict-origin-when-cross-origin` (YouTube rejects embeds with no referrer, error 153). On error 153 the player retries once on `youtube-nocookie.com`, and keeps using that host if it works. The embed uses `playsinline=1`, `rel=0`, `modestbranding=1` and `origin=<APP_URL>`, with `allow="autoplay; encrypted-media; fullscreen; picture-in-picture"`. Playback starts only from your tap (no autoplay).
- Playback pauses when the overlay closes or Telegram goes to the background.

### 4.4 Like (your liking network)
- Tapping ♥ links the seed → the liked song in the database. Unliked songs are not linked at all, as in your spec.
- **[added] Tapping again un-likes** and removes the link. The data is stored append-only (`like` / `unlike` rows in `feedback/relations.csv`), so history isn't lost.
- **[added] The link belongs to the current seed.** On a drilled-down page (§4.7), a like links that page's seed, not the original one.
- **[change] Direction:** stored as seed → song, but used both ways when finding similar songs ("A is like B" also means "B is like A"). It stays directed for "what to sing *after*" in the event planner later.
- **[added] The existing 👍/👎 poll data** is kept as history. 👍 rows count as likes; 👎 rows are kept as a **small penalty** (decided), e.g. −1 each in `ranking.yaml`, fading over time like likes.
- **[added] Liking a YouTube Mix song** that isn't in the catalog is allowed. The link is stored against its YouTube ID and moves to the song automatically if it's added to the catalog later.

### 4.5 Rating 1–10
- Tap the rating to open a wheel picker 1–10, with **Clear**.
- Meaning (yours): **10 = favourite and most comfortable; 5 and below = needs practice.**
- **Decided: the rating drives status.** Rating 6–10 sets `status: ready`; rating 1–5 sets `status: practicing`. Unrated songs keep their current status (wishlist stays wishlist until rated). Setting status by hand in the Edit sheet is still possible, but the next rating change overrides it.
- **[added] Rating a YouTube Mix song** means adding it to the catalog first. The app asks *"Add to catalog?"*, saves the rating, and runs the normal add pipeline (tags, lyrics, karaoke link) in the background. It takes about a minute, and a badge shows "adding…" until it's done.

### 4.6 Edit sheet
- Opens as a bottom sheet over the list.
- Fields: title, film, year, singers, music director, voice type, genre / mood / theme / situation (chips limited to SCHEMA.md values), tempo class, energy, status, rating, key change, notes, **karaoke YouTube link** (paste a link, or tap **Find** to search Anil Chauhan first), and alternate links.
- **[added]** For a YouTube Mix song, the sheet title is **"Add to catalog"**: the fields come prefilled from the auto-lookup, and Save creates the catalog row.
- **[added]** When the karaoke link changes, offer **Re-analyse** (tempo/key/energy from the new track).
- Saves go through `catalog_upsert`, so validation and the change log apply. **[added]** The app shows field errors inline rather than failing silently.
- **[change] Autosave everything else.** Like and rating save on tap, with a short "Saved ✓ / Undo" toast. Only the edit sheet has an explicit Save, because typing should be confirmed.

### 4.7 Similar drill-down and navigation
- **Similar** opens a new Suggest Similar page for that song.
- **[change]** Use Telegram's **native Back button** (top-left of the Mini App header) instead of a custom link. It's the standard place, and it works with the phone's back gesture. The app keeps a stack, so Back returns to the previous seed with its results and scroll position intact.
- **[added]** A breadcrumb under the header (e.g. *Pal Pal Dil Ke Paas › Yeh Shaam Mastani*) shows where you are.

### 4.8 Next page
- **Next** shows the next 10 catalog + 10 YouTube Mix songs for the same seed. **[added] Previous** is there too.
- **[added] When a section runs out**, show "No more catalog matches" or "End of YouTube Mix". The mix is fetched 40 deep, so expect up to ~4 pages there. Catalog depth depends on how many songs fit.

### 4.9 Closing
- Telegram's native **Close** in the header always works. **[added]** A **Done** button at the bottom also closes the app (`WebApp.close()`).
- **[added]** On close, the chat gets one summary line from the bot, e.g. *"Saved 4 likes, 2 ratings, 1 song added (similar to Pal Pal Dil Ke Paas)"*, so the chat history records what happened.

## 5. Event Planner

### 5.1 Events page
- Opened from the Home screen, or when Neel says "let's plan an event" / "show my events" in chat.
- Two lists: **Upcoming** and **Past**. Each event shows name, date/time, theme, number of songs, total time, and a status badge.
- **[added] Status lifecycle:** `draft` (being built, autosaved) → `planned` (locked in with Create) → `performed` (feedback given). Drafts mean closing the app halfway never loses work.
- Actions: **+ New event**, tap an event to **open / edit**, **Feedback** (past events).

### 5.2 New event
Form fields:
- **Name** (e.g. "Diwali 2026")
- **Date and time**
- **Theme**: chips from the catalog's situation/theme values (Diwali, wedding, rain, romantic evening…), plus free text
- **Instructions**: free text, e.g. "45 minutes, mostly 70s–80s, 2 duets, start peppy, end with a singalong, nothing too high"
- **[added] Duration or number of songs** (optional, but makes the suggestions fit the time)

**[added] How instructions are understood:** the app server asks Claude (Haiku, with your Anthropic key, a fraction of a cent) to turn the instructions into filters: target duration, eras, voice types, energy arc, must-include and avoid. It shows them as editable chips ("45 min · 1970s–80s · 2 duets · peppy start · singalong end") before suggesting, so you can see what it understood and fix it.

### 5.3 Building the playlist
The screen has two parts: **Playlist** (top, starts empty) and **Suggestions** (below).

- **Suggestions:** 10 from the catalog, ranked by theme/situation match, the parsed instructions, rating, crowd score, and "not sung for this kind of event recently". **[added]** A **More** button gives the next 10.
- **YouTube ideas** (decided: optional section, collapsed by default): once the playlist has songs, a section seeded from the YouTube Mixes of the playlist songs shows up to 10 karaoke tracks *outside the catalog*, with the same row controls. Songs suggested by several playlist songs rank higher. Added songs are marked *outside catalog*.
- Each suggestion row:

| Element | Behaviour |
|---|---|
| **Title** (link) | Player overlay as in §4.3 (Original / Karaoke tabs, fallback "Open in YouTube") |
| **Rating** | Same 1–10 wheel as §4.5 (also updates status) |
| **Add** ✚ | Moves the song into the Playlist. **[added]** A new suggestion slides in to keep 10 visible. |
| **Dislike** ✕ | **[change]** On a *suggestion* it means "not for this event": the song is hidden from this event's suggestions and replaced. On a *playlist* song it removes the song from the playlist (back into suggestions). It is **not** a global dislike and doesn't touch ratings or likes. |
| **Similar** ↪ | Opens Suggest Similar seeded with this song. Back returns to the event page exactly as it was. **[added]** When opened from an event, every row in Suggest Similar gets an extra **Add to event** button, so YouTube Mix songs can go into the playlist too (marked *outside catalog*). |
| **Edit** ✎ | Same edit sheet as §4.6 |

- **Playlist** rows have the same controls plus:
  - **[added] Drag to reorder.** The order is the running order on the night.
  - **[added] Auto-order** button: arranges by the energy arc from the instructions (strong opener, hardest songs early, no two slow or two very fast in a row, singalong closer).
  - **[added] Live summary bar:** total time vs target, number of duets, and a mini energy curve.
  - **[added] Warnings:** song already in the playlist; song sung at a similar event for the same crowd recently; outside-catalog or `practicing` song (unrehearsed).
- **Create** locks in the playlist: status → `planned`, the event file is written, and the chat gets a one-line confirmation. **[added]** If the playlist contains outside-catalog songs, Create offers to add them to the catalog first (so feedback can be tracked on them later).

### 5.4 Editing an existing event
- Open an event → **Edit** returns to the screen in §5.3 with the saved playlist: add songs (Suggestions, Similar, or **[added]** a search box over the catalog), remove, reorder, and change name/date/theme/instructions.
- **[added]** Saving changes to a `planned` event keeps it `planned`; editing a `performed` event only allows feedback changes, so history stays honest.

### 5.5 Song feedback after the event
- Opened from the Events page (**Feedback** on a past event) or by "feedback of last event" in chat.
- For each song in the playlist, in running order:
  - **Comment**: free text on how it went
  - **Outcome**: Standout / Good / Weak (one tap; this is what updates `crowd_score`). Decided: outcome + comment is enough, no per-event rating.
  - **[added] Skipped** toggle for songs that didn't get sung
  - Rating wheel, in case the event changed how you feel about the song
- **[added]** Event-level fields: **Audience requests** (added to the wishlist automatically) and **Overall notes**.
- **Finish feedback**: status → `performed`, runs `event_apply` (updates `times_performed`, `crowd_score`, `last_performed`), and the chat gets a one-line summary. Feedback can be edited later, and re-running is safe.
- **[added] Learning from the running order:** consecutive songs that both came out Standout or Good are stored as "fits after" links, so future suggestions and Auto-order learn from real performances.

## 5A. Daily challenge **[added 2026-11-19]**

Every day the bot sends a short list of tracks to practise and rate, and the app has a **Challenge** tab for it.

### 5A.1 Picking the songs (`challenge_build`)
Default size: 5 from the catalog and 5 from YouTube (`catalog_count`, `youtube_count`). The same date always gives the same picks for the same data.

- **Practise from your catalog:**
  - **Pool:** unrated songs first, then songs rated 1–5. Never retired songs.
  - **Recent songs go last:** songs challenged in the last 14 days, or sung at an event in the last 30 days, are used only when nothing else is left.
  - **Variety:** eras are mixed, with at most 2 songs per singer.
  - **Order:** unrated songs by singalong, then crowd score. Rated songs by lowest rating, then the oldest `rated_on`.
  - **Short pool:** the lowest-rated ready songs (⭐6–7) fill in, marked "refresh".
- **New for you (YouTube):**
  - **Seeds:** 3 drawn at random, weighted towards ⭐10 > 9 > 8 plus like links, from songs you like (♥ / 👍 links) or rated 8–10. Seeds used in the last 7 days are skipped.
  - **Candidates:** their YouTube Mixes (24-hour cache), songs outside the catalog only.
  - **Ranking:** being in more than one seed's mix first, then mix position and like links.
  - **Dropped:** songs challenged before, 👎'd songs, jukeboxes, and songs with no karaoke track (catalog, then the Anil Chauhan index, then a "<title> karaoke" search).
  - **Reason:** each pick stores the seed that suggested it ("because you like X").
- Saved to the wiki as `challenges/<YYYY-MM-DD>.json` (git-tracked, so the nightly sync backs it up).

### 5A.2 Sending it (`challenge_send`)
- **The message:** one chat message with:
  - the header "🎤 Today's challenge (Thu 19 Nov)";
  - **Practise from your catalog** lines (title, film/singer, "unrated" or ⭐rating, karaoke link);
  - **New for you (YouTube)** lines (title, "because you like X", karaoke link);
  - "Yesterday: rated 4/10, added 1 to catalog" when there was a challenge yesterday;
  - a **🎯 Open challenge** button that opens the Challenge tab.
- **Once a day:** it's sent once a day unless forced. While paused it isn't sent, unless forced.
- **Schedule:** a launchd job (`com.bishpaul.karaoke-challenge`) runs it daily at the set time (default 09:00), with no LLM turn. If the Mac was asleep, launchd runs it on wake; the once-a-day guard prevents doubles.
- **Settings:** `paused`, `catalog_count`, `youtube_count` and `time`, in `STATE_ROOT/challenge.json`. Changing the time rewrites and reloads the launchd job.
- **Chat tools:** `challenge_send(force)`, `challenge_settings(...)`, `challenge_status()`.

### 5A.3 Challenge tab
- On Home next to search, with a badge counting unrated picks. `open_app(view="challenge")` opens it directly.
- It shows the latest challenge, with ‹ › to step through the last 7 days.
- **Sections:** two, **Practise from your catalog** and **New for you (YouTube)**. Rows are the Suggest Similar rows:
  - play (inline player, karaoke first);
  - ⭐ rating (drives status);
  - ↪ Similar (Back returns to the challenge);
  - ✎ Edit / Add to catalog;
  - ⓘ Why (the pick reason).
- **♥ Like:** only on YouTube picks, where it links the seed that suggested the song ("because you like X") to it. Catalog picks have no seed, so no ♥.
- **Progress:** "Rated 3 of 10", and a ✓ on each row rated since the challenge day. Rating a YouTube pick runs the usual "Add to catalog?" flow (adding… badge, then the rating is applied); an added pick counts as added and, once rated, as rated.
- **Done:** sends the usual one line, e.g. "Challenge: rated 4, added 1 to catalog".

## 5B. Collections **[added 2026-12-03]**

When Neel comes across a song he really likes, he saves it into a named collection ("🚗 Road trip", "🎤 Next event", "🌧️ Rainy evening", "📚 To learn") so it isn't forgotten and the collection keeps growing. Collections are open-ended: unlike events they have no date and no feedback.

### 5B.1 Data
- `collections/index.csv`: `collection_id, name, emoji, description, created_on, sort_order, archived`. `collection_id` is a permanent slug; renaming keeps it. Names are unique (ignoring case).
- `collections/items.csv`: `collection_id, song_key, position, note, added_on, added_from` (`similar`, `challenge`, `event`, `catalog`, `chat`, `pinned`). Keys are catalog song_ids. A song is at most once per collection and can be in several.
- Writes go through the shared lock and the atomic-write helper, and are logged in `log.md`. SCHEMA.md documents both files.
- **Seeded** on first run (when `index.csv` doesn't exist yet): 🎤 Next event, 🚗 Road trip, 📚 To learn.
- **Outside songs are added to the catalog automatically** (Neel's decision). Saving a YouTube song that isn't in the catalog stores it straight away as `yt:<video_id>` and starts the existing "Add to catalog" job with status `wishlist`. When the job finishes, the entry is re-keyed to the new `song_id` (same mechanism as relations). Until then its title and links are kept in `STATE_ROOT`.

### 5B.2 📁 Save, on every song row
- In every view: Suggest Similar (including the 🎯 row), Challenge, Event Planner suggestions, ideas and playlist, Event Feedback, Collections.
- It opens a bottom sheet listing the (non-archived) collections as tick boxes (ticked = the song is already in it), with **＋ New collection** (name + emoji picker) at the bottom; creating one also saves the song into it.
- Each tap saves immediately: "Saved to Road trip ✓ · Undo" (or "Removed from …· Undo").
- The row's 📁 is filled when the song is in at least one collection. Suggest Similar and Challenge rows also show a small 📁 badge with the collections' emoji.
- An outside song shows the usual "adding…" badge while its catalog job runs; the save itself happens at once.

### 5B.3 Collections tab
- On Home next to Challenge. Lists the collections: emoji, name, song count, total time (≈ when a song has no duration). Drag ≡ to reorder; **＋ New collection**; archived collections in a folded section.
- **A collection's page:**
  - the usual rows (play, ⭐, ↪ Similar with Back, ✎ Edit, 📁), no ♥ (there's no seed to link to);
  - drag ≡ to reorder (in "my order"); ✕ or swipe left to remove, with Undo (puts it back in the same place, with its note);
  - a short note per song (tap to edit);
  - sort: my order / rating / energy / recently added;
  - **▶ Play all:** the songs in order in the inline player, moving to the next when one ends. Videos that can't be embedded are skipped and marked "Skipped · ↗ open in YouTube". The mini player bar has ⏮ ⏯ ⏭ while browsing;
  - **📅 Turn into event:** a new Event Planner draft named after the collection (dated a week ahead; change it in ✎ Details) with these songs as the playlist, same order. It opens the planner on it. The collection stays as it is;
  - **📋 Copy as text / ↗ Share:** a numbered list with karaoke links (and notes), copied, or sent through Telegram's share picker;
  - **✎ Edit** (rename, change emoji), **🗄 Archive / Unarchive**, **🗑 Delete** (with confirmation; deletes only the list, never the songs).
- Done's one-line summary counts "N songs saved to collections".

### 5B.4 Chat tools
- `collection_list()`, `collection_show(name)` (songs plus a ready-to-send numbered list), `collection_add(name, song)`, `collection_remove(name, song)` (song = fuzzy title, song_id or YouTube link; outside links follow the auto-add rule), `collection_create(name, emoji="")`, `collection_rename(old, new, emoji="")`.
- Collection names are fuzzy ("roadtrip", "road trip", "🚗" → 🚗 Road trip). If unsure, the tool returns the candidates instead of guessing (same for song titles several catalog songs share).
- `open_app(view="collection", seed=<id or name>)` opens a collection; `view="collections"` the tab.

### 5B.5 Small extras
- Ranking: `in_collection: 1` in `ranking.yaml` (saving a song is a positive signal), in Suggest Similar / suggest and Event Planner suggestions. 0 turns it off.
- `catalog_stats` includes collection counts.

## 5C. Alternate tracks and versions **[added 2026-12-08]**

Two problems from real use: the karaoke track picked automatically is often poor (bad audio, wrong key, no lyrics on screen, cut short), and many songs have an Unplugged, Remix, Reprise, Lo-fi or female/male version that is a different song to sing.

### 5C.1 🔄 Find other tracks (in the player)
- At the bottom of the player overlay, next to ↗ Open in YouTube; for catalog songs, outside songs and the 🎯 row.
- Search (`tracks.alternates`, also the chat tool `karaoke_alternates(song, version=None, limit=12)`): the Anil Chauhan index plus `"<title> karaoke"`, `"<title> <film> karaoke"` and, when a version is wanted, `"<title> <version> karaoke"`, merged by video id. Same yt-dlp flat search as `karaoke_find`; nothing is downloaded.
- Each result: video id, title, channel, duration, views, upload year, embeddable (from the shared oEmbed cache when known), detected version, hints (`with lyrics` / `scrolling lyrics`, `HD`, `female/male version`), ✓ known channel (Anil Chauhan and every channel a saved track came from), ▶ current / backup.
- Ranked: known channels, then the wanted version, then duration close to the song's (20-second steps), then views. Dropped: other songs, jukeboxes and medleys, anything over 15 min, shorts, and videos rejected for this song. The current track is always in the list.
- The raw search is cached per song for 24 h (`STATE_ROOT/cache/alternates`); filtering and ranking run on every read, so a 👎 or a new main track shows at once. **Refresh** searches again.
- The sheet under the player: filter chips **All · Same version · Unplugged · Remix · Other**, **⏮ Prev / ⏭ Next** with "3 of 12", the list. Tapping a result plays it in the same player (normal fallback rules: not embeddable → ↗ Open in YouTube).
- Per result:
  - **✅ Use this track**: it becomes `karaoke_url`; the old main moves to the front of `karaoke_alt_urls` (max 3); `karaoke_channel` and `duration_sec` update; `karaoke_locked=true`; a background job re-measures bpm/key/energy/duration (the row shows "re-analysing…"). With `my_key_change` set, it is kept and a "check key" row goes to review.csv. Toast: "Saved as main track for … ✓ · Undo"; Undo restores the previous links and measured numbers (a re-analysis that finishes after an Undo is discarded).
  - **➕ Save as backup**: newest first in `karaoke_alt_urls`, main unchanged.
  - **👎 Bad track**: hidden from this song's searches for good (`catalog/rejected.csv`), with Undo.
  - For an outside song, ✅ Use this track saves the track for its "Add to catalog" job, starting the job (status wishlist) when none is running; a job already running switches to it when it finishes.
- **Paste a link** row at the bottom: a YouTube link found elsewhere becomes a result with the same three actions (replaces pasting it into Edit).
- A track typed into ✎ Edit counts as hand-picked too (`karaoke_locked`).
- **Backups** in the player header when `karaoke_alt_urls` isn't empty: **Karaoke · Backup 1 · Backup 2 · Original**. **[changed 2026-12-09]** Tabs are named for what the track is (below).

### 5C.1b Lower key tracks and named tabs **[added 2026-12-09]**
- A **Lower key** filter chip (All · Same version · Unplugged · Remix · **Lower key** · Other). Unplugged, Remix and Lower key each run their own extra search when tapped (`"<title> unplugged karaoke"`, `"<title> karaoke lower key"` + `"<title> karaoke low scale"`), merged into the list; the chip shows matches at once and "searching…" until it's done.
- `versions.detect_pitch(title)` reads transposed tracks from titles: "Lower Key", "Low Scale", "Scale Lowered/Down", "-2", "(-3) scale", "key −1", "lower key 2", "2 semitones lower" (and the higher-key forms). Each result carries `pitch`, `pitch_steps` and a `label` ("Lower key −2").
- Decision (Neel): **a lower-key track is the same song**, not a version: **➕ Save as Lower key −2** saves it as a named backup of the song (same lyrics, rating, history). ✅ Use this track works as before.
- **Named tracks:** new column `karaoke_alt_labels` (`<video id>:<label>;…`) names the main and backup tracks: lower/higher key, or the version the video's title names ("Unplugged" saved as a backup before versions existed). Set from the video title when saved (`karaoke_set_track(label=…)` overrides); labels of links no longer on the row are dropped.
- **Player tabs:** **Karaoke · Lower key −2 · Backup 1 · Remix · Unplugged · Original**. Unnamed backups stay "Backup N"; a named main track shows "Karaoke · Lower key −2"; two tracks with one name become "Unplugged", "Unplugged 2".
- **Versions as tabs (Neel's decision):** the song's version rows that have a karaoke track get a tab too (from the base song, "Remix"; from a version, "Original karaoke"), playing that row's track. They stay separate songs for ratings, suggestions and events. A video that is both a backup and a version's track shows once, as the version tab. Saving a new version adds its tab at once.
- `migrate.py` adds the column; `migrate.py --labels [--apply]` names tracks saved earlier from their YouTube titles (index, else oEmbed). Live dry run: 873 links looked up, 142 songs named (Unplugged 93, Male Version 26, Lower key 27, Remix 7, Higher key 1).
- **Locked tracks are sticky:** `catalog_upsert` keeps a locked `karaoke_url` unless the call passes `karaoke_locked` too; `karaoke_find` lists locked rows of that title (`locked`); `check_links` still reports a locked track that died (`locked: true`).

### 5C.2 Versions are their own rows
- Decision: a version is its own catalog row linked to the original (`version`, `version_of`), not a tab of the original's player: it has its own track, tempo, key, energy, rating, status and history. Its player has the usual Karaoke / Original pair (the Original tab searches for the unplugged/remix video itself).
- `version`: `original` (empty), `unplugged`, `remix`, `reprise`, `lofi`, `female`, `male`, `sad`, `live`, `mashup`, `cover`. `title` is stored without the suffix; every display adds it ("Pal Pal Dil Ke Paas (Unplugged)"): app rows, chat replies, event files, Copy as text.
- id: base id + version (`pal-pal-dil-ke-paas-1973-unplugged`). Rows from before versions keep their ids (`…-unplugged-1973`); `catalog_get` finds them by the new-style id too.
- Lyrics: a version without its own file uses the base song's.
- `versions.detect_version(title)` (keyword rules, case-insensitive; karaoke/lyrics/HD noise ignored; words of the song's own title ignored, so "DJ Waley Babu" isn't a remix).
- Created from: **➕ Save as Unplugged version** in Find other tracks (when a result's version differs from the song's): copies film, year, singers, music director, lyricist, language, voice type and tags from the base, status wishlist, then the analyse job; again for the same version updates that row. Adding by name ("add Pal Pal Dil Ke Paas unplugged") or by a link whose title names a version creates the linked version row instead of a duplicate.
- Rows: a version chip (`Unplugged`); on the base song "+1 version", tap to list and play them.
- Suggestions (`suggest`, Similar, Challenge): never two versions of a song in one list; the best-ranked one is shown with "also: Unplugged". A version with no ♥/👍/👎 relations of its own borrows its base song's at half weight.
- Tonight's list (`suggest(exclude=…)`): singing any version excludes them all. Events and collections treat versions as separate songs.
- `open_app(view="tracks", seed=<song>)` opens the player with Find other tracks open ("<song> unplugged" opens the search for that version).
- Migration: `migrate.py` adds the columns; `migrate.py --versions [--apply]` moves "(Unplugged)"-style title suffixes of older rows into `version`/`version_of` (medleys and mashups untouched; ids unchanged).

## 6. Data

| Data | Where | Change |
|---|---|---|
| Songs, ratings, status, edits | `catalog/songs.csv` | uses `my_rating` / `rated_on` (already added) |
| Likes | `feedback/relations.csv` | new verdicts `like` / `unlike`; keys = song_id or `yt:<video_id>` |
| Ranking weights | `ranking.yaml` | add a like-link weight; review the 👎 weight (§9 Q4) |
| Mix cache, page stacks, start codes | `STATE_ROOT` (outside the repo) | new |
| Events | `events/*.md` | same format, plus front-matter fields `time`, `theme`, `instructions`, `parsed_filters`, `status` (draft/planned/performed), and per-song `comment`, `skipped` |
| Event drafts | `events/*.md` with `status: draft` | autosaved while building |
| Collections | `collections/index.csv`, `collections/items.csv` | new (§5B) |

Everything in the repo keeps being backed up by the nightly sync.

## 7. Non-functional

- **Hosting:** an app server (Python/FastAPI) on the Mac, a launchd service, and Tailscale Funnel for the HTTPS address ($0).
- **Login:** every request carries Telegram's signed session data. The server verifies the signature with the bot token and accepts only Neel's Telegram user id. Opening the URL in a normal browser is refused.
- **Safety:** the server can only do app actions (read the catalog, suggest, like, rate, edit via `catalog_upsert`, add songs). No shell, no file browsing. A file lock stops the agent and the app writing songs.csv at the same time.
- **Look:** uses Telegram's light/dark theme colours. Big tap targets, since it'll be used at events.
- **Availability:** the Mac must be awake. If the server is down, the chat still works.

## 8. Out of scope for v1

Lyrics view, shayari, the Live view on the night, tonight mode, and the song-graph visualisation.

## 9. Decisions (2026-11-06)

1. Event Feedback is part of the v1 Event Planner.
2. Rating drives status: 6–10 = ready, 1–5 = practicing.
3. Suggest Similar seeds the YouTube Mix with the **original** song, but shows **karaoke tracks**: from the catalog if present, otherwise found via "<title> karaoke" (Anil Chauhan first).
4. Old 👎 poll data is kept as a small penalty.
5. The chat polls are **removed** once the app works (SOUL.md and karaoke-tools are updated in the same phase).
6. Event suggestions: 10 from the catalog, plus an optional **YouTube ideas** section.
7. Event feedback: Standout / Good / Weak plus a comment per song.

No open questions left. Next step: build prompts by phase.
