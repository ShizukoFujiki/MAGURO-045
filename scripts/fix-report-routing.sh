#!/usr/bin/env bash
# Run with --apply as root after reviewing docs/REPORT_ROUTING.md.
set -euo pipefail
transport=/etc/postfix/mailbridge-report-transport
aliases=/etc/postfix/mailbridge-report-aliases
if [[ ${1:-} != --apply ]]; then
  echo 'Routes vilguinvyhypca@hymecymeyseh.fun via SMTP2GO.'
  echo 'Aliases reports@hymecymeyseh.fun to maildev local mail.'
  echo 'Apply: sudo bash scripts/fix-report-routing.sh --apply'
  exit 0
fi
[[ $EUID == 0 ]] || { echo 'Administrator access required.' >&2; exit 1; }
[[ $(postconf -h relayhost) == '[mail.smtp2go.com]:587' ]] || {
  echo 'Unexpected relayhost; review configuration first.' >&2; exit 1;
}
getent passwd maildev >/dev/null
for file in "$transport" "$transport.db" "$aliases" "$aliases.db"; do
  [[ ! -e $file ]] || { echo "Already exists: $file; review before applying again." >&2; exit 1; }
done
old_transport=$(postconf -h transport_maps)
old_aliases=$(postconf -h virtual_alias_maps)
backup=$(mktemp -d /etc/postfix/mailbridge-report-backup.XXXXXX)
cp -a /etc/postfix/main.cf "$backup/main.cf"
echo "Configuration backup: $backup/main.cf"
rollback() {
  cp -a "$backup/main.cf" /etc/postfix/main.cf
  postfix reload || true
  echo 'Restored original main.cf after failure.' >&2
}
trap rollback ERR
umask 022
printf '%s\n' 'vilguinvyhypca@hymecymeyseh.fun smtp:[mail.smtp2go.com]:587' > "$transport"
printf '%s\n' 'reports@hymecymeyseh.fun maildev@hymecymeyseh.fun' > "$aliases"
postmap "hash:$transport"
postmap "hash:$aliases"
[[ $(postmap -q vilguinvyhypca@hymecymeyseh.fun "hash:$transport") == 'smtp:[mail.smtp2go.com]:587' ]]
[[ $(postmap -q reports@hymecymeyseh.fun "hash:$aliases") == 'maildev@hymecymeyseh.fun' ]]
postconf -e "transport_maps = hash:$transport${old_transport:+, $old_transport}"
postconf -e "virtual_alias_maps = hash:$aliases${old_aliases:+, $old_aliases}"
postfix check
postfix reload
trap - ERR
echo 'Routing applied. Send a fresh test; previously bounced mail is not resent.'
