#!/usr/bin/env bash
# CloudForge installer for Ubuntu/Debian (also works in WSL, macOS and other Linux).
# Usage: bash install.sh [--no-tests] [--no-wizard]
# Finds Python 3.11+ (offers to apt-install it), creates a venv, installs CloudForge,
# adds a `cloudforge` command to ~/.local/bin, and runs `cloudforge doctor`.
set -euo pipefail

TESTS=1; WIZARD=1
for a in "$@"; do
  case "$a" in
    --no-tests) TESTS=0 ;;
    --no-wizard) WIZARD=0 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "Unknown option: $a" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

ok_py() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; }
find_py() {
  for c in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && ok_py "$c"; then echo "$c"; return 0; fi
  done
  return 1
}

PY="$(find_py || true)"
if [ -z "$PY" ]; then
  echo "Python 3.11+ was not found."
  if command -v apt-get >/dev/null 2>&1; then
    read -r -p "Install python3, python3-venv and python3-pip with apt (needs sudo)? [Y/n] " ans
    case "${ans:-Y}" in [Nn]*) exit 1 ;; esac
    sudo apt-get update
    sudo apt-get install -y python3 python3-venv python3-pip
    PY="$(find_py || true)"
    if [ -z "$PY" ]; then
      echo "The apt Python is older than 3.11 (Ubuntu 22.04 ships 3.10)." >&2
      echo "Install a newer one, then rerun:" >&2
      echo "  sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt install python3.12 python3.12-venv" >&2
      exit 1
    fi
  else
    echo "Install Python 3.11+ for your OS and rerun." >&2; exit 1
  fi
fi
echo "==> Using $($PY --version)"

# A .venv created on Windows (Scripts/) cannot run on Linux, so use a separate folder.
VENV=".venv"
if [ -d .venv ] && [ ! -x .venv/bin/python ]; then VENV=".venv-linux"; fi
if [ ! -x "$VENV/bin/python" ]; then
  echo "==> Creating $VENV"
  if ! "$PY" -m venv "$VENV"; then
    echo "venv failed. On Ubuntu run: sudo apt install python3-venv  (then rerun)" >&2
    rm -rf "$VENV"; exit 1
  fi
else
  echo "==> $VENV already exists, reusing it"
fi
VPY="$ROOT/$VENV/bin/python"

echo "==> Installing CloudForge"
"$VPY" -m pip install --quiet --upgrade pip
"$VPY" -m pip install --quiet -e ".[dev]"

if [ "$TESTS" = 1 ]; then
  echo "==> Running tests (mocked, free)"
  "$VPY" -m pytest -q
fi

# `cloudforge` command usable from any folder (that folder becomes the workspace).
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/cloudforge" <<EOF
#!/usr/bin/env bash
exec "$VPY" -m cloudforge.cli "\$@"
EOF
chmod +x "$HOME/.local/bin/cloudforge"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "NOTE: add to ~/.bashrc:  export PATH=\"\$HOME/.local/bin:\$PATH\"  (then open a new terminal)" ;;
esac

echo "==> Diagnostics"
"$VPY" -m cloudforge.cli doctor || true

cat <<EOF

Done. From any project folder run:
  cloudforge setup    # choose provider, enter key (masked)
  cloudforge chat     # interactive session in the current folder
EOF

if [ "$WIZARD" = 1 ] && [ -t 0 ]; then
  read -r -p "Run 'cloudforge setup' now? [Y/n] " ans
  case "${ans:-Y}" in [Yy]*) "$VPY" -m cloudforge.cli setup ;; esac
fi
