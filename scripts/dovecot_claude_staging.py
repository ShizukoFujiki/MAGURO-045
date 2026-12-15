#!/usr/bin/env python3
"""Run a dedicated, loopback-only Dovecot instance for Claude staging."""
import base64
import grp
import hashlib
import os
from pathlib import Path
import pwd
import re
import secrets
import signal
import stat
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
BASE = Path(os.environ.get('MAILBRIDGE_DOVECOT_RUNTIME',
                           PROJECT / '.runtime/dovecot-claude-staging'))
PACKAGE_ROOT = PROJECT / '.runtime/dovecot-pilot/root'
ADDRESS = os.environ.get('MAILBRIDGE_IMAP_ACCOUNT', 'claude@hymecymeyseh.fun').lower()
IMAPS_PORT = int(os.environ.get('MAILBRIDGE_IMAPS_PORT', '19994'))
LMTP_PORT = int(os.environ.get('MAILBRIDGE_LMTP_PORT', '2025'))
child = None


def private_file(path, data):
    """Create a private file once; refuse symlinks, unsafe modes or drift."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or path.read_bytes() != data):
            raise RuntimeError(f'Existing staging file is unsafe or differs: {path}')
        return
    with os.fdopen(fd, 'wb') as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())


def private_runtime_directory(path, *, dovecot_base=False):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise RuntimeError(f'Claude staging directory is unsafe: {path}')
    # Dovecot changes base_dir to 0755 when it starts. Its parent remains 0700,
    # so other users cannot traverse into it. Restore 0700 before each launch.
    if dovecot_base and stat.S_IMODE(info.st_mode) == 0o755:
        os.chmod(path, 0o700)
        info = path.lstat()
    if info.st_mode & 0o077:
        raise RuntimeError(f'Claude staging directory is unsafe: {path}')


def stop(signum, frame):
    del signum, frame
    if child and child.poll() is None:
        child.terminate()


def prepare():
    if os.geteuid() == 0:
        raise RuntimeError('Run Claude staging as the unprivileged maildev account')
    if not PACKAGE_ROOT.is_dir():
        raise RuntimeError('Extracted Dovecot pilot packages are missing from .runtime')
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    base_info = BASE.lstat()
    if (not stat.S_ISDIR(base_info.st_mode) or base_info.st_uid != os.getuid()
            or base_info.st_mode & 0o077):
        raise RuntimeError('Claude staging runtime must be a private directory owned by maildev')
    for name in ('run', 'state', 'mail', 'certs'):
        path = BASE / name
        private_runtime_directory(path, dovecot_base=(name == 'run'))

    user = pwd.getpwuid(os.getuid()).pw_name
    group = grp.getgrgid(os.getgid()).gr_name
    localpart = ADDRESS.split('@', 1)[0]
    if not re.fullmatch(r'[a-z0-9._+-]{1,64}@hymecymeyseh\.fun', ADDRESS):
        raise RuntimeError('Staging address must be a valid Mailbridge address')
    for port in (IMAPS_PORT, LMTP_PORT):
        if not 1024 <= port <= 65535:
            raise RuntimeError('Staging ports must be between 1024 and 65535')
    password_file = BASE / f'{localpart}-password'
    if not password_file.exists():
        private_file(password_file, (secrets.token_urlsafe(32) + '\n').encode())
    info = password_file.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise RuntimeError('Claude IMAP password file must be a private file owned by maildev')
    password = password_file.read_text().strip()
    if not password or len(password) > 256:
        raise RuntimeError('Claude IMAP password file is empty or invalid')

    digest = base64.b64encode(hashlib.sha512(password.encode()).digest()).decode()
    home = BASE / 'mail' / localpart
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.stat().st_uid != os.getuid() or home.stat().st_mode & 0o077:
        raise RuntimeError('Claude Maildir home must be private and owned by maildev')
    users = BASE / 'users'
    user_record = f'{ADDRESS}:{{SHA512}}{digest}:{os.getuid()}:{os.getgid()}::{home}::\n'.encode()
    private_file(users, user_record)

    cert = BASE / 'certs/server.pem'
    key = BASE / 'certs/server-key.pem'
    if cert.exists() != key.exists():
        raise RuntimeError('Claude staging certificate and key must be provisioned together')
    if not cert.exists():
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-days', '365', '-subj', '/CN=localhost',
            '-addext', 'subjectAltName=DNS:localhost',
            '-keyout', str(key), '-out', str(cert),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        key.chmod(0o600)
        cert.chmod(0o600)
    for path in (cert, key):
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise RuntimeError(f'Claude staging TLS file must be private and owned by maildev: {path}')

    libpath = f'{PACKAGE_ROOT}/usr/lib/dovecot:{PACKAGE_ROOT}/usr/lib/x86_64-linux-gnu'
    config = BASE / 'dovecot.conf'
    config_text = f'''dovecot_config_version = 2.4.2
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
default_internal_user = {user}
default_login_user = {user}
default_internal_group = {group}
first_valid_uid = {os.getuid()}
log_path = {BASE}/dovecot.log
ssl = required
ssl_server_cert_file = {cert}
ssl_server_key_file = {key}
auth_mechanisms = plain login
passdb passwd-file {{
 passwd_file_path = {users}
}}
userdb passwd-file {{
 passwd_file_path = {users}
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
 unix_listener auth-userdb {{
  mode = 0600
 }}
}}
'''
    private_file(config, config_text.encode())
    env = dict(os.environ)
    env['LD_LIBRARY_PATH'] = libpath
    subprocess.run([str(PACKAGE_ROOT / 'usr/bin/doveconf'), '-c', str(config), '-n'],
                   env=env, check=True, stdout=subprocess.DEVNULL)
    return config, libpath, env


def main():
    global child
    os.umask(0o077)
    config, libpath, env = prepare()
    command = [
        'bwrap', '--ro-bind', '/', '/', '--setenv', 'LD_LIBRARY_PATH', libpath,
        '--tmpfs', '/tmp', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/usr/lib',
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
    print(f'Dovecot staging: {ADDRESS}; IMAPS 127.0.0.1:{IMAPS_PORT}; '
          f'LMTP 127.0.0.1:{LMTP_PORT}', flush=True)
    result = child.wait()
    if result:
        raise RuntimeError(f'Claude staging Dovecot exited with status {result}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'Claude staging Dovecot error: {exc}', file=sys.stderr)
        sys.exit(1)
