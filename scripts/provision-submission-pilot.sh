#!/usr/bin/env bash
# Provision only a disposable test instance. Start no daemon and accept no mail.
set -euo pipefail
umask 077
[[ ${EUID} -eq 0 ]] || { echo 'Run with sudo bash.' >&2; exit 1; }
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source_dir="$project_root/deploy/postfix-pilot"
config=/etc/mailbridge-submission-pilot
queue=/var/spool/mailbridge-submission-pilot
state=/var/lib/mailbridge-submission-pilot
mailstate=/var/lib/mailbridge-dovecot-pilot
runtime=/run/mailbridge-submission-pilot
if [[ ${1:-} == --resume ]]; then
  for path in "$config" "$queue" "$state" "$mailstate" "$runtime"; do
    [[ -d $path && ! -L $path ]] || { echo "Unexpected recovery path: $path" >&2; exit 1; }
  done
  [[ $(getent passwd mailbridge-pilot | cut -d: -f6) == "$mailstate/mail" ]]
  [[ $(getent passwd mailbridge-pilot | cut -d: -f7) == /usr/sbin/nologin ]]
  [[ $(postconf -c "$config" -h queue_directory) == "$queue" ]]
  [[ $(postconf -c "$config" -h data_directory) == "$state" ]]
  [[ $(postconf -c "$config" -h smtpd_data_restrictions) == reject ]]
  [[ -s $config/cert.pem && -s $config/key.pem ]]
  for path in "$config/test-credentials.json" "$config/users" "$config/dovecot.conf"; do
    [[ ! -e $path && ! -L $path ]] || { echo "Recovery would overwrite $path; refusing." >&2; exit 1; }
  done
  [[ $(systemctl is-enabled dovecot.service 2>/dev/null || true) == masked ]]
  pilot_uid=$(id -u mailbridge-pilot)
  pilot_gid=$(id -g mailbridge-pilot)
else
[[ $# -eq 0 ]] || { echo 'Only supported argument: --resume' >&2; exit 1; }
for path in "$config" "$queue" "$state" "$mailstate" "$runtime"; do
  if [[ -e $path || -L $path ]]; then
    printf 'Path already exists; inspect before provisioning: %s\n' "$path" >&2
    exit 1
  fi
done
for package in dovecot-core dovecot-imapd dovecot-lmtpd postfix; do
  [[ $(dpkg-query -W -f='${Status}' "$package") == 'install ok installed' ]]
done
[[ $(systemctl is-enabled dovecot.service 2>/dev/null || true) == masked ]]
if getent passwd mailbridge-pilot >/dev/null; then
  echo 'mailbridge-pilot identity already exists; review before reuse.' >&2
  exit 1
fi
useradd --system --user-group --no-create-home --home-dir "$mailstate/mail" \
  --shell /usr/sbin/nologin mailbridge-pilot
pilot_uid=$(id -u mailbridge-pilot)
pilot_gid=$(id -g mailbridge-pilot)
install -d -m 0755 -o root -g root "$config" "$queue" "$runtime" "$mailstate"
install -d -m 0700 -o postfix -g postfix "$state"
install -d -m 0700 -o mailbridge-pilot -g mailbridge-pilot \
  "$mailstate/mail" "$mailstate/mail/pilot" "$mailstate/mail/other"
install -d -m 0700 -o root -g root "$mailstate/state"
install -m 0644 "$source_dir/main.cf" "$source_dir/master.cf" "$source_dir/sender_owners" "$config/"
cat >> "$config/main.cf" <<'EOF'

# Identity and lifetime controls for the disposable instance.
multi_instance_name = postfix-mailbridge-pilot
multi_instance_enable = no
syslog_name = postfix-mailbridge-pilot
EOF
openssl req -x509 -newkey rsa:2048 -nodes -days 2 \
  -subj /CN=postoffice.hymecymeyseh.fun \
  -addext subjectAltName=DNS:postoffice.hymecymeyseh.fun \
  -keyout "$config/key.pem" -out "$config/cert.pem" 2> "$config/certificate-generation.log"
chmod 0600 "$config/key.pem"
chmod 0644 "$config/cert.pem"
fi
python3 - "$config" "$mailstate" "$pilot_uid" "$pilot_gid" <<'PY'
import json, os, pathlib, secrets, sys
config, state = map(pathlib.Path, sys.argv[1:3])
uid, gid = sys.argv[3:5]
accounts = {f'{name}@hymecymeyseh.fun': secrets.token_urlsafe(32) for name in ('pilot', 'other')}
with open(config / 'test-credentials.json', 'x', opener=lambda p, f: os.open(p, f, 0o600)) as f:
    json.dump(accounts, f)
with open(config / 'users', 'x', opener=lambda p, f: os.open(p, f, 0o640)) as f:
    for address, password in accounts.items():
        home = state / 'mail' / address.split('@')[0]
        f.write(f'{address}:{{PLAIN}}{password}:{uid}:{gid}::{home}::\n')
PY
chown root:dovecot "$config/users"
chmod 0640 "$config/users"
cat > "$config/dovecot.conf" <<EOF
dovecot_config_version = 2.4.2
dovecot_storage_version = 2.4.2
protocols = imap lmtp
listen = 127.0.0.1
base_dir = $runtime
state_dir = $mailstate/state
first_valid_uid = $pilot_uid
log_path = $mailstate/dovecot.log
ssl = required
ssl_server_cert_file = $config/cert.pem
ssl_server_key_file = $config/key.pem
auth_mechanisms = plain login
passdb passwd-file {
 passwd_file_path = $config/users
}
userdb passwd-file {
 passwd_file_path = $config/users
}
mail_driver = maildir
mail_path = %{home}/Maildir
namespace inbox {
 inbox = yes
 separator = /
}
service imap-login {
 inet_listener imap {
  port = 0
 }
 inet_listener imaps {
  port = 1993
  ssl = yes
 }
}
service lmtp {
 unix_listener lmtp {
  mode = 0600
 }
}
service auth {
 unix_listener submission-auth {
  mode = 0660
  user = postfix
  group = postfix
 }
 unix_listener auth-userdb {
  mode = 0600
 }
}
EOF
chmod 0644 "$config/dovecot.conf"
postconf -c "$config" -n > "$config/parsed-main.txt"
postconf -c "$config" -M > "$config/parsed-master.txt"
doveconf -c "$config/dovecot.conf" -n > "$config/parsed-dovecot.txt"
postfix -c "$config" check
printf '\nDisposable instance provisioned; no daemon started.\n'
printf 'Config: %s\nQueue: %s\nState: %s\n' "$config" "$queue" "$state"
printf 'Only disposable account credentials were generated; they remain root-readable.\n'
printf 'DATA rejection is retained. The certificate is for local testing only.\n'
