#!/usr/bin/env python3
"""Download and load the Whisper model once, so Hermes's first call is fast.

Usage:
  venv/bin/python warmup.py            # uses WHISPER_MODEL (default small)
  WHISPER_MODEL=base venv/bin/python warmup.py

The first run downloads the model into the Hugging Face cache (or
WHISPER_MODEL_DIR): about 75 MB for tiny, 145 MB for base, 460 MB for small,
1.5 GB for medium. Later runs just load it from disk.
"""

import time

import numpy as np

import server


def main() -> None:
    print(f"Model: {server.MODEL_SIZE}  threads: {server.THREADS}  "
          f"cache: {server.MODEL_DIR or 'Hugging Face default (~/.cache/huggingface/hub)'}")
    started = time.time()
    model = server._get_model()
    print(f"Downloaded/loaded in {time.time() - started:.1f}s")

    # One tiny decode so the first real call doesn't pay any one-time setup cost.
    started = time.time()
    segments, _ = model.transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1)
    list(segments)
    print(f"Test decode of 1s silence: {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
