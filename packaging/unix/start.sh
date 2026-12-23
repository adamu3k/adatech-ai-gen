#!/bin/sh
# Starts Adatech AI Gen on Linux or a Mac. The first start fetches Python and what the app needs into the app's own folder.
#   ./start.sh            open the app
#   ./start.sh --server   no window: use it from a phone or another computer, with a key
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
UV=0.14.0
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)  F=uv-aarch64-apple-darwin;      SUM=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1; BASE="$HOME/Library/Application Support/Adatech AI Gen" ;;
  Linux-x86_64)  F=uv-x86_64-unknown-linux-gnu;  SUM=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9; BASE="${XDG_DATA_HOME:-$HOME/.local/share}/adatech-ai-gen" ;;
  Darwin-*) echo "Adatech AI Gen needs a Mac with an M chip."; exit 1 ;;
  *) echo "Adatech AI Gen needs 64-bit Linux on an Intel or AMD processor, or a Mac with an M chip."; exit 1 ;;
esac
BASE="${ADATECH_DATA:-$BASE}"
RUN="$BASE/runtime"
mkdir -p "$RUN"
export UV_CACHE_DIR="$RUN/cache" UV_PYTHON_INSTALL_DIR="$RUN/python" UV_NO_PROGRESS=1
if [ ! -x "$RUN/$F/uv" ]; then
  echo "First start: getting Python. This happens once."
  T="$RUN/uv.tar.gz"
  URL="https://github.com/astral-sh/uv/releases/download/$UV/$F.tar.gz"
  if command -v curl >/dev/null; then curl -fL --retry 3 -sS -o "$T" "$URL"; else wget -q -O "$T" "$URL"; fi
  GOT=$( (sha256sum "$T" 2>/dev/null || shasum -a 256 "$T") | cut -d' ' -f1)
  [ "$GOT" = "$SUM" ] || { echo "The download was damaged. Start the app again."; rm -f "$T"; exit 1; }
  tar -xzf "$T" -C "$RUN" && rm -f "$T"
fi
NEED=$(cksum < "$HERE/requirements.txt")
if [ ! -x "$RUN/venv/bin/python" ] || [ "$(cat "$RUN/ready" 2>/dev/null)" != "$NEED" ]; then
  echo "Installing the app's parts, about 500 MB. This takes a few minutes, once."
  "$RUN/$F/uv" -q venv --python 3.12 --clear "$RUN/venv"
  "$RUN/$F/uv" -q pip install --python "$RUN/venv/bin/python" -r "$HERE/requirements.txt"
  echo "$NEED" > "$RUN/ready"
  rm -rf "$RUN/cache"
fi
cd "$HERE"
exec "$RUN/venv/bin/python" app.py "$@"
