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
            # Exercise production's C API default plus an isolated Dovecot pilot.
            # The alias resolves to the Auroraixion route before default fallback.
            pilot = {
                OWNER: {'recipient': OWNER, 'url': url, 'token': token,
                        'not_before': (now - timedelta(days=1)).isoformat()},
                # This deliberately unreachable pilot proves Robinhood cannot select
                # the other account's route.
                OTHER: {'recipient': OTHER, 'url': f'http://127.0.0.1:{free_port()}',
                        'token': 'unused',
                        'not_before': (now - timedelta(days=1)).isoformat()},
            }
            with tempfile.TemporaryDirectory(prefix='spool-', dir=directory) as spool_dir:
                spool = Path(spool_dir)
                def poll():
                    return poll_once(archive, spool, set(), now - timedelta(days=1),
                        url, token, sender_policy='authenticated', refresh=True,
                        import_backend='c-api', pilot=pilot)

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

                # A verified legacy C API receipt must still recover its normal
                # acknowledgment through the default endpoint when no pilot matches.
                from unittest.mock import patch
                from poll_inbound import poll_once as run_poll
                legacy_metadata = {**metadata, 'envelopeTo': OTHER}
                legacy = FakeArchive(raw, legacy_metadata)
                legacy.receipt = {'version': 1, 'state': 'imported', 'key': legacy.key,
                    'source_key': source_key, 'message_id': '1' * 32, 'recipient': OTHER}
                legacy_spool = Path(spool_dir) / 'legacy'
                legacy_spool.mkdir(mode=0o700)
                local_eml = legacy_spool / legacy.key.split('/')[-1]
                local_eml.write_bytes(raw)
                local_eml.chmod(0o600)
                with patch('poll_inbound.acknowledge') as ack:
                    recovered = run_poll(legacy, legacy_spool, set(), now - timedelta(days=1),
                        'http://127.0.0.1:8787', 'legacy-c-token', sender_policy='authenticated',
                        refresh=True, import_backend='c-api', pilot=pilot)
                assert recovered['processed'] == 1 and recovered['errors'] == 0, recovered
                assert ack.call_args.args[3:] == ('http://127.0.0.1:8787', 'legacy-c-token'), ack.call_args

            print('PASS: production C-default pilot routing sent Robinhood to Auroraixion '
                  'Dovecot only, retry created no duplicate, acknowledgment followed '
                  'verified IMAP readback, and an existing legacy C API acknowledgment '
                  'still used its default route.')
        finally:
            if adapter:
                adapter.terminate()
                adapter.wait(timeout=5)
            dovecot.terminate()
            dovecot.wait(timeout=10)


if __name__ == '__main__':
    main()
