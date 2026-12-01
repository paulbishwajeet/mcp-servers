#!/usr/bin/env python3
"""whisper-transcribe MCP server.

On-device speech-to-text with faster-whisper (CPU, int8). Audio never leaves
the machine; only the resulting text is returned to the agent.

Tools:
  transcribe_audio(file_path, language="")  -> transcript + quality signals

Env vars:
  MEDIA_ROOT        only files under this folder may be transcribed
                    (default ~/.hermes/profiles/curator/media-tmp)
  WHISPER_MODEL     tiny | base | small | medium (default small)
  WHISPER_THREADS   CPU threads (default 8)
  WHISPER_MODEL_DIR optional cache folder for downloaded models

Runs as a stdio MCP server: `python server.py`. stdout is the MCP protocol
channel, so every log line in this file goes to stderr.
"""

import contextlib
import os
import re
import sys
import threading
import time
from pathlib import Path

from faster_whisper import WhisperModel

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

MEDIA_ROOT = Path(
    os.environ.get("MEDIA_ROOT", "~/.hermes/profiles/curator/media-tmp")
).expanduser().resolve()
MODEL_SIZE = os.environ.get("WHISPER_MODEL", "small")
THREADS = int(os.environ.get("WHISPER_THREADS", "8"))
MODEL_DIR = os.environ.get("WHISPER_MODEL_DIR") or None
if MODEL_DIR:
    MODEL_DIR = str(Path(MODEL_DIR).expanduser())

# Whisper's classic hallucinations on music/silence.
HALLUCINATIONS = re.compile(
    r"^(thank you( so much)?( for watching)?|thanks for watching|please subscribe|"
    r"subscribe|you|bye|\[music\]|\(music\)|♪+|music)[\s.!?,…♪]*$",
    re.IGNORECASE,
)

# Every result has these keys, success or not, so the agent always sees the same shape.
EMPTY_RESULT = {
    "success": False,
    "text": "",
    "language": "",
    "language_probability": 0.0,
    "duration_sec": 0.0,
    "speech_sec": 0.0,
    "word_count": 0,
    "words_per_min": 0.0,
    "avg_no_speech_prob": 0.0,
    "unique_line_ratio": 0.0,
    "has_meaningful_speech": False,
    "quality_notes": "",
    "elapsed_sec": 0.0,
    "error": "",
}

_model = None
# One transcription at a time: they'd only fight over the same CPU cores, and
# this also stops two concurrent first calls from loading the model twice.
_lock = threading.Lock()


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _get_model() -> WhisperModel:
    global _model
    if _model is None:
        log(f"[whisper] loading model '{MODEL_SIZE}' ({THREADS} threads)...")
        started = time.time()
        _model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8",
                              cpu_threads=THREADS, download_root=MODEL_DIR)
        log(f"[whisper] model loaded in {time.time() - started:.1f}s")
    return _model


def _line_key(line: str) -> str:
    """Compare lines ignoring case and punctuation, so 'Baby, baby!' == 'baby baby'."""
    return " ".join(re.sub(r"[^\w\s]", " ", line.lower()).split())


def _quality(segments, speech_sec: float, text: str) -> dict:
    words = text.split()
    word_count = len(words)
    lines = [s.text.strip() for s in segments if s.text.strip()]
    real_lines = [l for l in lines if not HALLUCINATIONS.match(l)]
    unique_ratio = (len({_line_key(l) for l in real_lines}) / len(real_lines)) if real_lines else 0.0
    avg_no_speech = (sum(s.no_speech_prob for s in segments) / len(segments)) if segments else 1.0
    wpm = (word_count / speech_sec * 60) if speech_sec > 0 else 0.0

    reasons = []
    if word_count < 15:
        reasons.append("fewer than 15 words")
    if speech_sec < 5:
        reasons.append("less than 5s of speech")
    if avg_no_speech > 0.6:
        reasons.append("mostly non-speech audio")
    if real_lines and unique_ratio < 0.5:
        reasons.append("highly repetitive (likely song lyrics or a loop)")
    if lines and not real_lines:
        reasons.append("only filler/hallucination phrases")

    return {
        "word_count": word_count,
        "words_per_min": round(wpm, 1),
        "avg_no_speech_prob": round(avg_no_speech, 3),
        "unique_line_ratio": round(unique_ratio, 2),
        "has_meaningful_speech": not reasons,
        "quality_notes": "; ".join(reasons) or "ok",
    }


def run_transcribe(file_path: str, language: str = "") -> dict:
    """Core implementation of transcribe_audio, kept separate from the MCP wrapper."""

    def fail(message: str) -> dict:
        return EMPTY_RESULT | {"success": False, "error": message[:500]}

    try:
        path = Path(file_path).expanduser().resolve()
    except (OSError, TypeError, ValueError, RuntimeError):
        return fail("Invalid file_path.")
    # resolve() follows symlinks, so a link inside MEDIA_ROOT pointing elsewhere is rejected.
    if MEDIA_ROOT not in path.parents:
        return fail(f"file_path must be inside {MEDIA_ROOT}.")
    if not path.is_file():
        return fail("File not found.")

    started = time.time()
    try:
        with _lock, contextlib.redirect_stdout(sys.stderr):
            segments_iter, info = _get_model().transcribe(
                str(path),
                language=(language or "").strip().lower() or None,
                beam_size=5,
                vad_filter=True,  # skip silence/music-only stretches
                condition_on_previous_text=False,  # fewer runaway repetition loops
            )
            segments = list(segments_iter)  # the actual decoding happens here
    except Exception as e:  # must never raise through MCP
        log(f"[whisper] transcription failed for {path.name}: {e!r}")
        return fail(f"Transcription failed: {e}")

    text = " ".join(s.text.strip() for s in segments).strip()
    speech_sec = sum(max(0.0, s.end - s.start) for s in segments)
    result = EMPTY_RESULT | {
        "success": True,
        "text": text,
        "language": info.language,
        "language_probability": round(info.language_probability, 3),
        "duration_sec": round(info.duration, 1),
        "speech_sec": round(speech_sec, 1),
        **_quality(segments, speech_sec, text),
        "elapsed_sec": round(time.time() - started, 1),
        "error": "",
    }
    # Stats only, never the transcript itself.
    log(f"[whisper] {path.name}: {result['duration_sec']}s audio, {result['word_count']} words, "
        f"meaningful={result['has_meaningful_speech']}, {result['elapsed_sec']}s")
    return result


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp = Server("whisper-transcribe")


@mcp.tool()
def transcribe_audio(file_path: str, language: str = "") -> dict:
    """Transcribe an audio/video file on-device with Whisper.

    file_path must be inside MEDIA_ROOT (use the audio_path returned by
    download_video). language is an optional ISO code like "en" or "hi";
    leave empty to auto-detect.

    Returns {success, text, language, language_probability, duration_sec,
    speech_sec, word_count, words_per_min, avg_no_speech_prob,
    unique_line_ratio, has_meaningful_speech, quality_notes, elapsed_sec,
    error}. When has_meaningful_speech is false, rely on the caption and
    title instead of the transcript.
    """
    return run_transcribe(file_path, language)


if __name__ == "__main__":
    mcp.run()
