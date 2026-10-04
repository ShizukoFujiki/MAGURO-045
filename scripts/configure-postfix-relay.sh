#!/usr/bin/env bash
# Install Postfix as a loopback-only authenticated relay client.
# This changes system packages and /etc/postfix; inspect before running with --apply.
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run as root: sudo bash $0 --apply" >&2
  exit 1
fi
if [[ ${1:-} != --apply ]]; then
  echo "This script installs Postfix and changes /etc/postfix."
  echo "Review it, choose an authenticated SMTP relay, then run: sudo bash $0 --apply"
  exit 2
fi
if command -v postfix >/dev/null 2>&1 || [[ -e /etc/postfix/main.cf ]]; then
  echo "Postfix is already installed/configured. Refusing to overwrite it." >&2
  exit 1
fi

default_domain='hymecymeyseh.fun'
default_relay_host='smtp-relay.brevo.com'
read -r -p 'Verified sender domain [hymecymeyseh.fun]: ' mail_domain
mail_domain=${mail_domain:-$default_domain}
if [[ ! $mail_domain =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ || $mail_domain != *.* || $mail_domain == *..* ]]; then
  echo "Enter a valid domain name." >&2
  exit 1
fi
read -r -p 'Authenticated SMTP relay hostname [smtp-relay.brevo.com]: ' relay_host
relay_host=${relay_host:-$default_relay_host}
if [[ ! $relay_host =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ || $relay_host == *..* ]]; then
  echo "Enter a relay hostname (without brackets or port)." >&2
  exit 1
fi
read -r -p 'Relay port [587]: ' relay_port
relay_port=${relay_port:-587}
if [[ ! $relay_port =~ ^[0-9]{1,5}$ ]] || (( relay_port < 1 || relay_port > 65535 )); then
  echo "Enter a port from 1 to 65535." >&2
  exit 1
fi
read -r -p 'SMTP username/login from provider settings: ' relay_user
echo 'If pasting over SSH is unreliable, use Windows Terminal and Ctrl+Shift+V, or type the credential.'
read -r -s -p 'SMTP password/key (hidden): ' relay_password
printf '\n'
if [[ -z $relay_user || $relay_user =~ [[:space:]:] || -z $relay_password || $relay_password =~ [[:space:]:] ]]; then
  echo "SMTP username and password must be non-empty and contain no spaces or colons." >&2
  unset relay_password
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
printf 'postfix postfix/main_mailer_type select Satellite system\npostfix postfix/mailname string %s\n' \
  "$mail_domain" | debconf-set-selections
apt-get update
apt-get install -y postfix libsasl2-modules ca-certificates
systemctl stop postfix

backup="/etc/postfix/main.cf.before-mailbridge.$(date -u +%Y%m%dT%H%M%SZ)"
cp -a /etc/postfix/main.cf "$backup"
map_file=/etc/postfix/sasl_passwd
umask 077
printf '[%s]:%s %s:%s\n' "$relay_host" "$relay_port" "$relay_user" "$relay_password" > "$map_file"
unset relay_password
postmap "hash:$map_file"
chown root:root "$map_file" "$map_file.db"
chmod 0600 "$map_file" "$map_file.db"

postconf -e "myhostname = mail.$mail_domain"
postconf -e "myorigin = $mail_domain"
postconf -e 'inet_interfaces = loopback-only'
postconf -e 'inet_protocols = all'
postconf -e 'mynetworks = 127.0.0.0/8 [::1]/128'
postconf -e "relayhost = [$relay_host]:$relay_port"
postconf -e 'smtp_sasl_auth_enable = yes'
postconf -e "smtp_sasl_password_maps = hash:$map_file"
postconf -e 'smtp_sasl_security_options = noanonymous'
postconf -e 'smtp_sasl_tls_security_options = noanonymous'
postconf -e 'smtp_tls_security_level = encrypt'
postconf -e 'smtp_tls_CAfile = /etc/ssl/certs/ca-certificates.crt'
postconf -e 'smtpd_relay_restrictions = permit_mynetworks, reject_unauth_destination'

postfix check
systemctl enable --now postfix
systemctl --no-pager --full status postfix
printf '\nPostfix is configured to relay through [%s]:%s over required TLS.\n' "$relay_host" "$relay_port"
printf 'The saved pre-change Postfix configuration is: %s\n' "$backup"
printf 'This does not publish DNS records or prove recipient delivery.\n'
