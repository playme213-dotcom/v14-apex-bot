#!/usr/bin/env bash
# Tunnel this PC's local GNOME RDP session through the Vultr host.
# Run on the laptop/device you are connecting FROM, not on the desktop.
set -euo pipefail

SERVER_IP="${SERVER_IP:-45.76.202.148}"
SERVER_USER="${SERVER_USER:-root}"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/id_rsa_key}"
LOCAL_PORT="${LOCAL_PORT:-13389}"
REMOTE_PORT="${REMOTE_PORT:-33890}"

if [ ! -f "$SSH_KEY" ]; then
  echo "SSH key not found: $SSH_KEY"
  echo "Copy the Vultr private key to this device or set SSH_KEY=/path/to/key."
  exit 1
fi

echo "Opening tunnel on 127.0.0.1:${LOCAL_PORT} -> ${SERVER_IP}:${REMOTE_PORT}"
echo "Keep this window open, then connect your RDP client to 127.0.0.1:${LOCAL_PORT}."
echo "RDP username: local-ai (password is stored on the desktop)."
exec ssh -N -T -i "$SSH_KEY" \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
  -L "127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}" \
  "${SERVER_USER}@${SERVER_IP}"
