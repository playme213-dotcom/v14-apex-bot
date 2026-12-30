#!/usr/bin/env bash
# install.sh — Bootstrap a fresh Vultr (or any Ubuntu/Debian) server for the
# V14 Apex Bot. Runs once on a new PC/server, then hand off to ./connect.sh.
#
#   ./install.sh <SERVER_IP> [ROOT_PASSWORD]
#
# What it does:
#   1) Generates this PC's ed25519 SSH key (if missing)
#   2) Installs the key on the server (root password bootstrap or existing key)
#   3) Installs Python venv + Rust toolchain + trading libs on the server
#   4) Syncs the local live bundle to the server
#   5) Leaves the server ready for `./connect.sh` option [5] to launch
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_IP="${1:-}"
ROOT_PW="${2:-}"

if [ -z "$SERVER_IP" ]; then
    echo "Usage: ./install.sh <SERVER_IP> [ROOT_PASSWORD]"
    echo "  SERVER_IP   Vultr (or any) server IP address"
    echo "  ROOT_PASSWORD (optional) used for one-time key bootstrap"
    exit 1
fi

echo "=========================================================================="
echo "   🚀 V14 Apex Bot — Fresh Server Installer"
echo "   Target : root@$SERVER_IP"
echo "=========================================================================="

# --- 1) SSH key for this PC ------------------------------------------------
KEY_PATH="$DIR/id_rsa_key"
if [ ! -f "$KEY_PATH" ]; then
    echo "   🔑 Generating ed25519 key at $KEY_PATH ..."
    mkdir -p "$HOME/.ssh"
    ssh-keygen -q -t ed25519 -N "" -C "v14-bot@$(hostname)-install" -f "$KEY_PATH"
fi
chmod 600 "$KEY_PATH"
PUB_KEY="$(cat "$KEY_PATH.pub")"

# --- 2) Authorize this PC on the server ------------------------------------
echo "   🔓 Authorizing this PC's key on root@$SERVER_IP ..."
if [ -n "$ROOT_PW" ]; then
    # One-time bootstrap: password auth to append the key.
    sshpass_cmd=""
    if command -v sshpass >/dev/null 2>&1; then sshpass_cmd="sshpass -p '$ROOT_PW'"; fi
    if [ -z "$sshpass_cmd" ]; then
        echo "      ⚠️  sshpass not installed; try: apt-get install -y sshpass"
        echo "      Run this manually instead:"
        echo "      ssh root@$SERVER_IP \"mkdir -p ~/.ssh && echo '$PUB_KEY' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys\""
    else
        $sshpass_cmd ssh -o StrictHostKeyChecking=accept-new root@"$SERVER_IP" \
            "mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '$PUB_KEY' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
    fi
else
    echo "      No root password given; assuming key access already works."
fi

# Verify key login
echo "   🔎 Testing key-based login..."
if ! ssh -i "$KEY_PATH" -o BatchMode=yes -o ConnectTimeout=10 root@"$SERVER_IP" 'echo KEY-LOGIN-OK' >/dev/null 2>&1; then
    echo "   ❌ Key login still failed. Authorize this PC's key first (see option [10]/[11] in ./connect.sh)."
    exit 1
fi
echo "   ✅ Key login works."

# --- 3) Save server IP for connect.sh --------------------------------------
echo "$SERVER_IP" > "$DIR/.server_config"
echo "   💾 Saved server IP to $DIR/.server_config"

# --- 4) Prepare the server environment -------------------------------------
echo "   📦 Preparing server environment (python, venv, rust, tmux, git)..."
ssh -i "$KEY_PATH" root@"$SERVER_IP" bash -s << 'REMOTE_SETUP'
    set -e
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq python3-pip python3-venv tmux curl git build-essential ca-certificates > /dev/null
    mkdir -p /root/v14-bot/logs
    if [ ! -d "/root/v14-bot/venv" ]; then
        python3 -m venv /root/v14-bot/venv
    fi
    /root/v14-bot/venv/bin/pip install --upgrade pip -qq
    /root/v14-bot/venv/bin/pip install -qq ccxt pandas numpy python-dotenv websockets wcwidth rich 'textual>=1.0,<9' > /dev/null
    if [ -f /root/v14-bot/requirements-rust.txt ]; then
        /root/v14-bot/venv/bin/pip install -qq -r /root/v14-bot/requirements-rust.txt > /dev/null || true
    else
        /root/v14-bot/venv/bin/pip install -qq 'maturin>=1.7,<2' > /dev/null || true
    fi
    export PATH="$HOME/.cargo/bin:$PATH"
    if [ -f "$HOME/.cargo/env" ]; then . "$HOME/.cargo/env"; fi
    if ! command -v cargo >/dev/null 2>&1; then
        curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
        . "$HOME/.cargo/env"
    fi
    /root/v14-bot/venv/bin/python -c 'import ccxt, pandas, numpy, websockets, dotenv, wcwidth, rich, textual, maturin; print("ALL PYTHON DEPENDENCIES READY")'
    cargo --version; rustc --version
REMOTE_SETUP

# --- 5) Sync the live bundle -----------------------------------------------
echo "   🔄 Syncing live bundle to server..."
./connect.sh <<'MENU'
2
MENU

echo ""
echo "=========================================================================="
echo "   ✅ Install complete — root@$SERVER_IP is ready."
echo ""
echo "   Next:  ./connect.sh   ->  option [5]  (launch bot + board)"
echo "          ./connect.sh   ->  option [6]  (attach to Textual Board)"
echo "          ./connect.sh   ->  option [1]  (interactive SSH shell)"
echo "=========================================================================="
