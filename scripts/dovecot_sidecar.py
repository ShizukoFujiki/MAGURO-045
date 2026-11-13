#!/usr/bin/env python3
"""Run a disposable, loopback-only Dovecot IMAP/LMTP sidecar."""
import base64
import grp
import hashlib
import os
from pathlib import Path
import pwd
import secrets
import signal
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
BASE = PROJECT / '.runtime/dovecot-sidecar'
PACKAGE_ROOT = PROJECT / '.runtime/dovecot-pilot/root'
ADDRESS = 'pilot-test@hymecymeyseh.fun'
OTHER_ADDRESS = 'pilot-other@hymecymeyseh.fun'
IMAPS_PORT = 19993
LMTP_PORT = 2024
child = None


def stop(signum, frame):
    del signum, frame
    if child and child.poll() is None:
        child.terminate()


def main():
    global child
    if os.geteuid() == 0:
        raise RuntimeError('Run this sidecar as the unprivileged maildev account')
    if not PACKAGE_ROOT.is_dir():
        raise RuntimeError('Extracted Dovecot pilot packages are missing from .runtime')
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ('run', 'state', 'mail', 'certs'):
        (BASE / name).mkdir(mode=0o700, exist_ok=True)
    account = pwd.getpwuid(os.getuid()).pw_name
    group = grp.getgrgid(os.getgid()).gr_name
    passwd_file = BASE / 'users'
    accounts = ((ADDRESS, 'pilot-password', 'pilot-test'),
                (OTHER_ADDRESS, 'other-password', 'pilot-other'))
    entries = []
    for address, filename, account_name in accounts:
        password_file = BASE / filename
        try:
            fd = os.open(password_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'w') as target:
                target.write(secrets.token_urlsafe(32) + '\n')
        password = password_file.read_text().strip()
        pinfo = password_file.stat()
        if pinfo.st_uid != os.getuid() or pinfo.st_mode & 0o077:
            raise RuntimeError('Pilot password files must be private and owned by this user')
        digest = base64.b64encode(hashlib.sha512(password.encode()).digest()).decode()
        home = BASE / 'mail' / account_name
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        entries.append(f'{address}:{{SHA512}}{digest}:{os.getuid()}:{os.getgid()}::{home}::')
    passwd_file.write_text('\n'.join(entries) + '\n')
    passwd_file.chmod(0o600)
    cert = BASE / 'certs/server.pem'
    key = BASE / 'certs/server-key.pem'
    if not cert.exists() or not key.exists():
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-days', '30', '-subj', '/CN=localhost',
            '-addext', 'subjectAltName=DNS:localhost',
            '-keyout', str(key), '-out', str(cert),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        key.chmod(0o600)
        cert.chmod(0o600)
    config = BASE / 'dovecot.conf'
    libpath = f'{PACKAGE_ROOT}/usr/lib/dovecot:{PACKAGE_ROOT}/usr/lib/x86_64-linux-gnu'
    config.write_text(f'''dovecot_config_version = 2.4.2
dovecot_storage_version = 2.4.2
protocols = imap lmtp
import_environment {{
 LD_LIBRARY_PATH = {libpath}
}}
listen = 127.0.0.1
base_dir = {BASE}/run
state_dir = {BASE}/state
libexec_dir = {PACKAGE_ROOT}/usr/lib/dovecot
mail_plugin_dir = {PACKAGE_ROOT}/usr/lib/dovecot/modules
default_internal_user = {account}
default_login_user = {account}
default_internal_group = {group}
first_valid_uid = {os.getuid()}
log_path = {BASE}/dovecot.log
ssl = required
ssl_server_cert_file = {cert}
ssl_server_key_file = {key}
auth_mechanisms = plain login
passdb passwd-file {{
 passwd_file_path = {passwd_file}
}}
userdb passwd-file {{
 passwd_file_path = {passwd_file}
}}
mail_driver = maildir
mail_path = %{{home}}/Maildir
namespace inbox {{
 inbox = yes
 separator = /
 mailbox Sent {{
  auto = subscribe
  special_use = \\Sent
 }}
 mailbox Drafts {{
  auto = subscribe
  special_use = \\Drafts
 }}
 mailbox Junk {{
  auto = subscribe
  special_use = \\Junk
 }}
}}
service anvil {{
 chroot =
}}
service imap-login {{
 chroot =
 inet_listener imap {{
  port = 0
 }}
 inet_listener imaps {{
  port = {IMAPS_PORT}
  ssl = yes
 }}
}}
service lmtp {{
 chroot =
 inet_listener lmtp {{
  port = {LMTP_PORT}
 }}
}}
service auth {{
 unix_listener submission-auth {{
  mode = 0600
 }}
 unix_listener auth-userdb {{
  mode = 0600
 }}
}}
''')
    env = dict(os.environ)
    env['LD_LIBRARY_PATH'] = libpath
    subprocess.run([
        str(PACKAGE_ROOT / 'usr/bin/doveconf'), '-c', str(config), '-n'
    ], env=env, check=True, stdout=subprocess.DEVNULL)
    command = [
        'bwrap', '--ro-bind', '/', '/', '--setenv', 'LD_LIBRARY_PATH', libpath,
        '--tmpfs', '/tmp', '--dev', '/dev', '--proc', '/proc',
        '--tmpfs', '/usr/lib',
        '--ro-bind', '/usr/lib/x86_64-linux-gnu', '/usr/lib/x86_64-linux-gnu',
        '--ro-bind', str(PACKAGE_ROOT / 'usr/lib/dovecot'), '/usr/lib/dovecot',
        '--tmpfs', '/usr/lib/dovecot/modules/settings',
        '--bind', str(BASE), str(BASE),
        str(PACKAGE_ROOT / 'usr/bin/doveconf'), '-c', str(config), '-F', '--',
        str(PACKAGE_ROOT / 'usr/sbin/dovecot'), '-F', '-c', str(config),
    ]
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    child = subprocess.Popen(command, env=env)
    print(f'Dovecot sidecar: {ADDRESS}; IMAPS 127.0.0.1:{IMAPS_PORT}; '
          f'LMTP 127.0.0.1:{LMTP_PORT}', flush=True)
    result = child.wait()
    if result:
        raise RuntimeError(f'Dovecot sidecar exited with status {result}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'Dovecot sidecar error: {exc}', file=sys.stderr)
        sys.exit(1)
