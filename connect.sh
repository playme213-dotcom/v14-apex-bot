#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEY_PATH="$DIR/id_rsa_key"
SERVER="root@45.76.202.148"

if [ ! -f "$KEY_PATH" ]; then
    echo "Error: Private key not found at $KEY_PATH"
    exit 1
fi
chmod 600 "$KEY_PATH"

echo "================================================================="
echo "   VULTR TRADING SERVER MANAGEMENT (45.76.202.148)               "
echo "================================================================="
echo "1) Connect to Interactive SSH Shell"
echo "2) Deploy/Update Bot Files to Server"
echo "3) Prepare/Rebuild Server Python Environment (Venv + Dependencies)"
echo "4) Launch Bot in Tmux Session (Connect & Run)"
echo "5) Attach to Running Bot Tmux Dashboard"
echo "================================================================="
read -p "Select action [1-5, default: 1]: " ACTION
ACTION=${ACTION:-1}

case "$ACTION" in
    1)
        echo "Connecting to $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
    2)
        echo "Deploying latest bot files to $SERVER:/root/v14-bot/..."
        scp -i "$KEY_PATH" "$DIR/v14_multislot_engine.py" "$DIR/start_bot.py" "$SERVER:/root/v14-bot/"
        ssh -i "$KEY_PATH" "$SERVER" "chmod +x /root/v14-bot/*.py && ls -la /root/v14-bot/"
        echo "Deployment complete!"
        ;;
    3)
        echo "Preparing/Verifying environment on $SERVER..."
        ssh -i "$KEY_PATH" "$SERVER" bash -s << 'REMOTE_SETUP'
            set -e
            echo "[1/3] Checking system packages (python3, pip, venv, tmux)..."
            apt-get update -qq
            apt-get install -y -qq python3-pip python3-venv tmux curl > /dev/null
            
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
    4)
        echo "Launching bot in tmux session on $SERVER..."
        ssh -t -i "$KEY_PATH" "$SERVER" "tmux new -A -s v14bot '/root/v14-bot/venv/bin/python /root/v14-bot/start_bot.py'"
        ;;
    5)
        echo "Attaching to running bot tmux session on $SERVER..."
        ssh -t -i "$KEY_PATH" "$SERVER" "tmux attach -t v14bot || echo 'No active tmux session named v14bot found.'"
        ;;
    *)
        echo "Invalid selection. Connecting to SSH shell..."
        ssh -i "$KEY_PATH" "$SERVER"
        ;;
esac
