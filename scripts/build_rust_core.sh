#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "$HOME/.cargo/env" ]]; then
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"
fi

PYTHON_BIN="${PYTHON:-python3}"
if ! command -v cargo >/dev/null 2>&1 || ! command -v rustc >/dev/null 2>&1; then
  echo "Rust toolchain is missing. Install it with: curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal" >&2
  exit 1
fi
if ! "$PYTHON_BIN" -c 'import maturin' >/dev/null 2>&1; then
  "$PYTHON_BIN" -m pip install 'maturin>=1.7,<2'
fi

cd "$ROOT/rust/v14_core"
"$PYTHON_BIN" -m maturin build --release --locked --interpreter "$PYTHON_BIN"
WHEEL="$(find target/wheels -maxdepth 1 -name 'v14_core-*.whl' -print -quit)"
if [[ -z "$WHEEL" ]]; then
  echo "v14_core wheel was not produced" >&2
  exit 1
fi
if "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.prefix != sys.base_prefix else 1)'; then
  "$PYTHON_BIN" -m pip install --force-reinstall "$WHEEL"
else
  "$PYTHON_BIN" -m pip install --user --break-system-packages \
    --force-reinstall "$WHEEL"
fi
echo "Installed $WHEEL"
