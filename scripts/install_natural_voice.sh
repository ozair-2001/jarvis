#!/bin/sh
# The natural Irish voice for spoken replies: "Jenny (Dioco)", about 63 MB, and
# the Piper engine that runs it, in a folder of their own outside the app.
# Everything runs on this Mac. Remove it by deleting that folder.
# Voice: https://github.com/dioco-group/jenny-tts-dataset (attribution required).
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$HOME/Library/Application Support/Freefall/natural-voice"
URL=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/jenny_dioco/medium
MODEL=en_GB-jenny_dioco-medium.onnx
SHA=62ba183a504cfcd8816ec1b50ee856ed318ccc9dd22fd0bedd7d839c95dfa20e
mkdir -p "$DIR"
[ -x "$DIR/venv/bin/python" ] || uv venv -q --python 3.12 "$DIR/venv"
uv pip install -q --python "$DIR/venv/bin/python" piper-tts==1.9.2
if ! echo "$SHA  $DIR/$MODEL" | shasum -a 256 -c - >/dev/null 2>&1; then
  curl -fL -o "$DIR/$MODEL.part" "$URL/$MODEL"
  echo "$SHA  $DIR/$MODEL.part" | shasum -a 256 -c - >/dev/null
  mv "$DIR/$MODEL.part" "$DIR/$MODEL"
fi
[ -s "$DIR/$MODEL.json" ] || curl -fsSL -o "$DIR/$MODEL.json" "$URL/$MODEL.json"
cp "$ROOT/app/Resources/natural_voice.py" "$DIR/natural_voice.py"
echo "Ready. Pick it in Jarvis: Settings > Voice > Voice engine."
