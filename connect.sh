#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="$DIR/.server_config"
DEFAULT_IP="45.76.202.148"
REPO_URL="https://github.com/playme213-dotcom/v14-apex-bot.git"
UPDATES_DIR="$DIR/updates"
VERSION_FILE="$DIR/VERSION"

# Read current local version
if [ -f "$VERSION_FILE" ]; then
    CURRENT_VERSION=$(cat "$VERSION_FILE" | tr -d '\r\n')
else
    CURRENT_VERSION="v14.2.0"
fi

# Load saved server IP if available, otherwise default
if [ -f "$CONFIG_FILE" ]; then
    SAVED_IP=$(cat "$CONFIG_FILE")
    SERVER_IP="${SAVED_IP:-$DEFAULT_IP}"
else
    SERVER_IP="$DEFAULT_IP"
fi

# SSH key resolution. Prefer the repo-local key, then this PC's own key.
# A fresh PC gets its own ed25519 identity instead of copying a private key
# between machines.
KEY_PATH=""
DEFAULT_SSH_KEY="$HOME/.ssh/id_ed25519"
for candidate in "$DIR/id_rsa_key" "$DIR/id_rsa" \
                 "$HOME/.ssh/id_ed25519" "$HOME/.ssh/id_rsa" "$HOME/.ssh/id_ecdsa"; do
    if [ -f "$candidate" ]; then
        KEY_PATH="$candidate"
        break
    fi
done

if [ -z "$KEY_PATH" ]; then
    echo "🔑 No SSH key found on this PC. Generating a new ed25519 key..."
    mkdir -p "$HOME/.ssh"
    chmod 700 "$HOME/.ssh"
    if ssh-keygen -q -t ed25519 -N "" -C "v14-bot@$(hostname)" -f "$DEFAULT_SSH_KEY"; then
        KEY_PATH="$DEFAULT_SSH_KEY"
        echo "   ✅ Created: $KEY_PATH"
        echo "   ⚠️  This key is not authorized on the server yet."
        echo "   👉 Run ./connect.sh and choose option [10] for authorization steps,"
        echo "      or use a PC that already has access to append the public key."
    else
        echo "   ❌ Could not generate an SSH key. Install OpenSSH client and retry."
        exit 1
    fi
fi

chmod 600 "$KEY_PATH" 2>/dev/null || true
SSH_PUB_PATH="${KEY_PATH}.pub"

# Resolve a usable public-key file for this PC's private key.
resolve_public_key() {
    PUBLIC_KEY_FILE="$SSH_PUB_PATH"
    if [ -f "$PUBLIC_KEY_FILE" ]; then
        return 0
    fi
    if [ -f "${KEY_PATH}.pub" ]; then
        PUBLIC_KEY_FILE="${KEY_PATH}.pub"
        return 0
    fi
    # ssh-copy-id requires a filename ending in .pub, so derive into one.
    DERIVED_PUB=$(mktemp "${TMPDIR:-/tmp}/v14_pubkey.XXXXXX.pub")
    if ssh-keygen -y -f "$KEY_PATH" > "$DERIVED_PUB" 2>/dev/null; then
        PUBLIC_KEY_FILE="$DERIVED_PUB"
        return 0
    fi
    rm -f "$DERIVED_PUB"
    echo "❌ Could not find or derive a public key for $KEY_PATH"
    return 1
}

SERVER="root@$SERVER_IP"
APP_DIR="/root/v14-bot"
DEPLOY_PATHS=(
    "VERSION"
    "connect.sh"
    "BOT_OVERVIEW.md"
    "start_bot.py"
    "slot_engine.py"
    "bot.py"
    "cmd_close.py"
    "cmd_strategies.py"
    ".tmux.conf"
    "for_improvement/slot_engine.py"
    "sim/feature_cache.py"
    "sim/replay_market.py"
    "v14_board.py"
    "requirements-tui.txt"
    "requirements-rust.txt"
    "rust"
    "scripts"
    "live"
)

# Live state that must survive a hot update. Learned price-reaction data is
# excluded from the tar stream below so a stale local checkpoint can never
# replace newer Vultr learning.
PRESERVE_PATHS=(
    "bot_statistics.json"
    ".env"
    "live/trade_data.csv"
    "live/strategy_pool/selection.json"
    "live/strategy_pool/governor_config.json"
    "live/strategy_pool/governor_state.json"
    "live/strategy_pool/sub_market_config.json"
    "live/learning_data/live_reactions.jsonl"
)

REMOTE_PACKAGE_CHECK='
cd /root/v14-bot
./venv/bin/python -m py_compile start_bot.py slot_engine.py bot.py cmd_close.py cmd_strategies.py v14_board.py for_improvement/slot_engine.py sim/feature_cache.py sim/replay_market.py live/*.py live/tui/*.py live/strategies/*.py
./venv/bin/python - <<PYCHECK
import os
os.environ["V14_LIVE_BUNDLE"] = "1"
import v14_core
from live.rust_accel import RUST_ACTIVE, RUST_KDJ_ACTIVE
if not (RUST_ACTIVE and RUST_KDJ_ACTIVE):
    raise SystemExit(
        f"Rust accelerator incomplete: market={RUST_ACTIVE} kdj={RUST_KDJ_ACTIVE}")
from live.paths import data_root
from live.strategy_loader import discover_strategies
from pathlib import Path
from live import strategy_pool
from live import slot_engine as plugin_engine
root = Path("live") if Path("live/strategies").is_dir() else Path(".")
strategies = discover_strategies(root / "strategies")
selected = strategy_pool.load_selection()
print("Data root:", data_root())
print("Deployed strategies:", len(strategies), ", ".join(sorted(strategies)))
print("Selected strategies:", ", ".join(selected) or "(all installed)")
if len(selected) > strategy_pool.MAX_ENABLED_STRATEGIES:
    raise SystemExit(
        f"selection has {len(selected)} strategies; maximum is "
        f"{strategy_pool.MAX_ENABLED_STRATEGIES}")
ok, keys, errors = strategy_pool.validate_selection(selected or None)
if not ok:
    raise SystemExit("; ".join(errors))
engine = plugin_engine.PluginSlotEngine()
slots = list(engine.slots.values())
expected = {1: 1, 5: 1}
expected_budgets = {1: 30.0, 2: 25.0, 3: 20.0, 4: 15.0, 5: 10.0}
counts = {}
for slot in slots:
    counts[slot.tier] = counts.get(slot.tier, 0) + 1
if len(slots) != 2 or counts != expected:
    raise SystemExit(
        f"slot book mismatch: slots={len(slots)} tiers={counts} "
        f"expected={expected}")
reserved = {s.slot_no: getattr(s, "reserved_for", None) for s in slots}
if reserved != {1: "LONG_ONLY", 2: "SHORT_ONLY"}:
    raise SystemExit(
        f"dual layout slots must be LONG_ONLY/SHORT_ONLY, found {reserved}")
budgets = {tier: float(plugin_engine.ENGINE.TIER_TOTAL_BUDGET_PCT[tier])
           for tier in expected_budgets}
if budgets != expected_budgets:
    raise SystemExit(
        f"tier budget mismatch: budgets={budgets} expected={expected_budgets}")
slot_budgets = sorted(round(float(s.budget_pct), 3) for s in slots)
if slot_budgets != [0.1, 0.3]:
    raise SystemExit(
        f"per-slot budgets must match master.json (0.1, 0.3), found {slot_budgets}")
equity = float(engine.account_equity)
slot_cap = float(engine.slot_notional_limit())
portfolio_cap = float(engine.portfolio_notional_limit())
if abs(slot_cap - equity) > 0.01:
    raise SystemExit(
        f"per-slot notional cap must be 1x equity (1/5 of 5x), found ${slot_cap:,.2f} vs ${equity:,.2f}")
if abs(portfolio_cap - equity * 5.0) > 0.01:
    raise SystemExit(
        f"portfolio notional cap must be 5x equity, found ${portfolio_cap:,.2f}")
print(f"Slot book: {len(slots)} dual slots (LONG_ONLY/SHORT_ONLY, tiers {counts})")
print(f"Per-slot budgets: {slot_budgets} (from master.json)")
print(f"Notional caps: slot ${slot_cap:,.2f} | portfolio ${portfolio_cap:,.2f}")
print(f"Tier budgets: {budgets}")
print("Strategy cap:", strategy_pool.MAX_ENABLED_STRATEGIES)
print("Rust accelerator: ACTIVE", v14_core.__file__)
print("Strategy folder and slot checks: PASSED")
PYCHECK
'

build_remote_rust_core() {
    echo "   🦀 Building Rust acceleration kernel on $SERVER..."
    ssh -i "$KEY_PATH" "$SERVER" bash -s <<'REMOTE_RUST'
        set -euo pipefail
        cd /root/v14-bot
        export PATH="$HOME/.cargo/bin:$PATH"
        export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-1}"
        if [ -f "$HOME/.cargo/env" ]; then
            # shellcheck disable=SC1091
            . "$HOME/.cargo/env"
        fi
        if ! command -v cargo >/dev/null 2>&1 || ! command -v rustc >/dev/null 2>&1; then
            echo "   Installing minimal Rust toolchain..."
            curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
                | sh -s -- -y --profile minimal
            # shellcheck disable=SC1091
            . "$HOME/.cargo/env"
        fi
        if [ ! -f requirements-rust.txt ] || [ ! -f scripts/build_rust_core.sh ]; then
            echo "Rust build files are missing from /root/v14-bot" >&2
            exit 1
        fi
        chmod +x scripts/build_rust_core.sh
        ./venv/bin/python -m pip install -qq -r requirements-rust.txt
        PYTHON=/root/v14-bot/venv/bin/python ./scripts/build_rust_core.sh
        ./venv/bin/python - <<'PY'
import v14_core
from live.rust_accel import RUST_ACTIVE, RUST_KDJ_ACTIVE
if not (RUST_ACTIVE and RUST_KDJ_ACTIVE):
    raise SystemExit(
        f"Rust kernel built but incomplete: market={RUST_ACTIVE} kdj={RUST_KDJ_ACTIVE}")
print("   ✅ Rust accelerator ready:", v14_core.__file__)
PY
REMOTE_RUST
}

# Function to fetch remote server version
get_remote_version() {
    ssh -n -i "$KEY_PATH" -o BatchMode=yes -o PasswordAuthentication=no \
        -o ConnectTimeout=5 "$SERVER" \
        "cat /root/v14-bot/VERSION 2>/dev/null || echo 'v14.1.0'" 2>/dev/null || echo "Unknown"
}

# Deploy the complete standalone live bundle. Credentials, stats, logs, and
# exchange state are deliberately excluded from this stream.
deploy_local_files() {
    echo "   🚀 Synchronizing complete live bundle to $SERVER:$APP_DIR/..."
    ssh -i "$KEY_PATH" "$SERVER" "mkdir -p '$APP_DIR/logs' '$APP_DIR/.deploy_stage' '$APP_DIR/live/learning_data'"
    # Snapshot the live pool & stats BEFORE any code swap, so the restart keeps
    # the same strategies and win/loss history.
    ssh -i "$KEY_PATH" "$SERVER" "cd '$APP_DIR' && for f in ${PRESERVE_PATHS[*]}; do \
        if [ -f \"\$f\" ]; then mkdir -p \".deploy_stage/\$(dirname \$f)\"; \
        cp -a \"\$f\" \".deploy_stage/\$f\"; fi; done; echo '   📦 preserved live selection & stats'"
    tar -C "$DIR" --exclude='__pycache__' --exclude='*.pyc' \
        --exclude='bot_statistics.json' --exclude='.env' --exclude='price_reaction_map.json' \
        --exclude='live/learning_data' --exclude='live/learning_data/*' \
        --exclude='rust/v14_core/target' --exclude='*.whl' \
        -czf - "${DEPLOY_PATHS[@]}" \
        | ssh -i "$KEY_PATH" "$SERVER" "tar -xzf - -C '$APP_DIR'"
    ssh -i "$KEY_PATH" "$SERVER" "cd '$APP_DIR' && for f in ${PRESERVE_PATHS[*]}; do \
        if [ -f \".deploy_stage/\$f\" ]; then cp -a \".deploy_stage/\$f\" \"\$f\"; fi; done; rm -rf .deploy_stage; echo '   ♻️  restored live selection & stats'"
    ssh -i "$KEY_PATH" "$SERVER" "chmod +x '$APP_DIR'/start_bot.py '$APP_DIR'/slot_engine.py '$APP_DIR'/bot.py '$APP_DIR'/live/start.py '$APP_DIR'/live/start_bot.py '$APP_DIR'/scripts/build_rust_core.sh 2>/dev/null || true"
    build_remote_rust_core
    echo "   🔎 Validating deployed strategy pool..."
    ssh -i "$KEY_PATH" "$SERVER" "$REMOTE_PACKAGE_CHECK"
}

# Clean deploy of the local live/ package: wipe remote application code (the
# venv, logs, .env and bot statistics survive), then stream a fresh live tree.
# Use when hot updates have drifted or the remote tree is unknown.
CLEAN_DEPLOY_PATHS=(
    "VERSION"
    "connect.sh"
    "BOT_OVERVIEW.md"
    "live/learning_data"
    ".tmux.conf"
    "bot.py"
    "cmd_close.py"
    "cmd_strategies.py"
    "slot_engine.py"
    "start_bot.py"
    "v14_board.py"
    "requirements-tui.txt"
    "requirements-rust.txt"
    "for_improvement/slot_engine.py"
    "strategy_pool"
    "sim/feature_cache.py"
    "sim/replay_market.py"
    "rust"
    "scripts"
    "live"
)

clean_deploy_live() {
    local stamp backup
    stamp=$(date +%Y%m%d_%H%M%S)
    backup="/root/v14-bot-clean-backup-$stamp"
    echo "=========================================================================="
    echo "   🧨 LIVE FOLDER CLEAN DEPLOY -> $SERVER:$APP_DIR"
    echo "=========================================================================="
    echo "Source : $DIR/live"
    echo "Backup : $backup"
    echo "Keeps  : venv/ logs/ .env bot_statistics.json"
    echo "Wipes  : every other file under $APP_DIR, then uploads the local live tree"
    echo "--------------------------------------------------------------------------"
    read -r -p "Type CLEAN to wipe and redeploy $SERVER_IP: " CONFIRM
    if [ "$CONFIRM" != "CLEAN" ]; then
        echo "Aborted. Nothing was changed."
        return 0
    fi
    echo "   1/6 backing up runtime state..."
    ssh -i "$KEY_PATH" "$SERVER" "mkdir -p '$backup' && cd '$APP_DIR' && \
        cp -a .env bot_statistics.json '$backup'/ 2>/dev/null || true; \
        cp -a live/strategy_pool/selection.json '$backup'/selection.json 2>/dev/null || true; \
        cp -a live/strategy_pool/governor_config.json '$backup'/governor_config.json 2>/dev/null || true; \
        cp -a live/strategy_pool/governor_state.json '$backup'/governor_state.json 2>/dev/null || true; \
        cp -a live/strategy_pool/sub_market_config.json '$backup'/sub_market_config.json 2>/dev/null || true; \
        cp -a live/trade_data.csv '$backup'/trade_data.csv 2>/dev/null || true; \
        if [ -d live/learning_data ]; then cp -a live/learning_data '$backup'/learning_data; fi; \
        echo '      backup ready'"
    echo "   2/6 stopping engine and board..."
    ssh -i "$KEY_PATH" "$SERVER" "tmux kill-session -t v14engine 2>/dev/null || true; \
        tmux kill-session -t v14bot 2>/dev/null || true; sleep 1"
    echo "   3/6 wiping remote application tree (venv/logs/state preserved)..."
    ssh -i "$KEY_PATH" "$SERVER" "cd '$APP_DIR' && find . -mindepth 1 -maxdepth 1 \
        ! -name venv ! -name logs ! -name .env ! -name bot_statistics.json \
        -exec rm -rf {} +"
    echo "   4/6 streaming local live/ package..."
    tar -C "$DIR" --exclude='__pycache__' --exclude='*.pyc' --exclude='*.log' \
        --exclude='.env' --exclude='bot_statistics.json' \
        --exclude='rust/v14_core/target' --exclude='*.whl' \
        -czf - "${CLEAN_DEPLOY_PATHS[@]}" \
        | ssh -i "$KEY_PATH" "$SERVER" "tar -xzf - -C '$APP_DIR'"
    ssh -i "$KEY_PATH" "$SERVER" "cd '$APP_DIR' && chmod +x live/start.py live/start_bot.py live/slot_engine.py scripts/build_rust_core.sh 2>/dev/null || true"
    echo "   4b/6 restoring runtime learning data..."
    ssh -i "$KEY_PATH" "$SERVER" "if [ -f '$backup'/trade_data.csv ]; then cp -a '$backup'/trade_data.csv '$APP_DIR'/live/trade_data.csv; fi; \
        if [ -d '$backup'/learning_data ]; then rm -rf '$APP_DIR'/live/learning_data; cp -a '$backup'/learning_data '$APP_DIR'/live/learning_data; fi; \
        if [ -f '$backup'/governor_config.json ]; then cp -a '$backup'/governor_config.json '$APP_DIR'/live/strategy_pool/governor_config.json; fi; \
        if [ -f '$backup'/governor_state.json ]; then cp -a '$backup'/governor_state.json '$APP_DIR'/live/strategy_pool/governor_state.json; fi; \
        if [ -f '$backup'/sub_market_config.json ]; then cp -a '$backup'/sub_market_config.json '$APP_DIR'/live/strategy_pool/sub_market_config.json; fi; \
        echo '      runtime data restored'"
    # Keep the previous operator selection only when every key still exists in
    # the freshly deployed strategy folder; otherwise keep the bundled one.
    ssh -i "$KEY_PATH" "$SERVER" bash -s "$backup" <<'REMOTE_SELECTION'
        set -euo pipefail
        cd /root/v14-bot
        ./venv/bin/python - "$1" <<'PY'
import json
import sys
from pathlib import Path
from live import strategy_pool

backup = Path(sys.argv[1])
candidate_file = backup / "selection.json"
selection_file = Path("live/strategy_pool/selection.json")
if not candidate_file.is_file():
    print("      no previous selection; using bundled selection")
    raise SystemExit(0)
try:
    payload = json.loads(candidate_file.read_text(encoding="utf-8"))
    enabled = payload.get("enabled") or payload.get("strategies") or []
except Exception as exc:
    print(f"      previous selection unreadable ({exc}); using bundled selection")
    raise SystemExit(0)
if not enabled:
    print("      previous selection is empty; using bundled selection")
    raise SystemExit(0)
ok, _keys, errors = strategy_pool.validate_selection(enabled)
if ok:
    selection_file.write_text(candidate_file.read_text(encoding="utf-8"), encoding="utf-8")
    print("      kept previous operator selection")
else:
    print("      previous selection invalid for this build; using bundled selection")
    print("      " + "; ".join(errors))
PY
REMOTE_SELECTION
    echo "   5/6 validating deployed package..."
    build_remote_rust_core
    ssh -i "$KEY_PATH" "$SERVER" "$REMOTE_PACKAGE_CHECK"
    echo "   6/6 restarting engine and Textual Board..."
    restart_remote_bot
    echo ""
    echo "   ✅ Clean live deploy complete. Version: $(get_remote_version)"
    echo "   📦 Previous tree backed up at $backup"
    echo "   ⚠️  Restore credentials from $backup/.env if the server was reimaged."
}

# Function to compare and auto-fetch latest updates before launching
auto_fetch_latest_bot() {
    echo "=========================================================================="
    echo " 🔄 [AUTO-SYNC] Version Check & Bot Synchronization: Local $CURRENT_VERSION"
    echo "=========================================================================="
    echo "   🌐 Deploying validated local slot-engine package..."
    deploy_local_files
    echo "   ✅ Synchronization complete! Server version is now: $(get_remote_version)"
    echo "=========================================================================="
}

restart_remote_bot() {
    echo "   🔄 Restarting the headless engine and Textual Board..."
    ssh -i "$KEY_PATH" "$SERVER" bash -s << 'RESTART_BOT'
        tmux kill-session -t v14engine 2>/dev/null || true
        tmux kill-session -t v14bot 2>/dev/null || true
        sleep 1
        tmux new-session -d -s v14engine 'cd /root/v14-bot && exec /root/v14-bot/venv/bin/python /root/v14-bot/live/start.py'
        sleep 3
        if tmux has-session -t v14engine 2>/dev/null; then
            echo "   ✅ v14engine (supervisor: engine + telegram + https) restarted."
        else
            echo "   ❌ v14engine session failed to start; check logs/start.log"
            exit 1
        fi
        # The supervisor brings up the Textual Board in its own tmux session.
        sleep 2
        if tmux has-session -t v14bot 2>/dev/null; then
            echo "   ✅ Textual v14bot session is up."
        else
            echo "   ⚠️  v14bot not yet up; it may start on the next supervisor cycle."
        fi
RESTART_BOT
}

REMOTE_VER=$(get_remote_version)

echo "=========================================================================="
echo "      🚀 V14 APEX MULTI-SLOT CCXT TRADING SUITE - ONE-CLICK MANAGER       "
echo "=========================================================================="
echo " 📌 Local Version: $CURRENT_VERSION | Remote Server Version: $REMOTE_VER"
echo " 📖 QUICK-START GUIDE FOR NEW SERVERS:"
echo "   1) Enter new server IP:   Select Option [7] to save your Vultr IP"
echo "   2) Build Environment:     Select Option [4] (Installs Python, Rust, CCXT, venv)"
echo "   3) Pull Latest Git:       Select Option [3] (Fetches latest commit/version)"
echo "   4) Launch 24/7 Bot:       Select Option [5] (Auto-syncs & runs with auto-updater)"
echo "   5) Check Live Dashboard:  Select Option [6] (Attach to Textual Board)"
echo "   6) Safe Hot-Reload Update: Select Option [8] (Waits for 0 open positions)"
echo "   7) New PC Login Setup:    Select Option [10] to authorize this PC's key"
echo "   8) No SSH/Console Only:   Select Option [12] for Vultr console guide
   9) Clean Redeploy:        Select Option [16] (wipe app tree, sync local live/)"
echo "--------------------------------------------------------------------------"
echo "   🎯 Active Target Server: $SERVER"
echo "   🔑 Using SSH key: $KEY_PATH"

# Quick check if updates are ready locally
if [ -f "$UPDATES_DIR/slot_engine.py" ]; then
    echo "   ✨ Staged Next-Gen Engine: READY in updates/ ($CURRENT_VERSION)"
fi
echo "=========================================================================="
echo "1) Connect to Interactive SSH Shell"
echo "2) Deploy/Update Bot Files to Server via SCP (Compare & Sync)"
echo "3) Clone/Pull Latest Code directly from GitHub on Server"
echo "4) Prepare/Rebuild Server Python Environment (Venv + Dependencies)"
echo "5) 🚀 Launch Bot in Tmux Session (Auto-fetches latest bot first)"
echo "6) Attach to Running Textual Board (tmux v14bot)"
echo "7) Change / Configure Custom Vultr Server IP"
echo "8) 🛡️ Check Staged Updates & Safe Post-Trade Deploy (Zero Interruption)"
echo "9) 🧪 Run 1-Sample Test Trade (\$1 Verification) on Server"
echo "10) 🔑 Show This PC's SSH Public Key / Server Authorization"
echo "11) 🔑 Install This PC's Key Using the Vultr Root Password"
echo "12) 🖥️  Install This PC's Key Through the Vultr Web Console"
echo "13) 💻 Run Bot Locally on This PC (No Vultr Needed)"
echo "14) 🎛️  Install/Update Board Libraries (single bot venv)"
echo "15) 🖥️  Launch Textual Board over SSH"
echo "16) 🧨 Live Folder Clean Deploy (wipe $APP_DIR, sync local live/)"
echo "17) 🔐 Configure Telegram HTTPS Enrollment on Vultr (trusted IP cert + 5-day renewal)"
echo "=========================================================================="
read -p "Select action [1-17, default: 1]: " ACTION
ACTION=${ACTION:-1}

case "$ACTION" in
    1)
        echo "Connecting to $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
    2)
        echo "Comparing and deploying files to $SERVER:$APP_DIR/..."
        deploy_local_files
        ssh -i "$KEY_PATH" "$SERVER" "ls -la '$APP_DIR' | head -30"
        echo "Deployment complete! Verified version: $(get_remote_version)"
        ;;
    3)
        echo "Cloning/pulling latest repository from GitHub on $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER" bash -s << REMOTE_GIT
            set -e
            apt-get update -qq && apt-get install -y -qq git > /dev/null
            if [ -d "/root/v14-apex-bot/.git" ]; then
                echo "Pulling latest code in /root/v14-apex-bot..."
                cd /root/v14-apex-bot && git pull origin main
            else
                echo "Cloning fresh repository to /root/v14-apex-bot..."
                rm -rf /root/v14-apex-bot
                git clone $REPO_URL /root/v14-apex-bot
            fi
            mkdir -p /root/v14-bot/logs
            KEEP_ROOT_SEL=""
            KEEP_BUNDLE_SEL=""
            KEEP_GOV_CFG=""
            if [ -f /root/v14-bot/strategy_pool/selection.json ]; then
                KEEP_ROOT_SEL=\$(mktemp)
                cp -a /root/v14-bot/strategy_pool/selection.json "\$KEEP_ROOT_SEL"
            fi
            if [ -f /root/v14-bot/live/strategy_pool/selection.json ]; then
                KEEP_BUNDLE_SEL=\$(mktemp)
                cp -a /root/v14-bot/live/strategy_pool/selection.json "\$KEEP_BUNDLE_SEL"
            fi
            if [ -f /root/v14-bot/live/strategy_pool/governor_config.json ]; then
                KEEP_GOV_CFG=\$(mktemp)
                cp -a /root/v14-bot/live/strategy_pool/governor_config.json "\$KEEP_GOV_CFG"
            fi
            for item in VERSION start_bot.py slot_engine.py bot.py for_improvement live strategies strategy_pool pool sim rust scripts requirements-rust.txt; do
                if [ -e "/root/v14-apex-bot/\$item" ]; then
                    tar -C /root/v14-apex-bot --exclude='strategy_pool/selection.json' \
                        --exclude='live/strategy_pool/selection.json' \
                        --exclude='live/strategy_pool/governor_config.json' \
                        -cf - "\$item" | tar -C /root/v14-bot -xf -
                fi
            done
            if [ -n "\$KEEP_ROOT_SEL" ]; then
                mkdir -p /root/v14-bot/strategy_pool
                cp -a "\$KEEP_ROOT_SEL" /root/v14-bot/strategy_pool/selection.json
                rm -f "\$KEEP_ROOT_SEL"
            fi
            if [ -n "\$KEEP_BUNDLE_SEL" ]; then
                mkdir -p /root/v14-bot/live/strategy_pool
                cp -a "\$KEEP_BUNDLE_SEL" /root/v14-bot/live/strategy_pool/selection.json
                rm -f "\$KEEP_BUNDLE_SEL"
            fi
            if [ -n "\$KEEP_GOV_CFG" ]; then
                mkdir -p /root/v14-bot/live/strategy_pool
                cp -a "\$KEEP_GOV_CFG" /root/v14-bot/live/strategy_pool/governor_config.json
                rm -f "\$KEEP_GOV_CFG"
            fi
            chmod +x /root/v14-bot/start_bot.py /root/v14-bot/slot_engine.py /root/v14-bot/bot.py /root/v14-bot/live/start.py /root/v14-bot/live/start_bot.py 2>/dev/null || true
            cd /root/v14-bot
            ./venv/bin/python -m py_compile start_bot.py slot_engine.py bot.py for_improvement/slot_engine.py sim/feature_cache.py sim/replay_market.py live/*.py live/strategies/*.py
            echo "GitHub Sync Complete! Active Server Version: \$(cat /root/v14-bot/VERSION 2>/dev/null || echo 'Unknown')"
REMOTE_GIT
        build_remote_rust_core
        ;;
    4)
        echo "Preparing/Verifying environment on $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER" bash -s << 'REMOTE_SETUP'
            set -e
            echo "[1/4] Checking system packages (python3, pip, venv, tmux, curl, build tools)..."
            apt-get update -qq
            apt-get install -y -qq python3-pip python3-venv tmux curl git build-essential > /dev/null
            
            echo "[2/4] Setting up Python virtual environment (/root/v14-bot/venv)..."
            mkdir -p /root/v14-bot/logs
            if [ ! -d "/root/v14-bot/venv" ]; then
                python3 -m venv /root/v14-bot/venv
            fi
            
            echo "[3/4] Installing/upgrading trading, Board, and Rust build libraries..."
            /root/v14-bot/venv/bin/pip install --upgrade pip -qq
            /root/v14-bot/venv/bin/pip install -qq ccxt pandas numpy python-dotenv websockets wcwidth rich 'textual>=1.0,<9'

            if [ -f /root/v14-bot/requirements-rust.txt ]; then
                /root/v14-bot/venv/bin/pip install -qq -r /root/v14-bot/requirements-rust.txt
            else
                /root/v14-bot/venv/bin/pip install -qq 'maturin>=1.7,<2'
            fi

            echo "[4/4] Ensuring minimal Rust toolchain..."
            export PATH="$HOME/.cargo/bin:$PATH"
            if [ -f "$HOME/.cargo/env" ]; then
                # shellcheck disable=SC1091
                . "$HOME/.cargo/env"
            fi
            if ! command -v cargo >/dev/null 2>&1 || ! command -v rustc >/dev/null 2>&1; then
                curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
                    | sh -s -- -y --profile minimal
                # shellcheck disable=SC1091
                . "$HOME/.cargo/env"
            fi
            
            echo "Environment verification complete!"
            /root/v14-bot/venv/bin/python -c 'import ccxt, pandas, numpy, websockets, dotenv, wcwidth, rich, textual, maturin; print("ALL PYTHON DEPENDENCIES READY OK!")'
            cargo --version; rustc --version
REMOTE_SETUP
        ;;
    5)
        # Always auto-fetch and deploy the latest bot code before launching
        auto_fetch_latest_bot
        restart_remote_bot
        
        echo "Attaching to the Textual Board on $SERVER (Q quits; Ctrl+b d detaches)..."
        ssh -t -i "$KEY_PATH" "$SERVER" "tmux attach -t v14bot"
        ;;
    6)
        echo "Attaching to running Textual Board on $SERVER..."
        ssh -t -i "$KEY_PATH" "$SERVER" "tmux attach -t v14bot || echo 'No active Textual Board session named v14bot found.'"
        ;;
    7)
        read -p "Enter new Vultr Server IP address: " NEW_IP
        if [ -n "$NEW_IP" ]; then
            echo "$NEW_IP" > "$CONFIG_FILE"
            echo "Server IP updated and saved to: $NEW_IP"
            echo "Run ./connect.sh again to use the new server."
        else
            echo "No IP entered. Keeping $SERVER_IP."
        fi
        ;;
    8)
        echo "=========================================================================="
        echo "       🔍 CHECKING STAGED UPDATES & REMOTE POSITION SAFETY STATUS        "
        echo "=========================================================================="
        
        echo "1) Checking remote bot status on $SERVER..."
        # Check active positions from persistent statistics file or tmux output
        ACTIVE_POS=$(ssh -n -i "$KEY_PATH" "$SERVER" "python3 -c \"import json, os; p='/root/v14-bot/bot_statistics.json'; print(json.load(open(p)).get('active_slots_count', 0) if os.path.exists(p) else 0)\" 2>/dev/null || echo '0'")
        REMOTE_STATUS=$(ssh -n -i "$KEY_PATH" "$SERVER" "tmux capture-pane -pt v14engine -S -30 2>/dev/null" || true)
        
        if [ "$ACTIVE_POS" -gt 0 ] || echo "$REMOTE_STATUS" | grep -q "AGGREGATE SHORT"; then
            echo ""
            echo "⚠️ [TRADE IN PROGRESS DETECTED] Remote bot currently holds OPEN POSITIONS (Active Slots: $ACTIVE_POS):"
            echo "$REMOTE_STATUS" | grep -E "Asset|Capital|Risk In Play|BROKER TOTAL|Active Slots" | sed 's/^/   /'
            echo ""
            echo "⛔ SAFETY INTERLOCK: Updating now would orphan active stop/take-profit orders!"
            echo "👉 The Auto-Updater in start_bot.py will automatically apply the update as soon as positions close."
            echo ""
            read -p "Do you want to override and force-deploy anyway? (y/N): " FORCE_DEPLOY
            if [ "$FORCE_DEPLOY" != "y" ] && [ "$FORCE_DEPLOY" != "Y" ]; then
                echo "Update deferred safely to auto-updater. No live trades were affected."
                exit 0
            fi
        else
            echo "✅ SAFE TO UPGRADE: Remote bot is currently FLAT (No active trades)."
        fi
        
        echo "2) Deploying validated slot engine ($CURRENT_VERSION) -> $SERVER:$APP_DIR/..."
        deploy_local_files
        
        echo "3) Restarting headless engine and Textual Board..."
        restart_remote_bot
        echo ""
        echo "🎉 Engine Successfully Deployed & Running Version: $(get_remote_version)!"
        echo "Run option [6] in connect.sh to attach to the Textual Board."
        ;;
    9)
        echo "🚀 Copying test_1usd_trade.py to $SERVER..."
        scp -i "$KEY_PATH" "$DIR/test_1usd_trade.py" "$SERVER:/root/v14-bot/test_1usd_trade.py"
        echo "🧪 Running 1-sample test trade on server..."
        ssh -t -i "$KEY_PATH" "$SERVER" "cd /root/v14-bot && /root/v14-bot/venv/bin/python /root/v14-bot/test_1usd_trade.py"
        ;;
    10)
        resolve_public_key || exit 1
        SSH_PUB_PATH="$PUBLIC_KEY_FILE"
        echo "=========================================================================="
        echo "        🔑 SSH KEY FOR THIS PC — AUTHORIZE IT ON THE VULTR SERVER        "
        echo "=========================================================================="
        echo "Private key: $KEY_PATH"
        echo "Public key : $SSH_PUB_PATH"
        PUB_KEY_TEXT=$(cat "$SSH_PUB_PATH")
        echo ""
        echo "--- Public key (safe to share with the server) ---"
        printf '%s\n' "$PUB_KEY_TEXT"
        echo "--- End public key ---"
        echo ""
        echo "OPTION A — authorize from a PC that already has access:"
        echo "  ssh -i /path/to/working/key root@$SERVER_IP \\"
        echo "    \"mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '$PUB_KEY_TEXT' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys\""
        echo ""
        echo "OPTION B — paste it on the server console:"
        echo "  1. Log into the Vultr web console for $SERVER_IP"
        echo "  2. Run: mkdir -p ~/.ssh && chmod 700 ~/.ssh"
        echo "  3. Run: echo '<public key above>' >> ~/.ssh/authorized_keys"
        echo "  4. Run: chmod 600 ~/.ssh/authorized_keys"
        echo ""
        echo "Then test from this PC with: ./connect.sh  ->  option [1]"
        echo "=========================================================================="
        ;;
    11)
        resolve_public_key || exit 1
        PUB_KEY_TEXT=$(cat "$PUBLIC_KEY_FILE")
        echo "=========================================================================="
        echo "   🔑 INSTALL THIS PC'S KEY VIA ROOT PASSWORD (ONE-TIME BOOTSTRAP)      "
        echo "=========================================================================="
        echo "This uploads the public key below to $SERVER:"
        echo "$(cat "$PUBLIC_KEY_FILE")"
        echo ""
        echo "You will be asked for the Vultr server's root password."
        echo "The password is used only for this login and is not stored."
        echo "After this, ./connect.sh uses the key and never asks again."
        echo "=========================================================================="
        COPIED=0
        if command -v ssh-copy-id >/dev/null 2>&1; then
            if ssh-copy-id -f -i "$PUBLIC_KEY_FILE" "$SERVER"; then
                COPIED=1
            else
                echo "   ⚠️  ssh-copy-id failed; retrying with a direct append..."
            fi
        fi
        if [ "$COPIED" -eq 0 ]; then
            printf '%s\n' "$PUB_KEY_TEXT" | ssh "$SERVER" \
                'mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys'
        fi
        echo ""
        echo "   🔎 Testing key-based login..."
        if ssh -i "$KEY_PATH" -o BatchMode=yes -o ConnectTimeout=8 "$SERVER" 'echo KEY-LOGIN-OK'; then
            echo "   ✅ Key installed. This PC can now connect with ./connect.sh option [1]."
        else
            echo "   ⚠️  Key login still failed. Check the password and try again."
        fi
        echo "=========================================================================="
        ;;
    12)
        resolve_public_key || exit 1
        PUB_KEY_TEXT=$(cat "$PUBLIC_KEY_FILE")
        echo "=========================================================================="
        echo "   🖥️  INSTALL THIS PC'S KEY THROUGH THE VULTR WEB CONSOLE            "
        echo "=========================================================================="
        echo "Use this when you have no working SSH key AND the root password is"
        echo "unknown or password login is disabled. The Vultr console bypasses SSH."
        echo ""
        echo "STEP 1 — On this PC, generate the key (skip if it already exists):"
        echo "   ssh-keygen -t ed25519"
        echo "   Your key is at: $KEY_PATH"
        echo ""
        echo "STEP 2 — Open the Vultr console:"
        echo "   https://my.vultr.com  ->  Products  ->  $SERVER_IP"
        echo "   Click the monitor icon (View Console)."
        echo ""
        echo "STEP 3 — Log in as root at the console prompt."
        echo "   Vultr shows the root password on the server Overview page."
        echo "   If it is unknown, use Settings -> Reset Root Password, then reboot."
        echo ""
        echo "STEP 4 — Paste this single command into the console and press Enter:"
        echo ""
        echo "mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '$PUB_KEY_TEXT' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && echo KEY-INSTALLED"
        echo ""
        echo "   Expected output: KEY-INSTALLED"
        echo ""
        echo "STEP 5 — Back on this PC, test the key:"
        echo "   ./connect.sh  ->  option [1]"
        echo ""
        echo "Public key being installed:"
        printf '%s\n' "$PUB_KEY_TEXT"
        echo ""
        echo "NOTE: Vultr's dashboard 'SSH Keys' page only applies to NEWLY created"
        echo "servers. For an existing server use this console method."
        echo "=========================================================================="
        read -r -p "Press Enter to run the login test now (or Ctrl+C to stop): " _
        echo "   🔎 Testing key-based login..."
        if ssh -i "$KEY_PATH" -o BatchMode=yes -o ConnectTimeout=8 "$SERVER" 'echo KEY-LOGIN-OK'; then
            echo "   ✅ Key works. This PC can now connect with ./connect.sh option [1]."
        else
            echo "   ⚠️  Login still failed. Confirm the STEP 4 output said KEY-INSTALLED."
        fi
        echo "=========================================================================="
        ;;
    13)
        echo "=========================================================================="
        echo "        💻 RUN BOT LOCALLY ON THIS PC (NO VULTR SERVER NEEDED)          "
        echo "=========================================================================="
        cd "$DIR"
        if [ -x "$DIR/venv/bin/python" ]; then
            PYTHON_BIN="$DIR/venv/bin/python"
        elif command -v python3 >/dev/null 2>&1; then
            PYTHON_BIN="$(command -v python3)"
        else
            echo "❌ Python 3 is required. Install it and retry."
            exit 1
        fi
        echo "Python: $PYTHON_BIN"
        "$PYTHON_BIN" - <<'PYCHECK' || { echo "❌ Missing Python packages. Run: $PYTHON_BIN -m pip install pandas numpy ccxt"; echo "   (python-dotenv and websockets are optional)"; exit 1; }
import importlib.util
missing = [m for m in ("pandas", "numpy", "ccxt", "ccxt.pro")
           if importlib.util.find_spec(m) is None]
raise SystemExit(0 if not missing else 1)
PYCHECK
        echo "Starting start_bot.py — choose Paper or Live inside the menu."
        echo "No Vultr server, SSH key, or remote updater is used here."
        echo "=========================================================================="
        exec "$PYTHON_BIN" "$DIR/start_bot.py"
        ;;
    14)
        echo "=========================================================================="
        echo "       🎛️  INSTALL BOARD LIBRARIES IN THE BOT VENV ON $SERVER        "
        echo "=========================================================================="
        echo "Using the single /root/v14-bot/venv runtime; no second environment."
        ssh -t -i "$KEY_PATH" "$SERVER" \
            "cd '$APP_DIR' && ./venv/bin/pip install -qq -r requirements-tui.txt && ./venv/bin/python -c 'import rich, textual; print(\"TEXTUAL BOARD READY\")'"
        echo ""
        echo "Start it with:"
        echo "   ./connect.sh  ->  option [15]"
        echo "=========================================================================="
        ;;
    15)
        echo "=========================================================================="
        echo "       🖥️  LAUNCH TEXTUAL BOARD ON $SERVER                         "
        echo "=========================================================================="
        echo "The Board is read-only and reads /tmp/v14_engine.sock."
        echo "Press Q to quit; Ctrl+C also exits safely. Hotkeys: 1-7 short, L long."
        ssh -t -i "$KEY_PATH" "$SERVER" \
            "tmux attach -t v14bot 2>/dev/null || { mkdir -p '$APP_DIR/logs'; tmux new-session -d -s v14bot -c '$APP_DIR' './venv/bin/python v14_board.py'; sleep 1; tmux attach -t v14bot; }"
        ;;
    16)
        clean_deploy_live
        ;;
    17)
        echo "Configuring trusted HTTPS enrollment on $SERVER..."
        ssh -i "$KEY_PATH" -o BatchMode=yes "$SERVER" \
            "bash -s -- '$SERVER_IP'" < "$DIR/scripts/setup_telegram_https.sh"
        echo "Checking the public HTTPS setup page..."
        ssh -i "$KEY_PATH" -o BatchMode=yes "$SERVER" \
            "curl -fsS --max-time 10 https://$SERVER_IP/setup >/dev/null && echo 'HTTPS page reachable with trusted TLS.'"
        ;;
    *)
        echo "Invalid selection. Connecting to SSH shell..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
esac
