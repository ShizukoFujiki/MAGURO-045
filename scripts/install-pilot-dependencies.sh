#!/usr/bin/env bash
# Install protocol-test dependencies while keeping system Dovecot stopped.
set -euo pipefail
umask 077
[[ ${EUID} -eq 0 ]] || { echo 'Run with sudo bash.' >&2; exit 1; }
backup=${1:?Usage: sudo bash scripts/install-pilot-dependencies.sh /var/backups/mailbridge-preflight-TIMESTAMP-ID}
[[ -s "$backup/configuration.tar" ]] || { echo 'Required configuration backup missing.' >&2; exit 1; }
sha256sum -c "$backup/configuration.tar.sha256"
if systemctl is-active --quiet dovecot.service; then
  echo 'Dovecot is already active; refusing to change an existing service.' >&2
  exit 1
fi
if [[ -e /etc/systemd/system/dovecot.service && ! -L /etc/systemd/system/dovecot.service ]]; then
  echo 'Custom Dovecot service exists; review it first.' >&2
  exit 1
fi
before=$(mktemp "$backup/postconf-before-install-XXXXXX")
postconf -n > "$before"
# Persistent masks also prevent an unattended reboot from exposing defaults.
# Keep these in place until the reviewed production configuration is ready.
systemctl mask dovecot.service dovecot.socket
[[ $(systemctl is-enabled dovecot.service 2>/dev/null || true) == masked ]]
[[ $(systemctl is-enabled dovecot.socket 2>/dev/null || true) == masked ]]
DEBIAN_FRONTEND=noninteractive apt-get --no-remove --no-install-recommends install -y \
  dovecot-core dovecot-imapd dovecot-lmtpd
postconf -n > "$backup/postconf-after-install.txt"
cmp "$before" "$backup/postconf-after-install.txt"
if systemctl is-active --quiet dovecot.service; then
  systemctl stop dovecot.service
  echo 'Unexpected Dovecot startup; stopped service and halted.' >&2
  exit 1
fi
[[ $(systemctl is-enabled dovecot.service 2>/dev/null || true) == masked ]]
dpkg-query -W dovecot-core dovecot-imapd dovecot-lmtpd
printf '\nDependencies installed; system Dovecot remains masked and stopped.\n'
printf 'Postfix effective main configuration is unchanged.\n'
printf 'Next: run disposable protocol tests before provisioning the submission instance.\n'
