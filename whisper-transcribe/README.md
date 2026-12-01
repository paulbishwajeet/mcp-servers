# whisper-transcribe

A local, on-device speech-to-text MCP (Model Context Protocol) server. It
transcribes audio with [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
on the CPU (int8) and hands back only the transcript text plus a few
quality signals that tell the agent whether the transcript is worth trusting.

It is the second half of the **Curator** Hermes profile's pipeline:
`media-download` writes `audio.wav` into a job folder under `MEDIA_ROOT`,
and this server turns it into text.

## Why local-only

- Audio is read from disk and decoded on this Mac. It is never uploaded to
  a speech API, and audio bytes are never returned to the caller.
- The only network access is the one-time model download from Hugging
  Face (`warmup.py`). After that it runs fully offline.
- Only files inside `MEDIA_ROOT` can be transcribed, so the agent can't be
  talked into reading arbitrary files from disk.
- Logs (stderr only) contain file names and stats (duration, word count,
  timing), never the transcript.

## What it exposes

One MCP tool:

```
transcribe_audio(file_path: str, language: str = "") -> dict
```

- `file_path`: path to an audio or video file **inside `MEDIA_ROOT`**,
  normally the `audio_path` returned by `media-download`'s `download_video`.
  The path is resolved (following `..` and symlinks) before checking, so
  escapes are rejected.
- `language`: optional ISO code (`"en"`, `"hi"`, `"es"`, …). Empty means
  auto-detect.

Transcription uses `beam_size=5`, `vad_filter=True` (Silero VAD skips
silence and music-only stretches) and `condition_on_previous_text=False`
(fewer runaway repetition loops). The model is loaded on the first call
and reused afterwards.

Returns:

```json
{
  "success": true,
  "text": "If you have ever bought a bunch of fresh basil…",
  "language": "en",
  "language_probability": 0.999,
  "duration_sec": 52.0,
  "speech_sec": 52.0,
  "word_count": 177,
  "words_per_min": 204.2,
  "avg_no_speech_prob": 0.008,
  "unique_line_ratio": 1.0,
  "has_meaningful_speech": true,
  "quality_notes": "ok",
  "elapsed_sec": 9.6,
  "error": ""
}
```

On failure (path outside `MEDIA_ROOT`, missing file, undecodable audio,
model download failure, …) you get the same keys with `success: false`
and an `error` message (max 500 chars). The server never raises an
unhandled exception through MCP.

### Meaningful-speech rules

Many reels are music with text overlays. Whisper then hallucinates ("Thank
you for watching", "[Music]") or transcribes looping lyrics.
`has_meaningful_speech` is `false` if **any** of these hold, and
`quality_notes` lists which (`"ok"` otherwise):

| Rule | Note |
|---|---|
| fewer than 15 words | `fewer than 15 words` |
| less than 5 s of speech (sum of segment lengths) | `less than 5s of speech` |
| average `no_speech_prob` > 0.6 | `mostly non-speech audio` |
| unique-line ratio < 0.5 after dropping filler lines (case and punctuation ignored) | `highly repetitive (likely song lyrics or a loop)` |
| every line is a filler phrase: thank you / thanks for watching / please subscribe / subscribe / you / bye / [music] / (music) / ♪ / music | `only filler/hallucination phrases` |

When it's `false`, the agent should rely on the post's caption and title
instead of the transcript.

## Environment variables

See `.env.example`. Hermes sets these in the `env:` block of
`config.yaml`; the server does not read a `.env` file.

| Var | Default | Purpose |
|---|---|---|
| `MEDIA_ROOT` | `~/.hermes/profiles/curator/media-tmp` | Only files under here can be transcribed; must match `media-download`'s |
| `WHISPER_MODEL` | `small` | `tiny` / `base` / `small` / `medium` |
| `WHISPER_THREADS` | `8` | CPU threads |
| `WHISPER_MODEL_DIR` | unset | Optional model cache folder (default is the Hugging Face cache, `~/.cache/huggingface/hub`) |

## Install

### 1. Homebrew Python 3.12

```bash
brew install python@3.12
python3.12 --version
```

ffmpeg isn't needed by the server (faster-whisper decodes audio with
PyAV), but the real-transcription tests use it: `brew install ffmpeg`.

### 2. Python virtual environment

This server has its own venv, separate from Hermes Agent and from every
other server in this repo. Install only with `venv/bin/pip`.

```bash
cd whisper-transcribe
python3.12 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/pip install -r requirements-dev.txt   # pytest, for the test suite
```

Two pins in `requirements.txt` matter on an Intel Mac:

- **`onnxruntime==1.23.2`.** faster-whisper uses onnxruntime for its VAD
  filter. onnxruntime 1.24+ publishes no macOS x86_64 wheels, so pip
  would try to build it from source and fail. 1.23.2 is the last release
  with Intel Mac wheels, for Python 3.10–3.13. That's why the venv uses
  Python 3.12.
- **`av<19`.** faster-whisper 1.2.1 (the latest release) calls
  `av.open(..., metadata_errors="ignore")`, an argument PyAV 19 removed.
  With av 19 every file fails with `open() got an unexpected keyword
  argument 'metadata_errors'`. av 18.1.0 works. Drop the cap once
  faster-whisper supports av 19.

PyTorch is not needed and is deliberately not installed: faster-whisper
runs on CTranslate2, and recent PyTorch has no Intel Mac wheels anyway.

## Model warm-up

The first time a model is used, it's downloaded from Hugging Face (about
460 MB for `small`). Do this **before** wiring the server into Hermes, so
the first real call doesn't time out while downloading:

```bash
venv/bin/python warmup.py                     # WHISPER_MODEL, default small
WHISPER_MODEL=base venv/bin/python warmup.py  # another size
```

It prints the download/load time and runs one tiny test decode.

## Model sizes and speed on this Mac

Measured on the 2019 MacBook Pro (Intel i9, 8 cores), `WHISPER_THREADS=8`,
int8, with a 52-second English clip made with macOS `say`:

| Model | Download | Load (cached) | Transcribe 52 s clip | Speed | Notes |
|---|---|---|---|---|---|
| `tiny` | ~75 MB | – | not measured | – | Noticeably less accurate; last resort |
| `base` | ~145 MB | 0.9 s | **2.9 s** | ~18× real time | 176/177 words, good on clean speech |
| `small` | ~460 MB | 1.4 s | **9.6 s** | ~5.4× real time | Default. Better with accents, music beds and non-English |
| `medium` | ~1.5 GB | – | not measured (expect roughly 3× `small`) | – | Usually overkill for reels |

A typical 30–90 s reel takes about 5–17 s with `small`. Synthetic `say`
speech is clean, so real reels with background music benefit more from
`small` than this benchmark shows. Stick with `small` unless speed becomes
a problem.

## Testing (three stages)

### A. Unit tests

```bash
venv/bin/python -m pytest
```

These cover the path restriction (`/etc/passwd`, `../` escapes and
symlinks rejected, missing files reported), the quality heuristic on fake
segments, and an MCP protocol test that starts `server.py` over stdio and
checks the tool list. Two real-transcription tests run only when the
model is already cached (run `warmup.py` first): a spoken clip generated
with `say` must be meaningful, and a 20 s 440 Hz sine tone must not.

### B. A real file, outside MCP

```bash
venv/bin/python try_transcribe.py /path/to/audio.wav        # auto-detect language
venv/bin/python try_transcribe.py /path/to/audio.wav en     # force English
```

For this run only, the file's own folder is treated as `MEDIA_ROOT`, so
any local file works. It prints the JSON result. `elapsed_sec` on this
first call includes loading the model.

### C. MCP Inspector

```bash
npx @modelcontextprotocol/inspector -e MEDIA_ROOT=/tmp/curator-test venv/bin/python server.py
```

Put a WAV under `/tmp/curator-test/` (for example
`/tmp/curator-test/test/audio.wav`), then call `transcribe_audio` with
its full path under **Tools**. Hermes gets exactly the same JSON.

## Wiring into Hermes

In `~/.hermes/profiles/curator/config.yaml`:

```yaml
mcp_servers:
  whisper_transcribe:
    command: "/Users/bishpaul/workspace/github/mcp-servers/whisper-transcribe/venv/bin/python"
    args: ["/Users/bishpaul/workspace/github/mcp-servers/whisper-transcribe/server.py"]
    env:
      MEDIA_ROOT: "/Users/bishpaul/.hermes/profiles/curator/media-tmp"
      WHISPER_MODEL: "small"
      WHISPER_THREADS: "8"
```

Use the venv's own `python`, and keep `MEDIA_ROOT` identical to
`media-download`'s.

## Troubleshooting

- **`pip install` fails on onnxruntime** ("No matching distribution" or a
  source build error). The venv was built with the wrong Python. Wheels
  for 1.23.2 exist only for Python 3.10–3.13. Delete `venv/` and recreate
  it with `python3.12 -m venv venv`.
- **Every call fails with `unexpected keyword argument
  'metadata_errors'`.** av 19 got installed. Run `venv/bin/pip install
  "av<19"`.
- **Too slow.** Set `WHISPER_MODEL: "base"` (about 3× faster here), run
  `WHISPER_MODEL=base venv/bin/python warmup.py`, and restart Hermes.
- **The first call times out.** The model was still downloading. Run
  `warmup.py` once for the model in `config.yaml`.
- **Restarting Hermes after a config change.** Use `launchctl stop
  <label>` then `launchctl start <label>`. `launchctl kickstart` doesn't
  actually restart the gateway on this machine.
- **The server connects and then dies, or Hermes reports JSON/protocol
  errors.** Something printed to stdout. stdout is the MCP protocol
  channel, so any `print()` without `file=sys.stderr` breaks it. All
  logging in `server.py` goes to stderr, and the transcription runs with
  stdout redirected to stderr as a safeguard; keep it that way when
  editing.
