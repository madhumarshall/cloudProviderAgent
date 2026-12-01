#!/usr/bin/env bash
# Run CloudForge without activating the venv. Keeps your current folder (= default workspace).
# Usage: bash <repo>/scripts/cloudforge.sh run "your goal"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pick_python() {
  if [ -f "$ROOT/.venv/Scripts/python.exe" ]; then VPY="$ROOT/.venv/Scripts/python.exe"
  elif [ -f "$ROOT/.venv/bin/python" ]; then VPY="$ROOT/.venv/bin/python"
  elif [ -f "$ROOT/.venv-linux/bin/python" ]; then VPY="$ROOT/.venv-linux/bin/python"
  elif [ -f "$ROOT/runtime/python/python.exe" ]; then VPY="$ROOT/runtime/python/python.exe"
  else VPY=""; fi
}
pick_python
if [ -z "$VPY" ]; then
  echo "CloudForge is not installed yet (no .venv)." >&2
  if [ -t 0 ]; then
    read -r -p "Create .venv and install now? [Y/n] " ans
    case "${ans:-Y}" in [Nn]*) exit 1 ;; esac
    bash "$ROOT/scripts/setup.sh" --no-tests --no-wizard || exit 1
    pick_python
  else
    echo "Run: bash $ROOT/scripts/setup.sh" >&2; exit 1
  fi
fi
# Git Bash (mintty) is not a real Windows console: hidden key input only works through winpty.
if [ -t 0 ] && [ -t 1 ] && command -v winpty >/dev/null 2>&1 && [ "${VPY##*.}" = "exe" ]; then
  exec winpty "$VPY" -m cloudforge.cli "$@"
fi
exec "$VPY" -m cloudforge.cli "$@"
