#!/usr/bin/env python3
"""Synthetic protocol acceptance for the loopback-only Dovecot sidecar."""
from email import policy
from email.message import EmailMessage
from pathlib import Path
import imaplib
import secrets
import smtplib
import socket
import ssl

BASE = Path(__file__).resolve().parents[1] / '.runtime/dovecot-sidecar'
ADDRESS = 'pilot-test@hymecymeyseh.fun'
OTHER = 'pilot-other@hymecymeyseh.fun'
IMAPS_PORT = 19993
LMTP_PORT = 2024


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname='localhost')


def search_marker(client, marker):
    status, rows = client.search(None, 'HEADER', 'X-Mailbridge-Pilot-ID', marker)
    assert status == 'OK', rows
    return rows[0].split()


def main():
    password = (BASE / 'pilot-password').read_text().strip()
    other_password = (BASE / 'other-password').read_text().strip()
    context = ssl.create_default_context(cafile=str(BASE / 'certs/server.pem'))
    marker = secrets.token_hex(16)
    message = EmailMessage()
    message['From'] = 'sender@example.net'
    message['To'] = ADDRESS
    message['Subject'] = 'Isolated Mailbridge IMAP acceptance'
    message['X-Mailbridge-Pilot-ID'] = marker
    message.set_content('Synthetic test body')
    message.add_alternative(
        '<html><body><a href="https://example.net/">Pilot link</a></body></html>',
        subtype='html',
    )
    message.add_attachment(b'first synthetic attachment', maintype='application',
                           subtype='octet-stream', filename='one.bin')
    message.add_attachment(b'second synthetic attachment', maintype='application',
                           subtype='octet-stream', filename='two.bin')
    raw = message.as_bytes(policy=policy.SMTP)

    with smtplib.LMTP('127.0.0.1', LMTP_PORT, timeout=10) as delivery:
        assert delivery.sendmail('sender@example.net', [ADDRESS], raw) == {}

    with LocalTLS('localhost', IMAPS_PORT, ssl_context=context, timeout=10) as client:
        try:
            client.login(ADDRESS, 'incorrect-password')
            raise AssertionError('Dovecot accepted an incorrect password')
        except imaplib.IMAP4.error:
            pass
        client.login(ADDRESS, password)
        assert client.select('INBOX')[0] == 'OK'
        matches = search_marker(client, marker)
        assert len(matches) == 1, matches
        status, rows = client.fetch(matches[0], '(BODY.PEEK[])')
        assert status == 'OK', rows
        received = next(row[1] for row in rows if isinstance(row, tuple))
        assert received.endswith(raw), 'Original synthetic MIME changed'
        status, folders = client.list()
        assert status == 'OK', folders
        if not any(b'Projects' in folder for folder in folders):
            assert client.create('Projects')[0] == 'OK'
        assert client.store(matches[0], '+FLAGS', r'(\Seen)')[0] == 'OK'

    with LocalTLS('localhost', IMAPS_PORT, ssl_context=context, timeout=10) as client:
        client.login(ADDRESS, password)
        assert client.select('INBOX')[0] == 'OK'
        assert search_marker(client, marker) == matches
        status, rows = client.search(None, 'SEEN')
        assert status == 'OK', rows
        assert matches[0] in rows[0].split(), 'Read flag did not survive reconnect'

    with LocalTLS('localhost', IMAPS_PORT, ssl_context=context, timeout=10) as client:
        client.login(OTHER, other_password)
        assert client.select('INBOX')[0] == 'OK'
        assert search_marker(client, marker) == [], 'Message leaked across accounts'

    print('PASS: LMTP delivery, trusted test TLS, bad-password rejection, exact MIME '
          'round-trip, folder creation, persistent Seen state, and account separation.')


if __name__ == '__main__':
    main()
