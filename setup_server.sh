#!/bin/bash
# ─────────────────────────────────────────────────────────
#  TauntLive Scheduler — Hetzner VPS Setup Script
#  Run once on a fresh Ubuntu 22.04 server as root
#  Usage: bash setup_server.sh
# ─────────────────────────────────────────────────────────

set -e

echo ""
echo "  ── TauntLive Scheduler Setup ──"
echo ""

# ── 1. System updates & dependencies ──
apt-get update -qq
apt-get install -y python3 python3-pip python3-venv ffmpeg nginx git curl ufw

echo "✓ System packages installed"

# ── 2. Create app user ──
if ! id "taunt" &>/dev/null; then
    useradd -m -s /bin/bash taunt
    echo "✓ User 'taunt' created"
fi

# ── 3. Copy app files ──
mkdir -p /home/taunt/scheduler
cp -r . /home/taunt/scheduler/
chown -R taunt:taunt /home/taunt/scheduler

# ── 4. Python venv + dependencies ──
cd /home/taunt/scheduler
python3 -m venv venv
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt

echo "✓ Python dependencies installed"

# ── 5. Environment file ──
if [ ! -f /home/taunt/scheduler/.env ]; then
    cat > /home/taunt/scheduler/.env << 'EOF'
SUPABASE_URL=https://qdntpgfmpejmyjsiargp.supabase.co
SUPABASE_SERVICE_KEY=PASTE_YOUR_SERVICE_ROLE_KEY_HERE
EOF
    echo "✓ .env file created — EDIT IT: nano /home/taunt/scheduler/.env"
fi
chown taunt:taunt /home/taunt/scheduler/.env
chmod 600 /home/taunt/scheduler/.env

# ── 6. Systemd service ──
cat > /etc/systemd/system/taunt-scheduler.service << 'EOF'
[Unit]
Description=TauntLive Stream Scheduler
After=network.target

[Service]
User=taunt
WorkingDirectory=/home/taunt/scheduler
EnvironmentFile=/home/taunt/scheduler/.env
ExecStart=/home/taunt/scheduler/venv/bin/python app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable taunt-scheduler
systemctl start taunt-scheduler

echo "✓ Systemd service created and started"

# ── 7. Nginx reverse proxy ──
SERVER_IP=$(curl -s ifconfig.me)

cat > /etc/nginx/sites-available/taunt-scheduler << EOF
server {
    listen 80;
    server_name ${SERVER_IP} _;

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection 'upgrade';
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_cache_bypass \$http_upgrade;

        # Required for SSE (log streaming)
        proxy_buffering off;
        proxy_read_timeout 86400;
    }
}
EOF

ln -sf /etc/nginx/sites-available/taunt-scheduler /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx

echo "✓ Nginx configured"

# ── 8. Firewall ──
ufw allow OpenSSH
ufw allow 'Nginx Full'
ufw --force enable

echo "✓ Firewall configured"

# ── DONE ──
echo ""
echo "  ✅ Setup complete!"
echo ""
echo "  Scheduler dashboard: http://${SERVER_IP}"
echo ""
echo "  ⚠️  Next step: add your Supabase service role key"
echo "  Run: nano /home/taunt/scheduler/.env"
echo "  Then: systemctl restart taunt-scheduler"
echo ""
