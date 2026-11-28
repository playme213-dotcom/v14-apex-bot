#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="$DIR/.server_config"
DEFAULT_IP="45.76.202.148"
REPO_URL="https://github.com/playme213-dotcom/v14-apex-bot.git"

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

echo "=========================================================================="
echo "      🚀 V14 APEX MULTI-SLOT CCXT TRADING SUITE - ONE-CLICK MANAGER       "
echo "=========================================================================="
echo " 📖 QUICK-START GUIDE FOR NEW SERVERS:"
echo "   1) Enter new server IP:   Select Option [7] to save your Vultr IP"
echo "   2) Build Environment:     Select Option [4] (Installs Python, CCXT, venv)"
echo "   3) Pull Latest Bot:       Select Option [3] (Clones code from GitHub)"
echo "   4) Launch 24/7 Bot:       Select Option [5] (Runs in tmux background)"
echo "   5) Check Live Dashboard:  Select Option [6] (Attach to live dashboard)"
echo "--------------------------------------------------------------------------"
echo "   🎯 Active Target Server: $SERVER"
echo "=========================================================================="
echo "1) Connect to Interactive SSH Shell"
echo "2) Deploy/Update Bot Files to Server via SCP"
echo "3) Clone/Pull Latest Code directly from GitHub on Server"
echo "4) Prepare/Rebuild Server Python Environment (Venv + Dependencies)"
echo "5) Launch Bot in Tmux Session (Connect & Run)"
echo "6) Attach to Running Bot Tmux Dashboard"
echo "7) Change / Configure Custom Vultr Server IP"
echo "=========================================================================="
read -p "Select action [1-7, default: 1]: " ACTION
ACTION=${ACTION:-1}

case "$ACTION" in
    1)
        echo "Connecting to $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
    2)
        echo "Deploying latest local files to $SERVER:/root/v14-bot/..."
        ssh -i "$KEY_PATH" "$SERVER" "mkdir -p /root/v14-bot/logs"
        scp -i "$KEY_PATH" "$DIR/v14_multislot_engine.py" "$DIR/start_bot.py" "$SERVER:/root/v14-bot/"
        ssh -i "$KEY_PATH" "$SERVER" "chmod +x /root/v14-bot/*.py && ls -la /root/v14-bot/"
        echo "Deployment complete!"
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
            chmod +x /root/v14-bot/*.py 2>/dev/null || true
            echo "GitHub Sync Complete! Files installed in /root/v14-bot/ and /root/v14-apex-bot/"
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
        echo "Launching bot in tmux session on $SERVER..."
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
    *)
        echo "Invalid selection. Connecting to SSH shell..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
esac
