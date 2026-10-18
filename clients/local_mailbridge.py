#!/usr/bin/env python3
"""Shared-token launcher for trusted Ubuntu login users."""
import json
import os
from pathlib import Path
import pwd
import stat
import sys

sys.path.insert(0, '/usr/local/share/mailbridge')
from mailbridge import main, parser, valid_address


def load_token():
    personal = Path(pwd.getpwuid(os.getuid()).pw_dir) / '.mailbridge/shared.token'
    try:
        fd = os.open(personal, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return Path('/etc/mailbridge/shared.token').read_text().strip()
    with os.fdopen(fd) as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Personal Mailbridge token must belong to you and have mode 0600')
        return source.read().strip()


def run():
    args = parser().parse_args()
    if args.command != 'init' and not args.config.exists():
        address = valid_address(pwd.getpwuid(os.getuid()).pw_name + '@hymecymeyseh.fun')
        args.config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(args.config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as out:
            json.dump({'address': address, 'url': 'http://127.0.0.1:8787', 'ssh': ''}, out, indent=2)
    if args.command not in ('init', 'connect'):
        os.environ['MAILBRIDGE_TOKEN'] = load_token()
    main()


if __name__ == '__main__':
    try:
        run()
    except (EOFError, KeyboardInterrupt):
        print('\nCancelled.', file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, RuntimeError) as exc:
        print('Error: ' + str(exc), file=sys.stderr)
        sys.exit(1)
