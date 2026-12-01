"""
Tests for whisper-transcribe (server.py).

Run with: venv/bin/python -m pytest (from inside whisper-transcribe/).

Everything except the `real_model` tests runs offline and without the model:
path restriction, the quality heuristic (on fake segments), and an MCP
protocol test that only lists tools. The `real_model` tests auto-skip unless
the WHISPER_MODEL model is already cached (run warmup.py first) and macOS
`say` + ffmpeg are available.
"""

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402


@pytest.fixture(autouse=True)
def media_root(tmp_path, monkeypatch):
    root = (tmp_path / "media-tmp").resolve()
    root.mkdir()
    monkeypatch.setattr(server, "MEDIA_ROOT", root)
    return root


@pytest.fixture
def no_model(monkeypatch):
    """Fail loudly if a path-check test gets as far as loading the model."""
    def boom():
        raise AssertionError("model load attempted")
    monkeypatch.setattr(server, "_get_model", boom)


# --- path restriction -------------------------------------------------------

def test_etc_passwd_rejected(no_model):
    result = server.run_transcribe("/etc/passwd")
    assert result["success"] is False
    assert "must be inside" in result["error"]


def test_dotdot_escape_rejected(media_root, no_model):
    (media_root / "job").mkdir()
    outside = media_root.parent / "secret.wav"
    outside.write_bytes(b"x")
    result = server.run_transcribe(str(media_root / "job" / ".." / ".." / "secret.wav"))
    assert result["success"] is False
    assert "must be inside" in result["error"]


def test_media_root_itself_rejected(media_root, no_model):
    assert server.run_transcribe(str(media_root))["success"] is False


def test_symlink_out_of_media_root_rejected(media_root, no_model):
    (media_root / "link.wav").symlink_to("/etc/passwd")
    result = server.run_transcribe(str(media_root / "link.wav"))
    assert result["success"] is False
    assert "must be inside" in result["error"]


def test_missing_file_reported(media_root, no_model):
    result = server.run_transcribe(str(media_root / "job" / "audio.wav"))
    assert result["success"] is False
    assert result["error"] == "File not found."


def test_failure_result_has_full_shape(no_model):
    result = server.run_transcribe("/etc/passwd")
    assert set(result) == set(server.EMPTY_RESULT)


# --- quality heuristic ------------------------------------------------------

def seg(text, start, end, no_speech_prob=0.05):
    return SimpleNamespace(text=text, start=start, end=end, no_speech_prob=no_speech_prob)


def quality(segments):
    text = " ".join(s.text.strip() for s in segments)
    speech = sum(s.end - s.start for s in segments)
    return server._quality(segments, speech, text)


def test_normal_speech_is_meaningful():
    q = quality([
        seg(" Today I want to show you three easy ways to keep basil fresh for weeks.", 0, 4.5),
        seg(" First, trim the stems and put them in a glass of water like flowers.", 4.5, 9),
        seg(" Second, never put it in the fridge, because the cold turns the leaves black.", 9, 14),
    ])
    assert q["has_meaningful_speech"] is True
    assert q["quality_notes"] == "ok"
    assert q["word_count"] >= 15
    assert q["unique_line_ratio"] == 1.0


def test_thank_you_for_watching_is_not_meaningful():
    q = quality([seg(" Thank you for watching!", 0, 2.0, no_speech_prob=0.9)])
    assert q["has_meaningful_speech"] is False
    notes = q["quality_notes"]
    assert "fewer than 15 words" in notes
    assert "less than 5s of speech" in notes
    assert "mostly non-speech audio" in notes
    assert "only filler/hallucination phrases" in notes


def test_repeated_lyrics_are_not_meaningful():
    line = " I just wanna dance with you all night long under the summer stars"
    q = quality([seg(line, i * 4, i * 4 + 4) for i in range(6)])
    assert q["word_count"] >= 15 and q["avg_no_speech_prob"] < 0.6
    assert q["has_meaningful_speech"] is False
    assert q["unique_line_ratio"] == pytest.approx(1 / 6, abs=0.01)
    assert "highly repetitive" in q["quality_notes"]


def test_repetition_ignores_case_and_punctuation():
    lines = [" Baby, baby, baby, oh!", " baby baby baby oh", " BABY BABY BABY OH..."] * 2
    q = quality([seg(l, i * 3, i * 3 + 3) for i, l in enumerate(lines)])
    assert "highly repetitive" in q["quality_notes"]


@pytest.mark.parametrize("line", ["Thank you.", "thanks for watching!", "Please subscribe",
                                  "You", "Bye!", "[Music]", "(music)", "♪", "♪♪♪", "Music...",
                                  "Thank you so much for watching!"])
def test_hallucination_regex_matches_fillers(line):
    assert server.HALLUCINATIONS.match(line)


@pytest.mark.parametrize("line", ["Thank you for coming to my talk about bread",
                                  "You should try this recipe", "Subscribe to the newsletter"])
def test_hallucination_regex_leaves_real_sentences(line):
    assert not server.HALLUCINATIONS.match(line)


def test_no_segments_is_not_meaningful():
    q = server._quality([], 0.0, "")
    assert q["has_meaningful_speech"] is False
    assert q["avg_no_speech_prob"] == 1.0


# --- MCP protocol over stdio ------------------------------------------------

def test_mcp_protocol_lists_only_transcribe_audio(media_root):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "server.py")],
        env={"MEDIA_ROOT": str(media_root), "PATH": "/usr/bin:/bin"},
        cwd=str(ROOT),
    )

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                return sorted(t.name for t in tools.tools)

    assert asyncio.run(run()) == ["transcribe_audio"]


# --- real transcription (only when the model is already cached) -------------

def _model_cached() -> bool:
    from faster_whisper.utils import download_model
    try:
        download_model(server.MODEL_SIZE, local_files_only=True, cache_dir=server.MODEL_DIR)
        return True
    except Exception:
        return False


FFMPEG = shutil.which("ffmpeg") or ("/usr/local/bin/ffmpeg"
                                    if Path("/usr/local/bin/ffmpeg").exists() else None)
real_model = pytest.mark.skipif(
    not (_model_cached() and shutil.which("say") and FFMPEG),
    reason=f"needs cached '{server.MODEL_SIZE}' model (run warmup.py), macOS say, and ffmpeg",
)

SPEECH = ("Basil hates the fridge. To keep it fresh for a week, trim the stems, stand the "
          "bunch in a glass of water like cut flowers, and leave it on the counter away "
          "from direct sunlight. Change the water every two days.")


def _to_wav(args, out: Path) -> None:
    subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args,
                    "-ac", "1", "-ar", "16000", str(out)], check=True)


@real_model
def test_real_transcription_of_spoken_clip(media_root, tmp_path):
    aiff = tmp_path / "speech.aiff"
    subprocess.run(["say", "-o", str(aiff), SPEECH], check=True)
    wav = media_root / "job" / "audio.wav"
    wav.parent.mkdir()
    _to_wav(["-i", str(aiff)], wav)

    result = server.run_transcribe(str(wav), "en")
    assert result["success"] is True, result["error"]
    assert result["language"] == "en"
    assert result["has_meaningful_speech"] is True, result["quality_notes"]
    text = result["text"].lower()
    assert "basil" in text and "water" in text


@real_model
def test_real_sine_tone_is_not_meaningful(media_root):
    wav = media_root / "job" / "tone.wav"
    wav.parent.mkdir()
    _to_wav(["-f", "lavfi", "-i", "sine=frequency=440:duration=20"], wav)

    result = server.run_transcribe(str(wav))
    assert result["success"] is True, result["error"]
    assert result["has_meaningful_speech"] is False
    assert result["quality_notes"] != "ok"
