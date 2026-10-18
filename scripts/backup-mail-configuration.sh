#!/usr/bin/env bash
# Configuration-only preflight backup. Never copy credentials into the repository.
set -euo pipefail
umask 077
[[ ${EUID} -eq 0 ]] || { echo 'Run with sudo bash.' >&2; exit 1; }
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup=$(mktemp -d "/var/backups/mailbridge-preflight-${stamp}-XXXXXX")
paths=()
for path in etc/postfix etc/dovecot etc/systemd/system etc/aliases etc/mailname; do
  [[ ! -e /$path ]] || paths+=("$path")
done
tar -C / --acls --xattrs -cpf "$backup/configuration.tar" "${paths[@]}"
postconf -n > "$backup/postconf-n.txt"
postconf -M > "$backup/postconf-M.txt"
dpkg-query -W > "$backup/packages.txt"
systemctl list-unit-files --no-pager > "$backup/unit-files.txt"
systemctl list-timers --all --no-pager > "$backup/timers.txt"
ss -ltnp > "$backup/listeners.txt"
sha256sum "$backup/configuration.tar" > "$backup/configuration.tar.sha256"
printf 'Root-only configuration backup: %s\n' "$backup"
printf 'Queues and mailbox data are not included. No service configuration changed.\n'
