#!/usr/bin/env python3
"""List Dovecot passwd-file accounts without exposing password hashes.

This read-only administrative command does not establish whether an account can
send or receive mail. It does not modify the passwd file or other services.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

DEFAULT = '/etc/mailbridge-ios/users'


def read_accounts(path):
    # Avoid following a substituted final symlink when reading privileged data.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding='utf-8') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('account file must be a regular file')
        result = []
        names = set()
        for number, line in enumerate(source, 1):
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            fields = line.rstrip('\r\n').split(':')
            if len(fields) < 7 or not fields[0] or not fields[2].isdigit() or not fields[3].isdigit():
                raise ValueError(f'invalid account record at line {number}')
            name = fields[0]
            if name.casefold() in names:
                raise ValueError(f'duplicate account name at line {number}')
            names.add(name.casefold())
            result.append({'address': name, 'uid': int(fields[2]), 'gid': int(fields[3]),
                           'home': fields[5]})
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', default=DEFAULT, help='Dovecot passwd-file path')
    args = parser.parse_args(argv)
    try:
        accounts = read_accounts(Path(args.file))
    except (OSError, UnicodeError, ValueError) as exc:
        print(f'Cannot list accounts: {exc}', file=sys.stderr)
        return 1
    print(json.dumps({'source': str(args.file), 'accounts': accounts,
                      'note': 'Listed records do not prove authentication or mail delivery.'}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
