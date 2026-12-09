"""Allowed values and column definitions, mirrored from the wiki's SCHEMA.md.

SCHEMA.md is the authority. If it changes, update this file to match;
tests/test_vocab.py parses SCHEMA.md's tables and fails when the two drift.
"""

SONG_COLUMNS = [
    "song_id", "title", "version", "version_of", "film", "year", "singers", "music_director", "lyricist",
    "language", "voice_type", "era", "bpm", "tempo_class", "musical_key", "energy",
    "duration_sec", "genre", "mood", "emotion", "theme", "situation", "singalong",
    "karaoke_url", "karaoke_alt_urls", "karaoke_alt_labels", "karaoke_channel", "karaoke_locked", "lyrics_file",
    "lyrics_source", "lyrics_url", "added_from", "added_on", "status",
    "my_key_change", "notes", "times_performed", "crowd_score", "my_rating", "rated_on",
    "last_performed", "confidence", "needs_review",
]
# Older songs.csv headers (catalog.migrate_songs_csv upgrades them):
# V3 = before karaoke_alt_labels; V2 = before version, version_of and karaoke_locked too;
# V1 = before my_rating/rated_on too.
SONG_COLUMNS_V3 = [c for c in SONG_COLUMNS if c != "karaoke_alt_labels"]
SONG_COLUMNS_V2 = [c for c in SONG_COLUMNS_V3 if c not in ("version", "version_of", "karaoke_locked")]
SONG_COLUMNS_V1 = [c for c in SONG_COLUMNS_V2 if c not in ("my_rating", "rated_on")]

# catalog/rejected.csv: karaoke tracks Neel marked 👎 for a song, hidden from
# alternate-track searches for that song.
REJECTED_COLUMNS = ["song_id", "video_id", "reason", "rejected_on"]
MAX_ALT_URLS = 3

REVIEW_COLUMNS = ["logged_at", "song_id", "source_ref", "problem", "details", "resolved"]

RELATION_COLUMNS = ["logged_at", "reference_key", "reference_title", "song_key", "song_title",
                    "verdict", "request_type", "request_text"]
VERDICT = ["up", "down", "like", "unlike"]
REQUEST_TYPE = ["like", "after", "next", "plan"]

INDEX_COLUMNS = ["video_id", "title", "url", "duration_sec", "indexed_on"]

# collections/index.csv and collections/items.csv
COLLECTION_COLUMNS = ["collection_id", "name", "emoji", "description", "created_on", "sort_order",
                      "archived"]
COLLECTION_ITEM_COLUMNS = ["collection_id", "song_key", "position", "note", "added_on", "added_from"]
COLLECTION_ADDED_FROM = ["similar", "challenge", "event", "catalog", "chat", "pinned"]
COLLECTION_NUMERIC = {"sort_order", "position"}

# --- single-value enums -------------------------------------------------------

LANGUAGE = ["hindi", "urdu", "punjabi", "bengali", "english", "mixed"]
VOICE_TYPE = ["solo-male", "solo-female", "duet-mf", "duet-mm", "duet-ff", "group"]
ERA = ["pre-1960", "1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s"]
TEMPO_CLASS = ["slow", "medium", "fast"]
LYRICS_SOURCE = ["genius", "smule", "ultimate-guitar", "musixmatch", "geetmanjusha",
                 "hindigeetmala", "lyricsindia", "other-web", "neel", "transliterated"]
ADDED_FROM = ["local-mp3", "youtube-link", "song-name"]
STATUS = ["ready", "practicing", "wishlist", "retired"]
CONFIDENCE = ["high", "medium", "low"]
# A version is its own row, linked to the base song by version_of.
VERSION = ["original", "unplugged", "remix", "reprise", "lofi", "female", "male", "sad", "live",
           "mashup", "cover"]

# --- multi-value enums ----------------------------------------------------------

GENRE = [
    "romantic-ballad", "sad", "peppy", "dance-party", "disco", "qawwali", "sufi", "ghazal",
    "classical-based", "folk", "bhangra-punjabi", "bhajan-devotional", "patriotic",
    "cabaret", "item", "rock", "lullaby", "comedy",
]
MOOD = [
    "romantic", "happy", "playful", "sad", "longing", "nostalgic", "energetic", "calm",
    "devotional", "philosophical", "celebratory", "inspirational",
]
THEME = [
    "love", "separation", "friendship", "rain-monsoon", "nature", "travel-journey",
    "night-moon", "youth-college", "family-mother", "wedding", "festival", "patriotism",
    "life-philosophy", "dance", "beauty-praise", "farewell",
]
SITUATION = [
    "wedding", "sangeet", "anniversary", "birthday", "farewell", "reunion", "holi",
    "diwali", "navratri", "independence-day", "valentines", "new-year", "house-party",
    "opener", "closer", "late-evening", "rainy-day", "road-trip", "antakshari",
]
# SCHEMA.md: emotion is "free text but short"; these are its examples, not a
# closed list. Values are checked for shape (short slug), not membership.
EMOTION_SUGGESTED = [
    "first-love", "heartbreak", "separation", "yearning", "friendship-bond", "teasing",
    "gratitude", "hope", "pride", "loneliness", "devotion", "joy-of-life",
]

# --- review.csv ---------------------------------------------------------------------

REVIEW_PROBLEM = [
    "unsure-match", "no-lyrics", "lyrics-mismatch", "no-karaoke-link", "dead-link",
    "analysis-failed", "metadata-conflict",
]

# --- events -------------------------------------------------------------------------

OUTCOME_SCORES = {"standout": 3, "good": 2, "weak": 1}

# --- column typing ------------------------------------------------------------------

ENUM_FIELDS = {
    "language": LANGUAGE,
    "voice_type": VOICE_TYPE,
    "era": ERA,
    "tempo_class": TEMPO_CLASS,
    "lyrics_source": LYRICS_SOURCE,
    "added_from": ADDED_FROM,
    "status": STATUS,
    "confidence": CONFIDENCE,
    "version": VERSION,
}
MULTI_ENUM_FIELDS = {"genre": GENRE, "mood": MOOD, "theme": THEME, "situation": SITUATION}
MULTI_FREE_FIELDS = ["singers", "music_director", "lyricist", "emotion", "karaoke_alt_urls"]

# Every column whose SCHEMA.md row lists backticked allowed values, with the
# values SCHEMA.md lists. Used by the drift test.
SCHEMA_VALUE_LISTS = ENUM_FIELDS | MULTI_ENUM_FIELDS | {"emotion": EMOTION_SUGGESTED}

INT_FIELDS = {  # column -> (min, max); None = unbounded
    "year": (1900, 2100),
    "energy": (1, 5),
    "duration_sec": (0, None),
    "singalong": (1, 5),
    "my_key_change": (-12, 12),
    "times_performed": (0, None),
    "my_rating": (1, 10),
}
NUMBER_FIELDS = {"bpm": (20.0, 320.0), "crowd_score": (1.0, 3.0)}
DATE_FIELDS = ["added_on", "last_performed", "rated_on"]
BOOL_FIELDS = ["needs_review", "karaoke_locked"]
URL_FIELDS = ["karaoke_url", "lyrics_url"]
# Written unquoted in the CSV; every other field is double-quoted.
NUMERIC_COLUMNS = set(INT_FIELDS) | set(NUMBER_FIELDS)

# Values SCHEMA.md forbids for "unknown" (empty means unknown).
UNKNOWN_PLACEHOLDERS = {"n/a", "na", "none", "?", "null", "unknown", "-"}


def era_for_year(year: int) -> str:
    if year < 1960:
        return "pre-1960"
    return f"{year // 10 * 10}s"
