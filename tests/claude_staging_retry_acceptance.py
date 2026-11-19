#!/usr/bin/env python3
"""Exercise inbound import retry/ack ordering against the isolated Claude mailbox.

Uses an in-process fake archive client and the loopback-only staging API. No
Cloudflare or production service is contacted.
"""
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email import policy
import hashlib
import imaplib
import json
from pathlib import Path
import secrets
import socket
import ssl
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from poll_inbound import poll_once

RUNTIME = ROOT / '.runtime'
MAILBASE = RUNTIME / 'dovecot-claude-staging'
ADDRESS = 'claude@hymecymeyseh.fun'
URL = 'http://127.0.0.1:8790'
TOKEN = (RUNTIME / 'imap-api-sidecar-claude.token').read_text().strip()
ROUTES = {ADDRESS: {'url': URL, 'token': TOKEN}}
ROUTE_CONFIG = {ADDRESS: {'url': URL,
                          'token_file': str(RUNTIME / 'imap-api-sidecar-claude.token')}}


class FakeArchive:
    def __init__(self, raw, metadata, name):
        self.key = 'pending/' + name + '.eml'
        self.raw = raw
        self.metadata = metadata
        self.receipt = None
        self.fail_receipt_once = True

    def list_keys(self, *, prefix, cursor, limit):
        assert prefix == 'pending/' and cursor is None
        return {'keys': [{'name': self.key, 'metadata': self.metadata}], 'cursor': None}

    def get_value(self, key, *, missing_ok=False):
        if key == self.key:
            return self.raw
        if self.receipt is not None and key == 'processed/' + self.key.split('/')[-1].replace('.eml', '.json'):
            return (json.dumps(self.receipt, sort_keys=True) + '\n').encode()
        if missing_ok:
            return None
        raise AssertionError('unexpected archive key')

    def get_metadata(self, key):
        assert key == self.key
        return self.metadata

    def put_receipt(self, key, receipt):
        assert key == self.key
        if self.fail_receipt_once:
            self.fail_receipt_once = False
            raise RuntimeError('synthetic receipt write interruption')
        self.receipt = receipt


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname='localhost')


def marker_count(marker):
    context = ssl.create_default_context(cafile=str(MAILBASE / 'certs/server.pem'))
    password = (MAILBASE / 'claude-password').read_text().strip()
    with LocalTLS('localhost', 19994, ssl_context=context, timeout=10) as client:
        client.login(ADDRESS, password)
        assert client.select('INBOX')[0] == 'OK'
        status, rows = client.search(None, 'HEADER', 'X-Mailbridge-Source-Key', marker)
        assert status == 'OK', rows
        return len(rows[0].split())


def main():
    now = datetime.now(timezone.utc)
    message = EmailMessage()
    message['From'] = 'sender@example.net'
    message['To'] = ADDRESS
    message['Subject'] = 'Synthetic staging retry acceptance'
    message['Date'] = now.strftime('%a, %d %b %Y %H:%M:%S +0000')
    message['Message-ID'] = '<' + secrets.token_hex(12) + '@example.net>'
    message['Received'] = 'from mx.example.net by cloudflare-email.net (cloudflare)'
    message['Authentication-Results'] = (
        'mx.cloudflare.net; dmarc=pass header.from=example.net; '
        'spf=pass smtp.mailfrom=sender@example.net')
    message.set_content('Synthetic retry verification body')
    message.add_attachment(b'staging attachment bytes', maintype='application',
                           subtype='octet-stream', filename='retry.bin')
    raw = message.as_bytes(policy=policy.SMTP)
    source_key = hashlib.sha256(raw).hexdigest()
    metadata = {'envelopeFrom': 'sender@example.net', 'envelopeTo': ADDRESS,
                'receivedAt': now.isoformat()}
    archive = FakeArchive(raw, metadata, str(uuid.uuid4()))
    with tempfile.TemporaryDirectory(prefix='claude-retry-acceptance-', dir=RUNTIME) as directory:
        spool = Path(directory) / 'spool'

        def poll(client=archive, path=spool):
            return poll_once(client, path, set(), now - timedelta(days=1), URL, TOKEN,
                             sender_policy='authenticated',
                             import_backend='dovecot-imap-api', mailbox_routes=ROUTES,
                             mailbox_route_config=ROUTE_CONFIG, refresh=True)

        first = poll()
        assert first['errors'] == 1 and archive.receipt is None, first
        assert marker_count(source_key) == 1, 'first import was not visible exactly once'

        second = poll()
        assert second['imported'] == 1 and second['errors'] == 0, second
        assert archive.receipt is not None
        assert archive.receipt['source_key'] == source_key
        assert marker_count(source_key) == 1, 'retry created a duplicate message'

        third = poll()
        assert third['processed'] == 1 and third['imported'] == 0, third
        assert marker_count(source_key) == 1

        local_receipt = spool / (archive.key.split('/')[-1].replace('.eml', '.ack.json'))
        local_receipt.unlink()
        recovery = poll()
        assert recovery['processed'] == 1 and local_receipt.exists(), recovery
        assert marker_count(source_key) == 1

        unrouted = EmailMessage()
        unrouted['From'] = 'sender@example.net'
        unrouted['To'] = 'auroraixion@hymecymeyseh.fun'
        unrouted['Subject'] = 'Unrouted staging acceptance'
        unrouted['Date'] = now.strftime('%a, %d %b %Y %H:%M:%S +0000')
        unrouted['Message-ID'] = '<' + secrets.token_hex(12) + '@example.net>'
        unrouted['Received'] = 'from mx.example.net by cloudflare-email.net (cloudflare)'
        unrouted['Authentication-Results'] = (
            'mx.cloudflare.net; dmarc=pass header.from=example.net; '
            'spf=pass smtp.mailfrom=sender@example.net')
        unrouted.set_content('Must remain pending without an Auroraixion route.')
        unrouted_raw = unrouted.as_bytes(policy=policy.SMTP)
        unrouted_archive = FakeArchive(unrouted_raw,
            {'envelopeFrom': 'sender@example.net',
             'envelopeTo': 'auroraixion@hymecymeyseh.fun',
             'receivedAt': now.isoformat()}, str(uuid.uuid4()))
        result = poll(unrouted_archive, Path(directory) / 'unrouted-spool')
        assert result['held'] == 1 and result['imported'] == 0, result
        assert unrouted_archive.receipt is None
        held = next((Path(directory) / 'unrouted-spool').glob('*.screen.json'))
        assert json.loads(held.read_text())['reason'] == 'no-mailbox-route'
        print('PASS: failed acknowledgment left the original pending; retry reused one '
              'staging message, wrote acknowledgment after verification, and recovered '
              'a missing local receipt without duplication.')


if __name__ == '__main__':
    main()
