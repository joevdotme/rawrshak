#!/usr/bin/env bash
# Run Windows uv.exe against this repo from WSL (for Bluetooth + mitmproxy on the Windows network stack).
#   scripts/win.sh sync
#   scripts/win.sh run python -m mask scan
# The Windows venv lives under %LOCALAPPDATA%\rawrshak because venvs on \\wsl$ paths are unreliable.
set -euo pipefail

WINUV=${WINUV:-uv.exe}
command -v "$WINUV" >/dev/null || { echo "$WINUV not found. On Windows: winget install astral-sh.uv" >&2; exit 1; }

localappdata=$(cd /mnt/c && cmd.exe /c "echo %LOCALAPPDATA%" 2>/dev/null | tr -d '\r')
export UV_PROJECT_ENVIRONMENT="${localappdata}\\rawrshak\\.venv"
export UV_LINK_MODE=copy
export PYTHONUNBUFFERED=1
export WSLENV="${WSLENV:+$WSLENV:}UV_PROJECT_ENVIRONMENT:UV_LINK_MODE:PYTHONUNBUFFERED:SNIFF_DIR:SWAP_GIF"

cd "$(dirname "$0")/.."
exec "$WINUV" "$@"
