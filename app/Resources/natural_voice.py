"""Speaks lines in a natural voice for the Mac app (FreefallClient/NaturalSpeech.swift).

stdin: one JSON object per line, {"id": 1, "text": "...", "speed": 1.0}.
stdout: frames of id and byte count (two little-endian uint32), then that much
16-bit mono PCM at 24 kHz. A frame without bytes ends its line.
Chatterbox Turbo runs on this Mac's GPU, speaking as Jenny (Dioco). Runs in its
own environment (scripts/install_natural_voice.sh), offline, and exits when
stdin closes.
"""

import json
import os
import re
import struct
import sys

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TQDM_DISABLE="1")

import mlx.core as mx  # noqa: E402
import numpy as np  # noqa: E402

RATE = 24_000
PAUSE = np.zeros(int(RATE * 0.12), dtype=np.float32)  # between sentences


def sentences(text: str) -> list[str]:
    """Each is spoken as soon as it is ready. Very short ones join the next:
    alone, "Done." comes out odd."""
    parts, held = [], ""
    for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        held = f"{held} {s}".strip()
        if len(held) >= 20:
            parts.append(held)
            held = ""
    if held and parts and len(held) < 12:
        parts[-1] += " " + held
    elif held:
        parts.append(held)
    return parts


def stretch(x: np.ndarray, speed: float) -> np.ndarray:
    """Faster or slower at the same pitch (overlapping windows, best match)."""
    if abs(speed - 1) < 0.03 or len(x) < 4096:
        return x
    n, hop, seek = 1024, 512, 256
    window = np.hanning(n + 1)[:n].astype(np.float32)
    count = int((len(x) - n - 2 * seek) / (hop * speed))
    out = np.zeros(count * hop + n, dtype=np.float32)
    at = 0
    for i in range(count):
        want = int(i * hop * speed)
        if i:
            tail = x[at + hop : at + hop + hop]  # what would have come next
            lo = max(0, want - seek)
            area = x[lo : want + seek + hop]
            at = lo + int(np.argmax(np.correlate(area, tail, "valid")))
        out[i * hop : i * hop + n] += x[at : at + n] * window
    return out


def main(folder: str) -> None:
    out = sys.stdout.buffer
    sys.stdout = sys.stderr  # nothing a library prints may land between frames
    from mlx_audio.tts.utils import load_model

    voice = load_model(folder)
    voice._s3tokenizer = None  # only needed to learn a new voice
    mx.set_cache_limit(64 << 20)

    def frame(line_id: int, pcm: bytes) -> None:
        out.write(struct.pack("<II", line_id, len(pcm)) + pcm)
        out.flush()

    def say(text: str) -> np.ndarray:
        # 25 tokens are a second of sound: room for slow speech, not for rambling.
        most = 50 + len(text) * 4
        return np.concatenate(
            [np.array(r.audio, dtype=np.float32).reshape(-1) for r in voice.generate(text, max_tokens=min(800, most), split_pattern=None)]
        )

    say("Ready when you are.")  # the first run is slow: have it over before the first line
    frame(0, b"")
    for line in sys.stdin:
        request = json.loads(line)
        speed = min(2.0, max(0.5, float(request.get("speed", 1.0))))
        for sentence in sentences(request["text"]):
            try:
                sound = np.concatenate([stretch(say(sentence), speed), PAUSE])
            except Exception as exc:  # one unreadable line must not end the voice
                print(f"line {request['id']}: {type(exc).__name__}", file=sys.stderr)
                continue
            frame(request["id"], (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
        frame(request["id"], b"")


if __name__ == "__main__":
    main(sys.argv[1])
