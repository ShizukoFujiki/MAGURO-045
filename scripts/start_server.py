#!/usr/bin/env python3
"""Start the C server with a persistent private token; no system changes."""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--show-token', action='store_true', help='Display the saved token for Windows setup')
    parser.add_argument('--port', type=int, default=8787)
    parser.add_argument('--ownership-gate-socket', type=Path,
                        help='Enable the private legacy-writer checkpoint gate')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Port must be 1024-65535')
    if args.ownership_gate_socket is not None and (
            not args.ownership_gate_socket.is_absolute()
            or len(os.fsencode(args.ownership_gate_socket)) > 100):
        parser.error('Use a short absolute ownership gate socket path')
    if args.ownership_gate_socket is not None:
        try:
            gate_info = args.ownership_gate_socket.lstat()
        except FileNotFoundError:
            raise RuntimeError('Ownership gate socket is unavailable; start the configured adapter first.') from None
        if (not stat.S_ISSOCK(gate_info.st_mode) or gate_info.st_uid != os.getuid()
                or gate_info.st_mode & 0o077):
            raise RuntimeError('Ownership gate must be a private socket owned by this user.')
    os.umask(0o077)
    state = ROOT / '.runtime'
    state.mkdir(mode=0o700, exist_ok=True)
    info = state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError('.runtime must be a private directory owned by this user (mode 0700)')
    lock = os.open(state / 'launcher.lock', os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if not args.show_token:
            print('A launcher-managed server is already running. Use --show-token for Windows setup.')
            return
    path = state / 'server.token'
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, 'w') as out:
            out.write(secrets.token_hex(32) + '\n')
            out.flush()
            os.fsync(out.fileno())
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError('Token file must be owned by this user with mode 0600')
        token = source.read(258).strip()
    if not 32 <= len(token) <= 256 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise RuntimeError('Saved token is invalid; it has not been replaced')
    if args.show_token:
        print(token)
        return
    # Never disclose the token to redirects, proxies, or command-line arguments.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **kw):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(f'http://127.0.0.1:{args.port}/v1/health',
                                 headers={'Authorization': 'Bearer ' + token})
    try:
        with opener.open(req, timeout=2) as response:
            health = json.load(response)
    except urllib.error.HTTPError:
        raise RuntimeError('Port is occupied by a service using another token. Stop the old Mailbridge '
                           'with Ctrl+C in its original terminal, then run this script again.') from None
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ConnectionRefusedError):
            raise RuntimeError('Cannot verify the existing listener; no server was started.') from None
    except (OSError, ValueError, http.client.HTTPException):
        raise RuntimeError('Port is occupied or unresponsive; no server was started.') from None
    else:
        if health.get('status') == 'ok' and 'addressed-mail' in health.get('features', []):
            if (args.ownership_gate_socket is not None
                    and 'legacy-write-gate' not in health.get('features', [])):
                raise RuntimeError('A server without the requested ownership gate is already running.')
            print('Mailbridge is already running with the saved token.')
            return
        raise RuntimeError('An older server is running. Stop it in its original terminal and retry.')
    subprocess.run(['make'], cwd=ROOT, check=True)
    print(f'Starting Mailbridge on 127.0.0.1:{args.port}. Leave this terminal open; Ctrl+C stops it.', flush=True)
    print('For first Windows setup, run in another Linux terminal: bash start-mailbridge.sh --show-token', flush=True)
    os.set_inheritable(lock, True)
    command = [str(ROOT / 'build/mailbridge')]
    if args.ownership_gate_socket is not None:
        command += ['--legacy-write-gate', str(args.ownership_gate_socket)]
    command += [str(ROOT / 'data'), str(args.port)]
    os.execve(str(ROOT / 'build/mailbridge'), command,
              {**os.environ, 'MAILBRIDGE_TOKEN': token})


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print('Error: ' + str(exc), file=sys.stderr)
        sys.exit(1)
