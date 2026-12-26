#!/bin/sh
# The natural Irish voice for spoken replies: Chatterbox Turbo (MIT), about
# 420 MB, speaking as "Jenny (Dioco)", and the MLX engine that runs it on this
# Mac's GPU. In a folder of its own outside the app, about 1 GB with the
# engine; delete that folder to remove it. Apple silicon only.
# Voice: https://github.com/dioco-group/jenny-tts-dataset (attribution required).
# app/Resources/jenny.safetensors holds what the model learned from three of its clips.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$HOME/Library/Application Support/Freefall/irish-voice"
URL=https://huggingface.co/mlx-community/chatterbox-turbo-4bit/resolve/c63817725071d7b5269c7b558772d6e8cbf59cec
SHA=59603c7f62272b72d4b1d7870e0bf546b5f88561a367daf6fd6282da997a54a4
mkdir -p "$DIR/model"
[ -x "$DIR/venv/bin/python" ] || uv venv -q --python 3.12 "$DIR/venv"
uv pip install -q --python "$DIR/venv/bin/python" --exclude-newer 2026-12-26 mlx-audio==0.6.13
if ! echo "$SHA  $DIR/model/model.safetensors" | shasum -a 256 -c - >/dev/null 2>&1; then
  curl -fL -o "$DIR/model/model.part" "$URL/model.safetensors"
  echo "$SHA  $DIR/model/model.part" | shasum -a 256 -c - >/dev/null
  mv "$DIR/model/model.part" "$DIR/model/model.safetensors"
fi
for f in added_tokens.json config.json merges.txt model.safetensors.index.json special_tokens_map.json \
  tokenizer_config.json vocab.json; do
  [ -s "$DIR/model/$f" ] || curl -fsSL -o "$DIR/model/$f" "$URL/$f"
done
cp "$ROOT/app/Resources/jenny.safetensors" "$DIR/model/conds.safetensors"
cp "$ROOT/app/Resources/natural_voice.py" "$DIR/natural_voice.py"
echo "Ready. Pick it in Jarvis: Settings > Voice > Voice engine."
