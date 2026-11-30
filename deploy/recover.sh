#!/usr/bin/env bash
set -euo pipefail
umask 077
usage() { echo 'Usage: sudo bash deploy/recover.sh --archive FILE --sha256 HEX [--no-tunnel]'; }
die() { echo "recover: $*" >&2; exit 1; }
archive=
expected_sha=
restore_tunnel=true
while (($#)); do
  case "$1" in
    --archive) archive=${2:?Missing archive path}; shift ;;
    --sha256) expected_sha=${2:?Missing SHA-256}; shift ;;
    --no-tunnel) restore_tunnel=false ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "Unknown option: $1" ;;
  esac
  shift
done
[[ $EUID -eq 0 ]] || die 'Run as root'
[[ -n "$archive" && -f "$archive" ]] || die 'Encrypted archive not found'
[[ "$expected_sha" =~ ^[0-9a-fA-F]{64}$ ]] || die 'Supply the expected SHA-256 checksum'
actual_sha=$(sha256sum < "$archive" | awk '{print $1}')
[[ "$actual_sha" == "${expected_sha,,}" ]] || die 'SHA-256 mismatch'
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
for cmd in git sqlite3 gpg; do
  command -v "$cmd" >/dev/null || die "Install $cmd before recovery"
done
repo=(git -c "safe.directory=$source_dir" -C "$source_dir")
"${repo[@]}" rev-parse --is-inside-work-tree >/dev/null || die 'Run from a Git checkout'
for path in /var/lib/finboard/board.sqlite /var/lib/finboard/board.sqlite-wal /var/lib/finboard/board.sqlite-shm /var/lib/finboard/admin.key /etc/finboard/finboard.env /etc/finboard/allowed.conf /etc/finboard/nginx-original.conf /etc/nginx/sites-available/codex-homepage /etc/nginx/sites-enabled/codex-homepage; do
  [[ ! -e "$path" && ! -L "$path" ]] || die "Existing Finboard state: $path; use a clean host"
done
restore=$(mktemp -d /root/finboard-restore.XXXXXX)
trap 'rm -rf -- "$restore"' EXIT
if [[ -t 0 ]]; then export GPG_TTY=$(tty); fi
gpg --decrypt -- "$archive" | tar -xz -C "$restore"
[[ -s "$restore/board.sqlite" ]] || die 'Database missing'
[[ "$(sqlite3 "$restore/board.sqlite" 'PRAGMA quick_check;')" == ok ]] || die 'SQLite integrity check failed'
revision=$(cat "$restore/git-commit.txt")
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || die 'Invalid commit in backup'
"${repo[@]}" cat-file -e "$revision^{commit}" 2>/dev/null || die 'Fetch the recorded GitHub commit into this checkout first'
for path in /etc/finboard/finboard.env /etc/finboard/allowed.conf /etc/nginx/sites-available/codex-homepage; do [[ -s "$restore$path" ]] || die "Missing backup file: $path"; done
if $restore_tunnel && [[ -f "$restore/etc/cloudflared/glomav-web.yml" ]]; then
  tunnel_config=/etc/cloudflared/glomav-web.yml
  tunnel_key=$(awk '$1 == "credentials-file:" {print $2}' "$restore$tunnel_config")
  [[ "$tunnel_key" =~ ^/root/\.cloudflared/[a-zA-Z0-9_-]+\.json$ && -s "$restore$tunnel_key" ]] || die 'Tunnel credentials path invalid or missing'
  tunnel_unit=/etc/systemd/system/cloudflared.service
  [[ -s "$restore$tunnel_unit" ]] || die 'Tunnel unit missing from backup'
  for path in "$tunnel_config" "$tunnel_key" "$tunnel_unit"; do [[ ! -e "$path" && ! -L "$path" ]] || die "Existing Tunnel file: $path"; done
else
  restore_tunnel=false
fi

install -d -m 0750 /etc/finboard /var/lib/finboard
install -m 0600 "$restore/etc/finboard/finboard.env" /etc/finboard/finboard.env
install -m 0644 "$restore/etc/finboard/allowed.conf" /etc/finboard/allowed.conf
install -m 0600 "$restore/etc/nginx/sites-available/codex-homepage" /etc/finboard/nginx-original.conf
install -m 0640 "$restore/board.sqlite" /var/lib/finboard/board.sqlite
if [[ -f "$restore/admin.key" ]]; then install -m 0600 "$restore/admin.key" /var/lib/finboard/admin.key; fi
bash "$source_dir/deploy/install.sh" --revision "$revision"
curl --retry 5 --retry-delay 2 --retry-connrefused --max-time 5 -fsS http://127.0.0.1/api/health
printf '\n'
if $restore_tunnel; then
  install -d -m 0700 /etc/cloudflared /root/.cloudflared
  install -m 0600 "$restore$tunnel_key" "$tunnel_key"
  install -m 0600 "$restore$tunnel_config" "$tunnel_config"
  install -m 0644 "$restore$tunnel_unit" "$tunnel_unit"
  echo 'Tunnel files restored but not started. Install/verify cloudflared, review Cloudflare Access/DNS, then validate ingress and enable the service.'
fi
printf 'Restored commit %s.\n' "$revision"
