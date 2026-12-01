#!/usr/bin/env bash
# CloudForge one-shot installer. Works in Git Bash, Linux and macOS.
# Usage:  bash scripts/setup.sh [--keyring] [--no-wizard] [--no-tests]
# It creates .venv, installs CloudForge (editable), runs the tests and `cloudforge doctor`,
# then starts `cloudforge setup` (masked API-key prompt). It never reads or prints your key.
set -euo pipefail

KEYRING=0; WIZARD=1; TESTS=1
for a in "$@"; do
  case "$a" in
    --keyring) KEYRING=1 ;;
    --no-wizard) WIZARD=0 ;;
    --no-tests) TESTS=0 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "Unknown option: $a" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 1. Find Python 3.11+
PY=""
for c in python3 python py; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then echo "ERROR: Python 3.11+ not found on PATH." >&2; exit 1; fi
echo "==> Using $($PY --version)"

# 2. Virtual environment (Windows venvs use Scripts/, others use bin/)
if [ ! -d .venv ]; then
  echo "==> Creating .venv"
  "$PY" -m venv .venv
else
  echo "==> .venv already exists, reusing it"
fi
if [ -f .venv/Scripts/python.exe ]; then VPY=".venv/Scripts/python.exe"; else VPY=".venv/bin/python"; fi

# 3. Install
echo "==> Installing CloudForge (typer, rich, pydantic, openai + dev tools)"
EXTRAS="dev"; [ "$KEYRING" = 1 ] && EXTRAS="dev,keyring"
"$VPY" -m pip install --quiet --upgrade pip
"$VPY" -m pip install --quiet -e ".[$EXTRAS]"

# 4. Verify (mocked tests only: no API key or network needed)
if [ "$TESTS" = 1 ]; then
  echo "==> Running tests (mocked provider, free)"
  "$VPY" -m pytest -q
fi
echo "==> Diagnostics"
"$VPY" -m cloudforge.cli doctor || true

cat <<EOF

Done. Start CloudForge from ANY folder (that folder becomes the workspace):
  bash "$ROOT/scripts/cloudforge.sh" run "Summarize this project"
Optional shortcut - add to ~/.bashrc:
  alias cloudforge='bash "$ROOT/scripts/cloudforge.sh"'
EOF

# 5. First-run wizard (masked key prompt; needs an interactive terminal)
if [ "$WIZARD" = 1 ] && [ -t 0 ]; then
  echo
  read -r -p "Run 'cloudforge setup' now to enter your OpenAI key (masked)? [Y/n] " ans
  case "${ans:-Y}" in [Yy]*) "$VPY" -m cloudforge.cli setup ;; esac
fi
