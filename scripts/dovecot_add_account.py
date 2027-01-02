#!/usr/bin/env python3
"""Add one Dovecot passwd-file record; routing and mailbox setup are separate.

Administrator review required before production use. Other passwd-file writers
must be stopped: the lock coordinates only processes using this tool.
"""
import argparse
import fcntl
import getpass
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from account_management.address import validate_address

HASH = re.compile(r'\{SHA512-CRYPT\}\$6\$[./A-Za-z0-9$=]+\Z', re.ASCII)


def password_hash(password):
    if not password or '\n' in password or '\r' in password or '\x00' in password:
        raise ValueError('Password must be nonempty and contain no line breaks or NUL')
    result = subprocess.run(['/usr/bin/doveadm', '-O', 'pw', '-s', 'SHA512-CRYPT'],
                            input=(password + '\n' + password + '\n').encode(),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=30, check=True)
    value = result.stdout.decode('ascii').strip()
    if not HASH.fullmatch(value):
        raise ValueError('Dovecot returned an unexpected password hash')
    return value


def append_account(users_file, address, digest, uid, gid, home, allowed_domains):
    """Append atomically when the existing file and mailbox home pass safety checks."""
    address = validate_address(address, allowed_domains)
    if not HASH.fullmatch(digest):
        raise ValueError('Invalid password hash')
    if uid <= 0 or gid <= 0 or not home.is_absolute() or ':' in str(home) or '\n' in str(home):
        raise ValueError('Invalid mailbox owner or home')
    if home.resolve(strict=True) != home:
        raise ValueError('Mailbox home must not contain symlinks')
    home_info = home.stat()
    if (not stat.S_ISDIR(home_info.st_mode) or home_info.st_uid != uid
            or home_info.st_gid != gid or home_info.st_mode & 0o077):
        raise ValueError('Existing mailbox home must be private and owned by the specified UID/GID')
    if not users_file.is_absolute() or users_file.parent.resolve(strict=True) != users_file.parent:
        raise ValueError('Users path must be absolute and its parent must not contain symlinks')
    parent_info = users_file.parent.stat()
    if parent_info.st_uid not in (0, os.geteuid()) or parent_info.st_mode & 0o022:
        raise ValueError('Users-file parent must be trusted and not group/world writable')
    lock_path = users_file.parent / '.mailbridge-accounts.lock'
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        lock_info = os.fstat(lock_fd)
        if (not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.geteuid()
                or lock_info.st_mode & 0o077):
            raise ValueError('Unsafe account lock file')
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        fd = os.open(users_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            before = os.fstat(source.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_uid not in (0, os.geteuid())
                    or before.st_mode & 0o022):
                raise ValueError('Unsafe users file')
            if os.listxattr(source.fileno()):
                raise ValueError('Users file has ACLs or extended attributes; review manually')
            data = source.read(1048577)
        if len(data) > 1048576:
            raise ValueError('Users file exceeds size limit')
        text = data.decode('utf-8')
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            fields = line.split(':')
            if len(fields) < 7 or not fields[0]:
                raise ValueError('Users file has an unexpected record; no change made')
            if fields[0].casefold() == address:
                raise ValueError('Account already exists')
        if data and not data.endswith(b'\n'):
            raise ValueError('Users file lacks a final newline; no change made')
        line = f'{address}:{digest}:{uid}:{gid}::{home}::\n'.encode()
        new_fd, new_name = tempfile.mkstemp(prefix='.mailbridge-users-', dir=users_file.parent)
        try:
            with os.fdopen(new_fd, 'wb') as output:
                os.fchmod(output.fileno(), stat.S_IMODE(before.st_mode))
                os.fchown(output.fileno(), before.st_uid, before.st_gid)
                output.write(data + line)
                output.flush()
                os.fsync(output.fileno())
            now = users_file.lstat()
            if (now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns, now.st_ctime_ns) != (
                    before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns):
                raise ValueError('Users file changed during update; no replacement made')
            os.replace(new_name, users_file)
            directory = os.open(users_file.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(new_name):
                os.unlink(new_name)
    finally:
        os.close(lock_fd)
    return address


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users-file', type=Path, required=True)
    parser.add_argument('--address', required=True)
    parser.add_argument('--allow-domain', action='append', required=True)
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--uid', type=int, required=True)
    parser.add_argument('--gid', type=int, required=True)
    args = parser.parse_args()
    try:
        first = getpass.getpass('New account password: ')
        second = getpass.getpass('Repeat password: ')
        if first != second:
            raise ValueError('Passwords do not match')
        digest = password_hash(first)
        del first, second
        address = append_account(args.users_file, args.address, digest, args.uid, args.gid,
                                 args.home, args.allow_domain)
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as exc:
        print(f'Account record not confirmed: {exc}', file=sys.stderr)
        return 1
    print(f'Dovecot account record created for {address}. Configure and verify routing separately.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
