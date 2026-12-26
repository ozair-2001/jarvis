"""Speaks lines with a Piper voice for the Mac app (FreefallClient/NaturalSpeech.swift).

stdin: one JSON object per line, {"id": 1, "text": "...", "speed": 1.0}.
stdout: frames of id and byte count (two little-endian uint32), then that much
16-bit mono PCM at the voice's own rate. A frame without bytes ends its line.
Runs in its own environment (scripts/install_natural_voice.sh), offline, and
exits when stdin closes.
"""

import json
import struct
import sys

from piper_tts import PiperVoice, SynthesisConfig


def main(model: str) -> None:
    voice = PiperVoice.load(model)
    out = sys.stdout.buffer

    def frame(line_id: int, pcm: bytes) -> None:
        out.write(struct.pack("<II", line_id, len(pcm)) + pcm)
        out.flush()

    list(voice.synthesize("Ready."))  # the first run is slow: have it over before the first line
    frame(0, b"")
    for line in sys.stdin:
        request = json.loads(line)
        speed = min(2.0, max(0.5, float(request.get("speed", 1.0))))
        try:
            config = SynthesisConfig(length_scale=voice.config.length_scale / speed, sentence_silence=0.15)
            for chunk in voice.synthesize(request["text"], config):
                frame(request["id"], chunk.audio_int16_bytes)
        except Exception as exc:  # one unreadable line must not end the voice
            print(f"line {request['id']}: {type(exc).__name__}", file=sys.stderr)
        frame(request["id"], b"")


if __name__ == "__main__":
    main(sys.argv[1])
