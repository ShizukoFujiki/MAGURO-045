#!/usr/bin/env bash
# Install shared access for trusted interactive local accounts, not service users.
set -euo pipefail
if (( EUID != 0 )); then
  echo 'Run with sudo.' >&2
  exit 1
fi
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
token_file="$project_root/.runtime/server.token"
test -f "$token_file"
getent group mailbridge >/dev/null || groupadd --system mailbridge
install -d -m 0755 /usr/local/share/mailbridge
install -d -m 0750 -o root -g mailbridge /etc/mailbridge
install -m 0644 "$project_root/clients/mailbridge.py" /usr/local/share/mailbridge/mailbridge.py
install -m 0755 "$project_root/clients/local_mailbridge.py" /usr/local/bin/mailbridge
install -m 0640 -o root -g mailbridge "$token_file" /etc/mailbridge/shared.token
while IFS=: read -r username unused uid gid info user_home user_shell; do
  if (( uid >= 1000 && uid < 65534 )) && [[ $user_shell != */nologin && $user_shell != */false ]]; then
    if [[ ! -d $user_home || -L $user_home || -L $user_home/.mailbridge || -L $user_home/.mailbridge/shared.token ]]; then
      echo "Unsafe or missing home/token path for $username; refusing installation." >&2
      exit 1
    fi
    install -d -m 0700 -o "$uid" -g "$gid" "$user_home/.mailbridge"
    install -m 0600 -o "$uid" -g "$gid" "$token_file" "$user_home/.mailbridge/shared.token"
    usermod -a -G mailbridge "$username"
    printf 'Enabled shared Mailbridge access for %s\n' "$username"
  fi
done < <(getent passwd)
echo 'Log in again to refresh group membership, then run: mailbridge shell'
