#!/usr/bin/env bash
set -euo pipefail

PUBLIC_IP="${1:-}"
if [[ $EUID -ne 0 ]]; then
    echo "Run this setup on Vultr as root." >&2
    exit 1
fi
if [[ ! $PUBLIC_IP =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Usage: setup_telegram_https.sh <Vultr IPv4>" >&2
    exit 1
fi
ACTUAL_IP=$(curl -4 -fsS --max-time 8 https://api.ipify.org)
if [[ $ACTUAL_IP != "$PUBLIC_IP" ]]; then
    echo "The requested address does not match this server's public IPv4." >&2
    exit 1
fi

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx snapd curl >/dev/null
if ! command -v snap >/dev/null 2>&1; then
    echo "Snap installation is unavailable; cannot install current Certbot." >&2
    exit 1
fi
snap install core >/dev/null 2>&1 || true
snap install --classic certbot >/dev/null 2>&1 || snap refresh certbot >/dev/null
CERTBOT=/snap/bin/certbot
CERTBOT_VERSION=$($CERTBOT --version | awk '{print $2}')
if [[ $(printf '%s\n' 5.4 "$CERTBOT_VERSION" | sort -V | head -1) != 5.4 ]]; then
    echo "Certbot 5.4+ is required for IP certificates; installed: $CERTBOT_VERSION" >&2
    exit 1
fi

install -d -m 755 /var/www/certbot/.well-known/acme-challenge
cat > /etc/nginx/sites-available/follower-enrollment <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $PUBLIC_IP;
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/certbot;
        default_type text/plain;
        try_files \$uri =404;
    }
    location / { return 301 https://\$host\$request_uri; }
}
EOF
ln -sfn /etc/nginx/sites-available/follower-enrollment /etc/nginx/sites-enabled/follower-enrollment
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx
systemctl reload nginx
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q 'Status: active'; then
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
fi

CERT_DIR="/etc/letsencrypt/live/$PUBLIC_IP"
if [[ ! -s "$CERT_DIR/fullchain.pem" || ! -s "$CERT_DIR/privkey.pem" ]]; then
    "$CERTBOT" certonly --non-interactive --agree-tos \
        --register-unsafely-without-email --preferred-profile shortlived \
        --webroot --webroot-path /var/www/certbot --ip-address "$PUBLIC_IP"
fi

cat > /etc/nginx/sites-available/follower-enrollment <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $PUBLIC_IP;
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/certbot;
        default_type text/plain;
        try_files \$uri =404;
    }
    location / { return 301 https://\$host\$request_uri; }
}
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name $PUBLIC_IP;
    ssl_certificate $CERT_DIR/fullchain.pem;
    ssl_certificate_key $CERT_DIR/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    location / {
        proxy_pass http://127.0.0.1:8443;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    }
}
EOF
nginx -t
systemctl reload nginx

install -d -m 700 /root/v14-bot/secrets /root/v14-bot/state
if [[ ! -e /root/v14-bot/secrets/follower_vault.key ]]; then
    (umask 077; head -c 32 /dev/urandom > /root/v14-bot/secrets/follower_vault.key)
fi
chmod 600 /root/v14-bot/secrets/follower_vault.key
python3 - "$PUBLIC_IP" <<'PY'
import sys
from pathlib import Path
ip = sys.argv[1]
path = Path('/root/v14-bot/.env')
lines = path.read_text().splitlines() if path.exists() else []
values = {
    'FOLLOWER_SETUP_ORIGIN': f'https://{ip}',
    'FOLLOWER_TLS_CERT': f'/etc/letsencrypt/live/{ip}/fullchain.pem',
    'FOLLOWER_TLS_KEY': f'/etc/letsencrypt/live/{ip}/privkey.pem',
    'FOLLOWER_SETUP_BIND': '127.0.0.1',
    'FOLLOWER_SETUP_PORT': '8443',
    'FOLLOWER_TLS_TERMINATED': '1',
    'FOLLOWER_VAULT_KEY_FILE': '/root/v14-bot/secrets/follower_vault.key',
    'FOLLOWER_VAULT_FILE': '/root/v14-bot/state/follower_credentials.enc.json',
    'FOLLOWER_ENROLLMENT_TOKEN_FILE': '/root/v14-bot/state/follower_enrollment_tokens.json',
    'FOLLOWER_PORTAL_TOKEN_FILE': '/root/v14-bot/state/follower_portal_tokens.json',
    'TELEGRAM_MAX_COPIER_SLOTS': '5',
}
for key, value in values.items():
    lines = [line for line in lines if not line.startswith(key + '=')]
    lines.append(f'{key}={value}')
path.write_text('\n'.join(lines).rstrip() + '\n')
path.chmod(0o600)
PY

cat > /usr/local/sbin/follower-cert-deploy <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
systemctl reload nginx
python3 - <<'PY'
import os, signal
from pathlib import Path
wanted = Path('/root/v14-bot/live/slot_engine.py')
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():
        continue
    try:
        args = [x.decode(errors='ignore') for x in (proc/'cmdline').read_bytes().split(b'\0') if x]
        if len(args) >= 2 and Path(args[-1]) == wanted:
            os.kill(int(proc.name), signal.SIGTERM)
            break
    except (OSError, ProcessLookupError):
        continue
PY
EOF
chmod 750 /usr/local/sbin/follower-cert-deploy
cat > /etc/systemd/system/follower-cert-renew.service <<'EOF'
[Unit]
Description=Renew the Vultr HTTPS IP certificate and reload services
Wants=network-online.target
After=network-online.target nginx.service

[Service]
Type=oneshot
TimeoutStartSec=15min
ExecStart=/snap/bin/certbot renew --force-renewal --cert-name $PUBLIC_IP --quiet --deploy-hook /usr/local/sbin/follower-cert-deploy
EOF
cat > /etc/systemd/system/follower-cert-renew.timer <<'EOF'
[Unit]
Description=Renew the Vultr HTTPS IP certificate every five days

[Timer]
OnBootSec=12h
OnUnitActiveSec=5d
Persistent=true
AccuracySec=15m
Unit=follower-cert-renew.service

[Install]
WantedBy=timers.target
EOF
systemctl disable --now snap.certbot.renew.timer >/dev/null 2>&1 || true
systemctl daemon-reload
systemctl enable --now follower-cert-renew.timer

ENGINE_PID=$(pgrep -f '^/root/v14-bot/venv/bin/python /root/v14-bot/live/slot_engine.py$' | head -1 || true)
if [[ -n $ENGINE_PID ]]; then
    kill -TERM "$ENGINE_PID"
fi

READY=0
for _ in $(seq 1 30); do
    if curl -fsS --max-time 3 "https://$PUBLIC_IP/setup" >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 2
done
if [[ $READY -ne 1 ]]; then
    echo "HTTPS is configured, but the enrollment app did not become reachable." >&2
    exit 1
fi

echo "Trusted HTTPS enrollment is configured at https://$PUBLIC_IP/setup."
echo "Certificate renewal is scheduled every five days."
if ! grep -q '^FOLLOWER_MIN_MARGIN_USDT=[1-9]' /root/v14-bot/.env; then
    echo "Credential storage remains fail-closed: set a positive FOLLOWER_MIN_MARGIN_USDT first."
fi
