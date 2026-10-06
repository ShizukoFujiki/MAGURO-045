#!/usr/bin/env bash
# Update the existing SMTP2GO relay credentials without displaying them.
set -euo pipefail
if (( EUID != 0 )); then
  echo 'Run this script with sudo.' >&2
  exit 1
fi
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
map_file=/etc/postfix/sasl_passwd
if [[ $(postconf -h relayhost) != '[mail.smtp2go.com]:587' ]] ||
   [[ $(postconf -h smtp_sasl_password_maps) != "hash:$map_file" ]]; then
  echo 'Unexpected relay configuration; no changes made.' >&2
  exit 1
fi
read -r -s -p 'SMTP2GO password for maildev@hymecymeyseh.fun (hidden): ' smtp_password
printf '\n'
if [[ -z $smtp_password || $smtp_password == *$'\r'* ]]; then
  echo 'Password is empty or contains a carriage return; no changes made.' >&2
  exit 1
fi
umask 077
staged=$(mktemp /etc/postfix/sasl_passwd.XXXXXX)
trap 'unset smtp_password; rm -f -- "$staged" "$staged.db"' EXIT
printf '[mail.smtp2go.com]:587 maildev@hymecymeyseh.fun:%s\n' "$smtp_password" > "$staged"
unset smtp_password
postmap "hash:$staged"
chmod 0600 "$staged" "$staged.db"
chown root:root "$staged" "$staged.db"
mv -f -- "$staged" "$map_file"
mv -f -- "$staged.db" "$map_file.db"
postfix check
postfix reload
echo 'SMTP2GO credentials updated. Existing queued mail will retry automatically.'
