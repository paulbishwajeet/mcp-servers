"""Song versions (Unplugged, Remix, Reprise, Lo-fi, female/male...).

A version is its own catalog row (SCHEMA.md "Versions"): `version` says which,
`version_of` points at the base song's song_id, and `title` is stored without
a suffix. This module holds the shared rules: detecting a version in a YouTube
title or in Neel's words, the display title "Pal Pal Dil Ke Paas (Unplugged)",
and grouping rows into families (a base song and its versions).
"""

import re
import unicodedata

import vocab

ORIGINAL = "original"

LABELS = {"original": "Original", "unplugged": "Unplugged", "remix": "Remix", "reprise": "Reprise",
          "lofi": "Lo-fi", "female": "Female Version", "male": "Male Version",
          "sad": "Sad Version", "live": "Live", "mashup": "Mashup", "cover": "Cover"}

# Keyword rules, first match wins (a "Remix Mashup" is a mashup, an "Unplugged
# Cover" is unplugged). Every pattern runs on the NFKC-lowercased title.
_RULES = [
    ("mashup", r"\bmash[\s-]?up\b"),
    ("lofi", r"\blo[\s-]?fi\b|\bslowed\b|\breverb(?:ed)?\b"),
    ("reprise", r"\breprised?\b"),
    ("unplugged", r"\bunplugged\b|\bacoustic\b"),
    ("remix", r"\bre-?mix(?:ed)?\b|\bdj\b"),
    # "Female Karaoke Version", "Karaoke for Female", "Female Key"; not "with
    # female vocals" (a duet track with the female part sung: the original).
    ("female", r"\bfemale\b(?:\s+(?:karaoke|cover|unplugged|key|scale|voice))*\s+version\b"
               r"|[(\[]\s*female\s*[)\]]|\bfor\s+female(?:s|\s+singers?)?\b|\bfemale\s+(?:key|scale)\b"
               r"|\bfemale\s+karaoke\b"),
    ("male", r"(?<!fe)\bmale\b(?:\s+(?:karaoke|cover|unplugged|key|scale|voice))*\s+version\b"
             r"|[(\[]\s*male\s*[)\]]|\bfor\s+male(?:s|\s+singers?)?\b|(?<!fe)\bmale\s+(?:key|scale)\b"
             r"|(?<!fe)\bmale\s+karaoke\b"),
    ("sad", r"\bsad\s+version\b|[(\[]\s*sad\s*[)\]]"),
    ("live", r"[(\[]\s*live\s*[)\]]|\blive\s+(?:at|in|from|on|performance|concert|version|show|"
             r"session)\b|\bconcert\b|\|\s*live\b|-\s*live\s*$"),
    ("cover", r"\bcover(?:ed)?\b"),
]
_COMPILED = [(v, re.compile(p)) for v, p in _RULES]


def _low(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def detect_version(title: str, base_title: str = "") -> str:
    """The version a YouTube title (or Neel's words) names, or "original".
    Words that are part of the base song's own title don't count ("DJ Waley
    Babu" isn't a remix of itself). Karaoke noise ("with lyrics", "HD") is
    never a version."""
    t, base = _low(title), _low(base_title)
    for version, rx in _COMPILED:
        hits = [m.group(0) for m in rx.finditer(t)]
        if any(not (base and re.search(r"\b" + re.escape(h.strip(" ()[]|-")) + r"\b", base))
               for h in hits):
            return version
    return ORIGINAL


def norm(version: str | None) -> str:
    v = (version or "").strip().lower()
    return v if v in vocab.VERSION else ORIGINAL


def label(version: str | None) -> str:
    return LABELS.get(norm(version), "")


def display_title(row: dict) -> str:
    """"Pal Pal Dil Ke Paas (Unplugged)": the title plus the version suffix."""
    title = (row.get("title") or "").strip()
    v = norm(row.get("version"))
    return title if v == ORIGINAL or not title else f"{title} ({LABELS[v]})"


# A title that already ends in a version: "Tum Se Hi (Unplugged)", "Kaise Hua
# unplugged", "Zaalima Remix", "Tu Jaane Na - Female Version".
_SUFFIX_WORDS = {
    "unplugged": r"unplugged|acoustic(?:\s+version)?", "remix": r"re-?mix(?:ed)?|dj\s+mix",
    "reprise": r"reprised?(?:\s+version)?", "lofi": r"lo[\s-]?fi(?:\s+version)?|slowed(?:\s*(?:\+|and|&)\s*reverb)?",
    "female": r"female(?:\s+version)?", "male": r"male(?:\s+version)?", "sad": r"sad(?:\s+version)?",
    "live": r"live", "mashup": r"mash[\s-]?up", "cover": r"cover(?:\s+version)?",
}
_BARE_OK = {"unplugged", "remix", "reprise", "lofi"}  # may end a title without brackets


def split_suffix(title: str) -> tuple[str, str]:
    """("Tum Se Hi", "unplugged") from "Tum Se Hi (Unplugged)". A bare trailing
    word counts only for unplugged/remix/reprise/lo-fi ("Kaise Hua unplugged");
    female/male/sad/live/cover/mashup need brackets or the word "version".
    Medleys are never split. ("<title>", "original") when there is no suffix."""
    t = (title or "").strip()
    if not t or re.search(r"\bmedley\b|\bmash[\s-]?up\b|\s/\s|\s-\s.*\s-\s", t, re.I):
        return t, ORIGINAL
    for version, words in _SUFFIX_WORDS.items():
        m = re.search(rf"\s*[(\[]\s*(?:{words})(?:\s+version)?\s*[)\]]\s*$", t, re.I)
        if not m and version in _BARE_OK:
            m = re.search(rf"\s*(?:[-–|:]\s*)?\b(?:{words})\s*$", t, re.I)
        if not m and version in ("female", "male", "sad"):
            m = re.search(rf"\s*(?:[-–|:]\s*)?(?<![\w-]){version}\s+version\s*$", t, re.I)
        if m and t[:m.start()].strip(" -–|:"):
            return t[:m.start()].strip(" -–|:"), version
    return t, ORIGINAL


def strip_version_words(text: str) -> str:
    """Neel's words minus the version: "pal pal dil ke paas unplugged" ->
    "pal pal dil ke paas" (lowercased; for matching, not for display)."""
    t = _low(text)
    for _, rx in _COMPILED:
        t = rx.sub(" ", t)
    t = re.sub(r"\bversion\b|[()\[\]|]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -–:")


def version_id(base_id: str, version: str) -> str:
    return f"{base_id}-{norm(version)}"


# --- families -----------------------------------------------------------------------------

def family_key(row: dict) -> str:
    """The base song's id for a version row, else the row's own id."""
    return (row.get("version_of") or "").strip() or row.get("song_id", "")


def families(rows: list[dict]) -> dict[str, list[dict]]:
    """family key -> rows (base first, then versions by id)."""
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(family_key(r), []).append(r)
    for k, members in out.items():
        members.sort(key=lambda r: (norm(r.get("version")) != ORIGINAL, r["song_id"]))
    return out


def find_version(rows: list[dict], base_id: str, version: str) -> dict | None:
    v = norm(version)
    return next((r for r in rows if r.get("version_of") == base_id and norm(r.get("version")) == v), None)


def resolve_alias(rows: list[dict], ref: str) -> dict | None:
    """"pal-pal-dil-ke-paas-1973-unplugged" -> the unplugged row of
    pal-pal-dil-ke-paas-1973, whatever its id is (older rows were
    "pal-pal-dil-ke-paas-unplugged-1973")."""
    ref = (ref or "").strip().lower()
    for v in vocab.VERSION:
        if v != ORIGINAL and ref.endswith("-" + v):
            hit = find_version(rows, ref[: -len(v) - 1], v)
            if hit:
                return hit
    return None


def family_out(row: dict, by_family: dict[str, list[dict]]) -> dict:
    """Version fields for a song row in the app and chat: its version label,
    and the other rows of its family (each {song_id, title, version, label,
    status, karaoke_url})."""
    members = by_family.get(family_key(row), [])
    return {"version": norm(row.get("version")), "version_label": "" if norm(row.get("version")) == ORIGINAL
            else label(row.get("version")),
            "family": [{"song_id": m["song_id"], "title": display_title(m), "version": norm(m.get("version")),
                        "label": label(m.get("version")), "status": m.get("status", ""),
                        "karaoke_url": m.get("karaoke_url", "")}
                       for m in members if m["song_id"] != row["song_id"]]}
