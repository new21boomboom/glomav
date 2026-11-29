#!/usr/bin/env bash
set -euo pipefail
cd /opt/finboard
chmod 0755 api static
client_ip=${1:?Expected the private IP of the allowed workstation}
./venv/bin/python -c 'from ipaddress import IPv4Address; import sys; IPv4Address(sys.argv[1])' "$client_ip"
getent passwd finboard >/dev/null || useradd --system --home-dir /var/lib/finboard --shell /usr/sbin/nologin finboard
install -d -m 0750 /etc/finboard
install -d -o finboard -g finboard -m 0750 /var/lib/finboard
if [ ! -e /etc/finboard/finboard.env ]; then
  umask 077
  cat > /etc/finboard/finboard.env <<'EOF'
FINBOARD_DB=/var/lib/finboard/board.sqlite
# FINBOARD_AI_BASE_URL=https://your-provider.example/v1
# FINBOARD_AI_MODEL=your-model
# FINBOARD_AI_API_KEY=your-key
# APCA_API_KEY_ID=your-key-id
# APCA_API_SECRET_KEY=your-secret-key
EOF
fi
for db in /var/lib/finboard/board.sqlite{,-wal,-shm}; do
  if [[ -f "$db" ]]; then chown finboard:finboard "$db"; chmod 0640 "$db"; fi
done
runuser -u finboard -- ./venv/bin/python -c 'from api.store import init; init()'
if [[ ! -e /etc/finboard/allowed.conf ]]; then
  printf 'allow 127.0.0.1;\nallow ::1;\nallow %s;\ndeny all;\n' "$client_ip" > /etc/finboard/allowed.conf
fi
for unit in deploy/*.service deploy/*.timer; do install -m 0644 "$unit" /etc/systemd/system/; done
install -m 0644 deploy/heatmap-widget.conf /etc/finboard/heatmap-widget.conf
install -m 0644 deploy/nginx.conf /etc/finboard/nginx.conf
vhost=/etc/nginx/sites-available/codex-homepage
if ! grep -Fq '/etc/finboard/nginx.conf' "$vhost"; then
  cp -pn "$vhost" /etc/finboard/codex-homepage.before-finboard
  sed -i '/^    location \/ {$/i\    include /etc/finboard/nginx.conf;\n' "$vhost"
fi
if ! nginx -t; then
  cp /etc/finboard/codex-homepage.before-finboard "$vhost"
  exit 1
fi
systemctl daemon-reload
systemctl enable finboard.service finboard-collect.timer finboard-analyse.timer
systemctl restart finboard.service
systemctl start finboard-collect.timer finboard-analyse.timer
systemctl reload nginx
