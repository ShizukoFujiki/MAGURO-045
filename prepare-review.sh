#!/usr/bin/env bash
# Back up existing configuration and collect the staged pilot for review.
set -euo pipefail
umask 077
if [[ ${EUID} -ne 0 ]]; then
  echo 'Run this script with sudo bash.' >&2
  exit 1
fi
project=${1:?Usage: sudo bash prepare-review.sh CHECKOUT RECIPIENT REVIEW_PARENT}
recipient=${2:?Specify recipient account}
review_parent=${3:?Specify existing private review directory}
[[ -d "$project/deploy/postfix-pilot" ]] || { echo 'Pilot directory missing.' >&2; exit 1; }
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup=$(mktemp -d "/var/backups/mailbridge-preflight-${stamp}-XXXXXX")
review=$(mktemp -d "$review_parent/review-${stamp}-XXXXXX")
chmod 700 "$backup" "$review"
config_paths=()
for path in etc/postfix etc/dovecot etc/systemd/system etc/aliases etc/mailname; do
  [[ ! -e /$path ]] || config_paths+=("$path")
done
tar -C / --acls --xattrs -cpf "$backup/configuration.tar" "${config_paths[@]}"
chmod 600 "$backup/configuration.tar"
postconf -n > "$backup/postconf-n.txt"
postconf -M > "$backup/postconf-M.txt"
dpkg-query -W > "$backup/packages.txt"
systemctl list-unit-files --no-pager > "$backup/unit-files.txt"
systemctl list-timers --all --no-pager > "$backup/timers.txt"
ss -ltnp > "$backup/listeners.txt"
sha256sum "$backup/configuration.tar" > "$backup/configuration.tar.sha256"
paths=()
for path in AGENTS.md deploy/AGENTS.md deploy/postfix-pilot docs/AGENTS.md docs/DOVECOT_PILOT.md scripts/AGENTS.md scripts/dovecot_pilot.py tests/AGENTS.md tests/submission_config.py; do
  [[ ! -e "$project/$path" ]] || paths+=("$path")
done
# These are staged project files, never the live relay credentials or mailbox store.
tar -C "$project" -cf - "${paths[@]}" | tar -C "$review" --no-same-owner -xf -
{
  printf 'Root-only backup: %s\n' "$backup"
  printf 'Review files: %s\n' "$review"
  printf 'No package installation, service changes, firewall changes, or mail delivery performed.\n'
  printf 'The backup is configuration only; mailbox data and queues were not copied.\n'
} > "$review/PREFLIGHT.txt"
chown -R "$recipient:$(id -gn "$recipient")" "$review"
printf 'Preparation complete.\nRoot-only backup: %s\nReview files: %s\n' "$backup" "$review"
