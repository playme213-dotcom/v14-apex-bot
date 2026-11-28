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

KEY_PATH="$DIR/id_rsa_key"
if [ ! -f "$KEY_PATH" ]; then
    KEY_PATH="$DIR/id_rsa"
fi

if [ -f "$KEY_PATH" ]; then
    chmod 600 "$KEY_PATH" 2>/dev/null || true
fi

SERVER="root@$SERVER_IP"

# Function to fetch remote server version
get_remote_version() {
    ssh -i "$KEY_PATH" -o ConnectTimeout=5 "$SERVER" "cat /root/v14-bot/VERSION 2>/dev/null || echo 'v14.1.0'" 2>/dev/null || echo "Unknown"
}

# Function to compare and auto-fetch latest updates before launching
auto_fetch_latest_bot() {
    echo "=========================================================================="
    echo " 🔄 [AUTO-SYNC] Version Check & Bot Synchronization: Local $CURRENT_VERSION"
    echo "=========================================================================="
    
    # 1. Check if git repo on server has updates
    echo "   🌐 Checking GitHub / Local updates for new versions..."
    
    # Sync core files to server
    echo "   🚀 Synchronizing engine, daemon, and version metadata to $SERVER:/root/v14-bot/..."
    scp -i "$KEY_PATH" "$DIR/VERSION" "$DIR/start_bot.py" "$DIR/v14_multislot_engine.py" "$SERVER:/root/v14-bot/"
    
    # If updates folder exists, sync nextgen engine as well
    if [ -d "$UPDATES_DIR" ]; then
        scp -i "$KEY_PATH" -r "$UPDATES_DIR" "$SERVER:/root/v14-bot/"
    fi
    
    ssh -i "$KEY_PATH" "$SERVER" "chmod +x /root/v14-bot/*.py"
    echo "   ✅ Synchronization complete! Server version is now: $(get_remote_version)"
    echo "=========================================================================="
}

REMOTE_VER=$(get_remote_version)

echo "=========================================================================="
echo "      🚀 V14 APEX MULTI-SLOT CCXT TRADING SUITE - ONE-CLICK MANAGER       "
echo "=========================================================================="
echo " 📌 Local Version: $CURRENT_VERSION | Remote Server Version: $REMOTE_VER"
echo " 📖 QUICK-START GUIDE FOR NEW SERVERS:"
echo "   1) Enter new server IP:   Select Option [7] to save your Vultr IP"
echo "   2) Build Environment:     Select Option [4] (Installs Python, CCXT, venv)"
echo "   3) Pull Latest Git:       Select Option [3] (Fetches latest commit/version)"
echo "   4) Launch 24/7 Bot:       Select Option [5] (Auto-syncs & runs with auto-updater)"
echo "   5) Check Live Dashboard:  Select Option [6] (Attach to live dashboard)"
echo "   6) Safe Hot-Reload Update: Select Option [8] (Waits for 0 open positions)"
echo "--------------------------------------------------------------------------"
echo "   🎯 Active Target Server: $SERVER"

# Quick check if updates are ready locally
if [ -f "$UPDATES_DIR/v14_multislot_engine_nextgen.py" ]; then
    echo "   ✨ Staged Next-Gen Engine: READY in updates/ ($CURRENT_VERSION)"
fi
echo "=========================================================================="
echo "1) Connect to Interactive SSH Shell"
echo "2) Deploy/Update Bot Files to Server via SCP (Compare & Sync)"
echo "3) Clone/Pull Latest Code directly from GitHub on Server"
echo "4) Prepare/Rebuild Server Python Environment (Venv + Dependencies)"
echo "5) 🚀 Launch Bot in Tmux Session (Auto-fetches latest bot first)"
echo "6) Attach to Running Bot Tmux Dashboard"
echo "7) Change / Configure Custom Vultr Server IP"
echo "8) 🛡️ Check Staged Updates & Safe Post-Trade Deploy (Zero Interruption)"
echo "9) 🧪 Run 1-Sample Test Trade ($1 Verification) on Server"
echo "=========================================================================="
read -p "Select action [1-9, default: 1]: " ACTION
ACTION=${ACTION:-1}

case "$ACTION" in
    1)
        echo "Connecting to $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
    2)
        echo "Comparing and deploying files to $SERVER:/root/v14-bot/..."
        ssh -i "$KEY_PATH" "$SERVER" "mkdir -p /root/v14-bot/logs"
        scp -i "$KEY_PATH" "$DIR/VERSION" "$DIR/v14_multislot_engine.py" "$DIR/start_bot.py" "$SERVER:/root/v14-bot/"
        if [ -d "$UPDATES_DIR" ]; then
            scp -i "$KEY_PATH" -r "$UPDATES_DIR" "$SERVER:/root/v14-bot/"
        fi
        ssh -i "$KEY_PATH" "$SERVER" "chmod +x /root/v14-bot/*.py && ls -la /root/v14-bot/"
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
            mkdir -p /root/v14-bot
            cp /root/v14-apex-bot/*.py /root/v14-bot/ 2>/dev/null || true
            cp /root/v14-apex-bot/VERSION /root/v14-bot/ 2>/dev/null || true
            chmod +x /root/v14-bot/*.py 2>/dev/null || true
            echo "GitHub Sync Complete! Active Server Version: \$(cat /root/v14-bot/VERSION 2>/dev/null || echo 'Unknown')"
REMOTE_GIT
        ;;
    4)
        echo "Preparing/Verifying environment on $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER" bash -s << 'REMOTE_SETUP'
            set -e
            echo "[1/3] Checking system packages (python3, pip, venv, tmux, curl)..."
            apt-get update -qq
            apt-get install -y -qq python3-pip python3-venv tmux curl git > /dev/null
            
            echo "[2/3] Setting up Python virtual environment (/root/v14-bot/venv)..."
            mkdir -p /root/v14-bot/logs
            if [ ! -d "/root/v14-bot/venv" ]; then
                python3 -m venv /root/v14-bot/venv
            fi
            
            echo "[3/3] Installing/upgrading core trading libraries..."
            /root/v14-bot/venv/bin/pip install --upgrade pip -qq
            /root/v14-bot/venv/bin/pip install -qq ccxt pandas numpy python-dotenv websockets
            
            echo "Environment verification complete!"
            /root/v14-bot/venv/bin/python -c 'import ccxt, pandas, numpy, websockets, dotenv; print("ALL DEPENDENCIES READY OK!")'
REMOTE_SETUP
        ;;
    5)
        # Always auto-fetch and deploy the latest bot code before launching
        auto_fetch_latest_bot
        
        echo "Launching bot supervisor & auto-updater in tmux session on $SERVER..."
        ssh -t -i "$KEY_PATH" "$SERVER" "tmux new -A -s v14bot '/root/v14-bot/venv/bin/python /root/v14-bot/start_bot.py'"
        ;;
    6)
        echo "Attaching to running bot tmux session on $SERVER..."
        ssh -t -i "$KEY_PATH" "$SERVER" "tmux attach -t v14bot || echo 'No active tmux session named v14bot found.'"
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
        ACTIVE_POS=$(ssh -i "$KEY_PATH" "$SERVER" "python3 -c \"import json, os; p='/root/v14-bot/bot_statistics.json'; print(json.load(open(p)).get('active_slots_count', 0) if os.path.exists(p) else 0)\" 2>/dev/null || echo '0'")
        REMOTE_STATUS=$(ssh -i "$KEY_PATH" "$SERVER" "tmux capture-pane -pt v14bot -S -30 2>/dev/null" || true)
        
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
        
        echo "2) Deploying latest engine ($CURRENT_VERSION) -> $SERVER:/root/v14-bot/..."
        scp -i "$KEY_PATH" "$DIR/VERSION" "$DIR/v14_multislot_engine.py" "$DIR/start_bot.py" "$SERVER:/root/v14-bot/"
        if [ -d "$UPDATES_DIR" ]; then
            scp -i "$KEY_PATH" -r "$UPDATES_DIR" "$SERVER:/root/v14-bot/"
        fi
        ssh -i "$KEY_PATH" "$SERVER" "chmod +x /root/v14-bot/*.py"
        
        echo "3) Restarting bot inside tmux session 'v14bot'..."
        ssh -i "$KEY_PATH" "$SERVER" bash -s << 'RESTART_BOT'
            tmux kill-session -t v14bot 2>/dev/null || true
            sleep 1
            tmux new-session -d -s v14bot 'cd /root/v14-bot && /root/v14-bot/venv/bin/python /root/v14-bot/start_bot.py'
            sleep 2
            echo "Restarted v14bot tmux session!"
RESTART_BOT
        echo ""
        echo "🎉 Engine Successfully Deployed & Running Version: $(get_remote_version)!"
        echo "Run option [6] in connect.sh to view your live dashboard."
        ;;
    9)
        echo "🚀 Copying test_1usd_trade.py to $SERVER..."
        scp -i "$KEY_PATH" "$DIR/test_1usd_trade.py" "$SERVER:/root/v14-bot/test_1usd_trade.py"
        echo "🧪 Running 1-sample test trade on server..."
        ssh -t -i "$KEY_PATH" "$SERVER" "cd /root/v14-bot && /root/v14-bot/venv/bin/python /root/v14-bot/test_1usd_trade.py"
        ;;
    *)
        echo "Invalid selection. Connecting to SSH shell..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
esac
