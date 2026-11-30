#!/usr/bin/env bash
set -euo pipefail
umask 077
usage() { echo 'Usage: sudo bash deploy/backup.sh DEPLOYED_COMMIT [--no-tunnel]'; }
die() { echo "backup: $*" >&2; exit 1; }
case "${1:-}" in -h|--help) usage; exit 0 ;; esac
[[ $EUID -eq 0 ]] || die 'Run as root'
commit=${1:-}
[[ "$commit" =~ ^[0-9a-f]{40}$ ]] || { usage >&2; die 'Supply the 40-character GitHub commit currently deployed'; }
shift
include_tunnel=true
while (($#)); do
  case "$1" in
    --no-tunnel) include_tunnel=false ;;
    *) die "Unknown option: $1" ;;
  esac
  shift
done
for cmd in sqlite3 gpg tar sha256sum; do command -v "$cmd" >/dev/null || die "Missing command: $cmd"; done
[[ -s /var/lib/finboard/board.sqlite ]] || die 'Database not found'
for path in /etc/finboard/finboard.env /etc/finboard/allowed.conf /etc/nginx/sites-available/codex-homepage; do [[ -f "$path" ]] || die "Required configuration missing: $path"; done
temp=$(mktemp -d /root/finboard-backup.XXXXXX)
trap 'rm -rf -- "$temp"' EXIT
stage=$temp/files
mkdir "$stage"
archive="/root/finboard-$(date -u +%Y%m%dT%H%M%SZ).tar.gz.gpg"
sqlite3 -bail -cmd '.timeout 20000' /var/lib/finboard/board.sqlite ".backup '$stage/board.sqlite'"
[[ "$(sqlite3 "$stage/board.sqlite" 'PRAGMA quick_check;')" == ok ]] || die 'SQLite backup failed quick_check'
if [[ -f /var/lib/finboard/admin.key ]]; then install -m 0600 /var/lib/finboard/admin.key "$stage/admin.key"; fi
cp --parents /etc/finboard/finboard.env /etc/finboard/allowed.conf /etc/nginx/sites-available/codex-homepage "$stage/"
printf '%s\n' "$commit" > "$stage/git-commit.txt"
if $include_tunnel; then
  tunnel_config=/etc/cloudflared/glomav-web.yml
  [[ -f "$tunnel_config" ]] || die 'Tunnel config missing; use --no-tunnel'
  tunnel_key=$(awk '$1 == "credentials-file:" {print $2}' "$tunnel_config")
  [[ "$tunnel_key" =~ ^/root/\.cloudflared/[a-zA-Z0-9_-]+\.json$ && -s "$tunnel_key" ]] || die 'Tunnel credentials path missing or unexpected'
  [[ -f /etc/systemd/system/cloudflared.service ]] || die 'cloudflared systemd unit missing'
  cp --parents "$tunnel_config" "$tunnel_key" /etc/systemd/system/cloudflared.service "$stage/"
fi
if [[ -t 0 ]]; then export GPG_TTY=$(tty); fi
tar -C "$stage" -czf - . | gpg --symmetric --cipher-algo AES256 --output "$temp/backup.tar.gz.gpg"
gpg --decrypt "$temp/backup.tar.gz.gpg" | tar -tzf - >/dev/null
ln -T -- "$temp/backup.tar.gz.gpg" "$archive"
sha256sum "$archive"
printf 'Encrypted backup: %s\n' "$archive"
