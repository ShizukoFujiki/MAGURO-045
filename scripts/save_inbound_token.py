#!/usr/bin/env python3
"""Save the unattended Cloudflare credential using a hidden terminal prompt."""
import getpass
import os
from pathlib import Path
import sys


def main():
    if not sys.stdin.isatty():
        raise ValueError('Run this helper directly in your SSH terminal')
    path = Path(__file__).resolve().parents[1] / '.runtime' / 'cloudflare-inbound.token'
    if path.exists() or path.is_symlink():
        raise ValueError('Credential already exists; it has not been replaced')
    token = getpass.getpass('Cloudflare KV API token (hidden): ').strip()
    if not token or any(c.isspace() for c in token) or not token.isascii():
        raise ValueError('Token must be nonempty ASCII without whitespace')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as output:
        output.write(token + '\n')
        output.flush()
        os.fsync(output.fileno())
    print('Private credential saved. Tell Maildev setup is ready; do not share the token.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as exc:
        print('Credential not saved: ' + str(exc), file=sys.stderr)
        sys.exit(1)
