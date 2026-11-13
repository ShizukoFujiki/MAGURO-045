#!/usr/bin/env python3
"""Verify the terminal client reads the same disposable mailbox as Dovecot."""
from pathlib import Path
from email import policy
from email.message import EmailMessage
import imaplib
import os
import re
import secrets
import smtplib
import socket
import ssl
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
RUNTIME = PROJECT / '.runtime'
CONFIG = RUNTIME / 'pilot-client.json'
MAILBASE = RUNTIME / 'dovecot-sidecar'
ADDRESS = 'pilot-test@hymecymeyseh.fun'


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname='localhost')


def run_client(*args):
    env = dict(os.environ)
    env['MAILBRIDGE_TOKEN'] = (RUNTIME / 'server.token').read_text().strip()
    result = subprocess.run(
        [sys.executable, str(PROJECT / 'clients/mailbridge.py'), '--config', str(CONFIG), *args],
        env=env, capture_output=True, text=True, timeout=30,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def main():
    health = run_client('health')
    assert '"status": "ok"' in health
    assert 'imap-readonly' in health
    listing = run_client('inbox')
    lines = listing.splitlines()
    index = next(i for i, line in enumerate(lines) if 'Isolated Mailbridge IMAP acceptance' in line)
    match = re.fullmatch(r'\s*([a-f0-9]{32})\s*', lines[index + 1])
    assert match, lines[index:index + 2]
    message_id = match.group(1)
    body = run_client('read', message_id)
    assert 'https://example.net/' in body
    assert 'Attachment: one.bin' in body
    with tempfile.TemporaryDirectory(dir=RUNTIME) as directory:
        target = Path(directory) / 'attachment.bin'
        run_client('download', message_id, str(target))
        assert target.read_bytes() == b'first synthetic attachment'

    marker = secrets.token_hex(12)
    unread = EmailMessage()
    unread['From'] = 'sender@example.net'
    unread['To'] = ADDRESS
    unread['Subject'] = 'Unread remains unread through terminal listing'
    unread['X-Mailbridge-API-Test-ID'] = marker
    unread.set_content('Synthetic unread state check')
    with smtplib.LMTP('127.0.0.1', 2024, timeout=10) as delivery:
        assert delivery.sendmail('sender@example.net', [ADDRESS],
                                 unread.as_bytes(policy=policy.SMTP)) == {}
    listing = run_client('inbox')
    assert 'Unread remains unread through terminal listing' in listing
    context = ssl.create_default_context(cafile=str(MAILBASE / 'certs/server.pem'))
    password = (MAILBASE / 'pilot-password').read_text().strip()
    with LocalTLS('localhost', 19993, ssl_context=context, timeout=10) as client:
        client.login(ADDRESS, password)
        assert client.select('INBOX')[0] == 'OK'
        status, rows = client.search(None, 'UNSEEN', 'HEADER',
                                     'X-Mailbridge-API-Test-ID', marker)
        assert status == 'OK' and rows[0], 'Terminal listing marked the new message as read'
    print('PASS: terminal Mailbridge client reads the Dovecot-backed pilot inbox, '
          'preserves the HTML link, downloads the test attachment, and keeps unread state.')


if __name__ == '__main__':
    main()
