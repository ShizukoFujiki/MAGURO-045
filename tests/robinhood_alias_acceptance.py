#!/usr/bin/env python3
"""Verify Robinhood routes to isolated Auroraixion Dovecot storage exactly once."""
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
import hashlib
import imaplib
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
OWNER = 'auroraixion@hymecymeyseh.fun'
ALIAS = 'robinhood@hymecymeyseh.fun'
OTHER = 'maildev@hymecymeyseh.fun'
sys.path.insert(0, str(ROOT / 'scripts'))
from poll_inbound import poll_once


class FakeArchive:
    def __init__(self, raw, metadata):
        self.key = 'pending/' + str(uuid.uuid4()) + '.eml'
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
        receipt_key = 'processed/' + self.key.split('/')[-1].replace('.eml', '.json')
        if key == receipt_key and self.receipt is not None:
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
            raise RuntimeError('synthetic acknowledgment interruption')
        self.receipt = receipt


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_for_port(process, port, label):
    for _ in range(160):
        if process.poll() is not None:
            detail = process.stderr.read()[-500:] if process.stderr else ''
            raise RuntimeError(f'{label} exited before startup: {detail}')
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=.2):
                return
        except OSError:
            time.sleep(.05)
    raise RuntimeError(f'{label} did not open its loopback port')


def start_adapter(env, account, token, alias, port):
    process = subprocess.Popen([sys.executable, str(ROOT / 'scripts/imap_api_sidecar.py')],
                               env=env, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, text=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(160):
        if process.poll() is not None:
            raise RuntimeError('Dovecot adapter exited before startup: ' + process.stderr.read()[-500:])
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/v1/health', headers={
                'Authorization': 'Bearer ' + token,
                'X-Mailbridge-Account': alias or account,
            })
        try:
            with opener.open(request, timeout=1) as response:
                health = json.loads(response.read())
            if alias:
                assert 'mailbox-aliases' in health['features']
            return process
        except (urllib.error.URLError, TimeoutError):
            time.sleep(.05)
    raise RuntimeError('Dovecot adapter did not become healthy')


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname='localhost')


def source_count(port, password_file, ca_file, source_key):
    context = ssl.create_default_context(cafile=str(ca_file))
    with LocalTLS('localhost', port, ssl_context=context, timeout=10) as client:
        client.login(OWNER, password_file.read_text().strip())
        assert client.select('INBOX', readonly=True)[0] == 'OK'
        status, rows = client.search(None, 'HEADER', 'X-Mailbridge-Source-Key', source_key)
        assert status == 'OK', rows
        return len(rows[0].split())


def main():
    now = datetime.now(timezone.utc)
    message = EmailMessage()
    message['From'] = 'sender@example.net'
    message['To'] = ALIAS
    message['Subject'] = 'Synthetic Robinhood alias routing acceptance'
    message['Date'] = now.strftime('%a, %d %b %Y %H:%M:%S +0000')
    message['Message-ID'] = '<' + secrets.token_hex(12) + '@example.net>'
    message['Received'] = 'from mx.example.net by cloudflare-email.net (cloudflare)'
    message['Authentication-Results'] = (
        'mx.cloudflare.net; dmarc=pass header.from=example.net; '
        'spf=pass smtp.mailfrom=sender@example.net')
    message.set_content('Synthetic alias routing test. No Internet email is sent.')
    raw = message.as_bytes(policy=policy.SMTP)
    source_key = hashlib.sha256(raw).hexdigest()
    metadata = {'envelopeFrom': 'sender@example.net', 'envelopeTo': ALIAS,
                'receivedAt': now.isoformat()}
    archive = FakeArchive(raw, metadata)

    # Dovecot's Unix sockets have short filesystem path limits.
    with tempfile.TemporaryDirectory(prefix='mb-') as directory:
        base = Path(directory) / 'dovecot'
        imaps_port, lmtp_port, api_port = free_port(), free_port(), free_port()
        dovecot_env = {**os.environ,
            'MAILBRIDGE_DOVECOT_RUNTIME': str(base),
            'MAILBRIDGE_IMAP_ACCOUNT': OWNER,
            'MAILBRIDGE_IMAPS_PORT': str(imaps_port),
            'MAILBRIDGE_LMTP_PORT': str(lmtp_port),
        }
        dovecot = subprocess.Popen([sys.executable,
            str(ROOT / 'scripts/dovecot_claude_staging.py')], env=dovecot_env,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        adapter = None
        try:
            wait_for_port(dovecot, imaps_port, 'isolated Dovecot')
            token = secrets.token_urlsafe(32)
            token_file = Path(directory) / 'api.token'
            token_file.write_text(token + '\n')
            token_file.chmod(0o600)
            adapter_env = {**os.environ,
                'MAILBRIDGE_DOVECOT_RUNTIME': str(base),
                'MAILBRIDGE_API_TOKEN_FILE': str(token_file),
                'MAILBRIDGE_IMAP_ACCOUNT': OWNER,
                'MAILBRIDGE_IMAP_ALIASES': ALIAS,
                'MAILBRIDGE_IMAP_HOST': '127.0.0.1',
                'MAILBRIDGE_IMAP_TLS_NAME': 'localhost',
                'MAILBRIDGE_IMAP_PASSWORD_FILE': str(base / 'auroraixion-password'),
                'MAILBRIDGE_IMAP_CA_FILE': str(base / 'certs/server.pem'),
                'MAILBRIDGE_IMAPS_PORT': str(imaps_port),
                'MAILBRIDGE_IMAP_API_PORT': str(api_port),
            }
            adapter = start_adapter(adapter_env, OWNER, token, ALIAS, api_port)
            url = f'http://127.0.0.1:{api_port}'
            routes = {
                OWNER: {'url': url, 'token': token},
                # This deliberately unreachable route proves the alias cannot
                # be sent to the other pilot mailbox.
                OTHER: {'url': f'http://127.0.0.1:{free_port()}', 'token': 'unused'},
            }
            route_config = {
                OWNER: {'url': url, 'token_file': str(token_file)},
                OTHER: {'url': routes[OTHER]['url'], 'token_file': str(token_file)},
            }
            with tempfile.TemporaryDirectory(prefix='spool-', dir=directory) as spool_dir:
                spool = Path(spool_dir)
                def poll():
                    return poll_once(archive, spool, set(), now - timedelta(days=1),
                        url, token, sender_policy='authenticated', refresh=True,
                        import_backend='dovecot-imap-api', mailbox_routes=routes,
                        mailbox_route_config=route_config)

                first = poll()
                assert first['errors'] == 1 and archive.receipt is None, first
                assert source_count(imaps_port, base / 'auroraixion-password',
                                    base / 'certs/server.pem', source_key) == 1

                second = poll()
                assert second['imported'] == 1 and second['errors'] == 0, second
                assert archive.receipt['recipient'] == OWNER
                assert archive.receipt['source_key'] == source_key
                assert source_count(imaps_port, base / 'auroraixion-password',
                                    base / 'certs/server.pem', source_key) == 1

                third = poll()
                assert third['processed'] == 1 and third['imported'] == 0, third
                assert source_count(imaps_port, base / 'auroraixion-password',
                                    base / 'certs/server.pem', source_key) == 1

            print('PASS: Robinhood was routed to Auroraixion Dovecot, the Maildev route '
                  'was not selected, retry created no duplicate, and acknowledgment '
                  'followed verified IMAP readback.')
        finally:
            if adapter:
                adapter.terminate()
                adapter.wait(timeout=5)
            dovecot.terminate()
            dovecot.wait(timeout=10)


if __name__ == '__main__':
    main()
