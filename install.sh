#!/usr/bin/env sh
# EZ Music Video Maker installer for macOS and Linux.
# Needs nothing pre-installed: it fetches uv, which then downloads Python, FFmpeg and every library.
set -eu
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
    echo "==> Installing uv (Python package manager)..."
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    else
        wget -qO- https://astral.sh/uv/install.sh | sh
    fi
    export PATH="$HOME/.local/bin:$PATH"
fi

echo "==> Installing Python, FFmpeg and EZ-MVM (first run downloads ~300 MB)..."
uv sync --extra gui --no-dev

chmod +x ezmvm.sh ezmvm-gui.sh 2>/dev/null || true
echo "==> Checking the install..."
.venv/bin/ezmvm doctor

echo
echo "All set. Start the app with ./ezmvm-gui.sh, or use the command line: ./ezmvm.sh --help"
