#!/usr/bin/env bash
set -euo pipefail
umask 022

case "${1:-}" in -h|--help) echo 'Usage: sudo bash deploy/install.sh [--revision COMMIT] [ALLOWED_IPV4]'; exit 0 ;; esac
[[ $EUID -eq 0 ]] || { echo 'Run with sudo on Ubuntu with systemd' >&2; exit 1; }

revision=
client_ip=
while (($#)); do
  case "$1" in
    --revision) revision=${2:?Missing commit}; shift ;;
    -*) echo "Unknown option: $1" >&2; exit 2 ;;
    *) [[ -z "$client_ip" ]] || { echo 'Specify at most one allowed IPv4 address' >&2; exit 2; }; client_ip=$1 ;;
  esac
  shift
done
client_ip=${client_ip:-127.0.0.1}
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
source_dir=$(dirname -- "$script_dir")
app_dir=/opt/finboard
config_dir=/etc/finboard
state_dir=/var/lib/finboard
vhost=/etc/nginx/sites-available/codex-homepage
site=/etc/nginx/sites-enabled/codex-homepage
default_site=/etc/nginx/sites-enabled/default

missing=()
for package in git python3 python3-venv nginx sqlite3 curl poppler-utils; do
  if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -qx 'install ok installed'; then missing+=("$package"); fi
done
if ((${#missing[@]})); then
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
fi
python3 -c 'from ipaddress import IPv4Address; import sys; assert sys.version_info >= (3, 11); IPv4Address(sys.argv[1])' "$client_ip"

if [[ "$source_dir" != "$app_dir" ]]; then
  repo=(git -c "safe.directory=$source_dir" -C "$source_dir")
  revision=$("${repo[@]}" rev-parse --verify "${revision:-HEAD}^{commit}")
  install -d -m 0755 "$app_dir"
  stage=$(mktemp -d /opt/finboard-release.XXXXXX)
  trap 'rm -rf -- "$stage"' EXIT
  "${repo[@]}" archive "$revision" | tar --no-same-owner -x -C "$stage"
  cp -a "$stage"/. "$app_dir"/
  rm -rf -- "$stage"
  trap - EXIT
else
  [[ -z "$revision" ]] || { echo '--revision requires running from a Git checkout outside /opt/finboard' >&2; exit 2; }
fi
cd "$app_dir"
chmod 0755 api static
[[ -x venv/bin/python ]] || python3 -m venv venv
./venv/bin/python -m pip install -r requirements.txt
getent passwd finboard >/dev/null || useradd --system --user-group --home-dir "$state_dir" --shell /usr/sbin/nologin finboard
install -d -o root -g root -m 0750 "$config_dir"
install -d -o finboard -g finboard -m 0750 "$state_dir"
if [[ ! -e "$config_dir/finboard.env" ]]; then
  (umask 077; cat > "$config_dir/finboard.env" <<'ENV'
FINBOARD_DB=/var/lib/finboard/board.sqlite
# XOOMAR_API_KEY=replace-with-private-key
# FINBOARD_AI_BASE_URL=https://your-provider.example/v1
# FINBOARD_AI_MODEL=your-model
# FINBOARD_AI_API_KEY=replace-with-private-key
ENV
  )
fi
for db in "$state_dir"/board.sqlite{,-wal,-shm}; do
  if [[ -f "$db" ]]; then chown finboard:finboard "$db"; chmod 0640 "$db"; fi
done
if [[ -f "$state_dir/admin.key" ]]; then chown finboard:finboard "$state_dir/admin.key"; chmod 0600 "$state_dir/admin.key"; fi
runuser -u finboard -- ./venv/bin/python -c 'from api.store import init; init()'
if [[ ! -e "$config_dir/allowed.conf" ]]; then
  printf 'allow 127.0.0.1;\nallow ::1;\nallow %s;\ndeny all;\n' "$client_ip" > "$config_dir/allowed.conf"
fi

nginx_backup=$(mktemp -d)
new_vhost=false; patched_vhost=false; new_site=false; removed_default=false; keep_nginx=false
default_target=
cleanup() {
  if ! $keep_nginx; then
    if $new_site; then unlink "$site"; fi
    if $new_vhost; then rm -f -- "$vhost"; fi
    if $patched_vhost; then install -m 0644 "$nginx_backup/vhost" "$vhost"; fi
    if $removed_default; then ln -s "$default_target" "$default_site"; fi
    for conf in nginx.conf heatmap-widget.conf; do
      if [[ -f "$nginx_backup/$conf" ]]; then install -m 0644 "$nginx_backup/$conf" "$config_dir/$conf"; else rm -f -- "$config_dir/$conf"; fi
    done
    nginx -t >/dev/null 2>&1 && systemctl reload nginx || true
  fi
  rm -rf -- "$nginx_backup"
}
for conf in nginx.conf heatmap-widget.conf; do if [[ -f "$config_dir/$conf" ]]; then cp -- "$config_dir/$conf" "$nginx_backup/"; fi; done
trap cleanup EXIT
install -m 0644 deploy/heatmap-widget.conf "$config_dir/heatmap-widget.conf"
install -m 0644 deploy/nginx.conf "$config_dir/nginx.conf"
if [[ ! -e "$vhost" ]]; then
  install -m 0644 "$script_dir/nginx-root.conf" "$vhost"
  new_vhost=true
elif ! grep -Fq '/etc/finboard/nginx.conf' "$vhost"; then
  grep -q '^    location / {$' "$vhost" || { echo "Add the Finboard include to $vhost" >&2; exit 1; }
  cp -- "$vhost" "$nginx_backup/vhost"
  patched_vhost=true
  sed -i '/^    location \/ {$/i\    include /etc/finboard/nginx.conf;\n' "$vhost"
fi
if [[ ! -e "$site" && ! -L "$site" ]]; then
  ln -s "$vhost" "$site"; new_site=true
  if [[ -L "$default_site" && $(readlink -f "$default_site") == /etc/nginx/sites-available/default ]]; then
    default_target=$(readlink "$default_site"); unlink "$default_site"; removed_default=true
  fi
fi
nginx -t
for unit in deploy/*.service deploy/*.timer; do install -m 0644 "$unit" /etc/systemd/system/; done
systemctl daemon-reload
systemctl enable finboard.service finboard-collect.timer finboard-analyse.timer finboard-prune.timer finboard-source-audit.timer
systemctl restart finboard.service
systemctl start finboard-collect.timer finboard-analyse.timer finboard-prune.timer finboard-source-audit.timer
systemctl start nginx
systemctl reload nginx
curl --retry 5 --retry-delay 1 --retry-connrefused --max-time 5 -fsS http://127.0.0.1:18789/api/health
printf '\n'
keep_nginx=true
