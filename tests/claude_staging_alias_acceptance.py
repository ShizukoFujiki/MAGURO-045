#!/usr/bin/env python3
"""Verify an explicitly configured alias reaches its primary staging mailbox."""
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
MAILBASE = RUNTIME / 'dovecot-claude-staging'
ADDRESS = 'claude@hymecymeyseh.fun'
ALIAS = 'codex@hymecymeyseh.fun'  # Temporary test mapping only.
TOKEN_PATH = RUNTIME / 'imap-api-sidecar-claude.token'
TOKEN = TOKEN_PATH.read_text().strip()
sys.path.insert(0, str(ROOT / 'scripts'))
from poll_inbound import poll_once


class FakeArchive:
    def __init__(self, raw, metadata):
        self.key = 'pending/' + str(uuid.uuid4()) + '.eml'
        self.raw = raw
        self.metadata = metadata
        self.receipt = None

    def list_keys(self, *, prefix, cursor, limit):
        assert prefix == 'pending/' and cursor is None
        return {'keys': [{'name': self.key, 'metadata': self.metadata}], 'cursor': None}

    def get_value(self, key, *, missing_ok=False):
        if key == self.key:
            return self.raw
        receipt_key = 'processed/' + self.key.split('/')[-1].replace('.eml', '.json')
        if key == receipt_key and self.receipt is not None:
            return (json.dumps(self.receipt, sort_keys=True) + '\n').encode()
        if missing_ok:
            return None
        raise AssertionError('unexpected fake archive key')

    def get_metadata(self, key):
        assert key == self.key
        return self.metadata

    def put_receipt(self, key, receipt):
        assert key == self.key
        self.receipt = receipt


def start_alias_adapter():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    env = dict(os.environ)
    env.update({
        'MAILBRIDGE_DOVECOT_RUNTIME': str(MAILBASE),
        'MAILBRIDGE_API_TOKEN_FILE': str(TOKEN_PATH),
        'MAILBRIDGE_IMAP_ACCOUNT': ADDRESS,
        'MAILBRIDGE_IMAP_HOST': '127.0.0.1',
        'MAILBRIDGE_IMAP_TLS_NAME': 'localhost',
        'MAILBRIDGE_IMAP_PASSWORD_FILE': str(MAILBASE / 'claude-password'),
        'MAILBRIDGE_IMAP_CA_FILE': str(MAILBASE / 'certs/server.pem'),
        'MAILBRIDGE_IMAPS_PORT': '19994',
        'MAILBRIDGE_IMAP_API_PORT': str(port),
        'MAILBRIDGE_IMAP_ALIASES': ALIAS,
    })
    process = subprocess.Popen([sys.executable, str(ROOT / 'scripts/imap_api_sidecar.py')],
                               env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               text=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(100):
        if process.poll() is not None:
            error = process.stderr.read()
            raise RuntimeError('Temporary alias adapter failed to start: ' + error[-500:])
        request = urllib.request.Request(url + '/v1/health', headers={
            'Authorization': 'Bearer ' + TOKEN, 'X-Mailbridge-Account': ALIAS,
        })
        try:
            with opener.open(request, timeout=1) as response:
                health = json.loads(response.read())
            assert 'mailbox-aliases' in health['features']
            return process, url, port
        except (urllib.error.URLError, TimeoutError):
            time.sleep(.05)
    process.terminate()
    process.wait(timeout=5)
    raise RuntimeError('Temporary alias adapter did not become healthy')


def main():
    now = datetime.now(timezone.utc)
    marker = secrets.token_hex(12)
    message = EmailMessage()
    message['From'] = 'sender@example.net'
    message['To'] = ALIAS
    message['Subject'] = 'Temporary staging alias check ' + marker
    message['Date'] = now.strftime('%a, %d %b %Y %H:%M:%S +0000')
    message['Message-ID'] = '<' + secrets.token_hex(12) + '@example.net>'
    message['Received'] = 'from mx.example.net by cloudflare-email.net (cloudflare)'
    message['Authentication-Results'] = (
        'mx.cloudflare.net; dmarc=pass header.from=example.net; '
        'spf=pass smtp.mailfrom=sender@example.net')
    message.set_content('Synthetic message addressed to a test-only alias.')
    raw = message.as_bytes(policy=policy.SMTP)
    source_key = hashlib.sha256(raw).hexdigest()
    metadata = {'envelopeFrom': 'sender@example.net', 'envelopeTo': ALIAS,
                'receivedAt': now.isoformat()}
    archive = FakeArchive(raw, metadata)
    process, url, port = start_alias_adapter()
    try:
        routes = {ALIAS: {'url': url, 'token': TOKEN}}
        route_config = {ALIAS: {'url': url, 'token_file': str(TOKEN_PATH)}}
        with tempfile.TemporaryDirectory(prefix='claude-alias-acceptance-', dir=RUNTIME) as directory:
            result = poll_once(archive, Path(directory) / 'spool', set(),
                now - timedelta(days=1), url, TOKEN, sender_policy='authenticated',
                import_backend='dovecot-imap-api', mailbox_routes=routes,
                mailbox_route_config=route_config, refresh=True)
            assert result['imported'] == 1 and result['errors'] == 0, result
            assert archive.receipt and archive.receipt['recipient'] == ALIAS
            assert archive.receipt['source_key'] == source_key

        client_config = Path(RUNTIME) / 'claude-staging-alias-client.json'
        client_config.write_text(json.dumps({'address': ALIAS, 'url': url,
                                             'ssh': '', 'server_port': port}))
        try:
            env = {**os.environ, 'MAILBRIDGE_TOKEN': TOKEN}
            result = subprocess.run([sys.executable, str(ROOT / 'clients/mailbridge.py'),
                '--config', str(client_config), 'inbox'], env=env, capture_output=True,
                text=True, timeout=20)
            assert result.returncode == 0, result.stderr
            assert marker in result.stdout and ALIAS in result.stdout
        finally:
            client_config.unlink(missing_ok=True)
        print('PASS: the temporary alias route imported to Claude’s Maildir, verified and '
              'acknowledged once, and was visible when the client logged in as that alias.')
    finally:
        process.terminate()
        process.wait(timeout=5)


if __name__ == '__main__':
    main()
