#!/usr/bin/env python3
"""Verify Dovecot outbound state with a blocking fake sendmail executable."""
import json
from email import policy
from email.parser import BytesParser
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
MAILBASE = RUNTIME / 'dovecot-claude-staging'
ADDRESS = 'claude@hymecymeyseh.fun'
TOKEN_PATH = RUNTIME / 'imap-api-sidecar-claude.token'
TOKEN = TOKEN_PATH.read_text().strip()
FAKE_SENDMAIL = '''#!/usr/bin/env python3
import json, os, pathlib, sys, time
base = pathlib.Path(os.environ['FAKE_SENDMAIL_DIR'])
(base / 'message.eml').write_bytes(sys.stdin.buffer.read())
with (base / 'calls.jsonl').open('a') as calls:
    calls.write(json.dumps(sys.argv[1:]) + '\\n')
(base / 'started').touch()
deadline = time.monotonic() + 15
while not (base / 'release').exists() and time.monotonic() < deadline:
    time.sleep(0.02)
sys.exit(0 if (base / 'release').exists() else 1)
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def client(config, *args, timeout=30):
    env = {**os.environ, 'MAILBRIDGE_TOKEN': TOKEN}
    return subprocess.run([sys.executable, str(ROOT / 'clients/mailbridge.py'),
        '--config', str(config), *args], env=env, capture_output=True,
        text=True, timeout=timeout)


def main():
    with tempfile.TemporaryDirectory(prefix='claude-outbound-acceptance-', dir=RUNTIME) as name:
        work = Path(name)
        fake_dir = work / 'fake-sendmail'
        fake_dir.mkdir(mode=0o700)
        fake = work / 'sendmail'
        fake.write_text(FAKE_SENDMAIL)
        fake.chmod(0o700)
        api_port = free_port()
        env = {**os.environ,
            'MAILBRIDGE_DOVECOT_RUNTIME': str(MAILBASE),
            'MAILBRIDGE_API_TOKEN_FILE': str(TOKEN_PATH),
            'MAILBRIDGE_IMAP_ACCOUNT': ADDRESS,
            'MAILBRIDGE_IMAP_HOST': '127.0.0.1',
            'MAILBRIDGE_IMAP_TLS_NAME': 'localhost',
            'MAILBRIDGE_IMAP_PASSWORD_FILE': str(MAILBASE / 'claude-password'),
            'MAILBRIDGE_IMAP_CA_FILE': str(MAILBASE / 'certs/server.pem'),
            'MAILBRIDGE_IMAPS_PORT': '19994',
            'MAILBRIDGE_IMAP_API_PORT': str(api_port),
            'MAILBRIDGE_ENABLE_OUTBOUND': '1',
            'MAILBRIDGE_SENDMAIL_PATH': str(fake),
            'FAKE_SENDMAIL_DIR': str(fake_dir),
        }
        adapter = subprocess.Popen([sys.executable, str(ROOT / 'scripts/imap_api_sidecar.py')],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = f'http://127.0.0.1:{api_port}'
        try:
            for _ in range(100):
                if adapter.poll() is not None:
                    raise RuntimeError('Temporary outbound adapter failed: ' + adapter.stderr.read()[-500:])
                request = urllib.request.Request(url + '/v1/health', headers={
                    'Authorization': 'Bearer ' + TOKEN, 'X-Mailbridge-Account': ADDRESS})
                try:
                    with opener.open(request, timeout=1) as response:
                        health = json.loads(response.read())
                    assert 'postfix-outbound' in health['features']
                    break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(.05)
            else:
                raise RuntimeError('Temporary outbound adapter did not become healthy')

            config = work / 'client.json'
            config.write_text(json.dumps({'address': ADDRESS, 'url': url, 'ssh': '',
                                          'server_port': api_port}))
            attachment = work / 'synthetic.bin'
            attachment.write_bytes(b'fake-sendmail acceptance attachment')
            marker = str(os.getpid())
            sending = subprocess.Popen([sys.executable, str(ROOT / 'clients/mailbridge.py'),
                '--config', str(config), 'send', 'recipient@example.net', '--subject',
                'Outbound acceptance ' + marker, '--body', 'Synthetic fake queue handoff.',
                '--file', str(attachment), '--internet'],
                env={**os.environ, 'MAILBRIDGE_TOKEN': TOKEN}, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True)
            try:
                for _ in range(400):
                    if (fake_dir / 'started').exists():
                        break
                    if sending.poll() is not None:
                        _, error = sending.communicate(timeout=2)
                        raise RuntimeError('Client submission failed: ' + error.strip())
                    time.sleep(.025)
                else:
                    raise RuntimeError('Fake sendmail was not invoked')
                listing = client(config, 'all')
                assert listing.returncode == 0, listing.stderr
                match = re.search(r'Outbound acceptance ' + re.escape(marker)
                                  + r'.*?\n\s+([a-f0-9]{32})', listing.stdout, re.S)
                if not match:
                    raise RuntimeError('Could not resolve the in-flight message: ' + listing.stdout)
                message_id = match.group(1)
                attempted = client(config, 'delivery-status', message_id)
                assert attempted.returncode == 0, attempted.stderr
                assert json.loads(attempted.stdout)['status'] == 'attempted', attempted.stdout
            finally:
                (fake_dir / 'release').touch()
            stdout, stderr = sending.communicate(timeout=20)
            assert sending.returncode == 0, stderr or stdout
            queued = client(config, 'delivery-status', message_id)
            assert queued.returncode == 0 and json.loads(queued.stdout)['status'] == 'queued'
            duplicate = client(config, 'deliver', message_id)
            assert duplicate.returncode != 0 and 'HTTP 409' in duplicate.stderr, duplicate.stderr
            calls = [json.loads(line) for line in (fake_dir / 'calls.jsonl').read_text().splitlines()]
            assert calls == [['-i', '-f', ADDRESS, 'recipient@example.net']]
            message = BytesParser(policy=policy.default).parsebytes((fake_dir / 'message.eml').read_bytes())
            assert message['From'] == ADDRESS and message['To'] == 'recipient@example.net'
            assert str(message['Subject']) == 'Outbound acceptance ' + marker
            for internal_header in ('X-Mailbridge-Pilot-ID', 'X-Mailbridge-Source-Key',
                                    'X-Mailbridge-Envelope-To'):
                assert message.get(internal_header) is None, internal_header
            files = [part for part in message.walk() if part.get_filename()]
            assert len(files) == 1 and files[0].get_payload(decode=True) == attachment.read_bytes()
            assert (fake_dir / 'started').exists()
            print('PASS: fake sendmail observed the authenticated draft and attachment; Outbox '
                  'reported attempted before queue acceptance; success moved it to Sent; retry '
                  'was rejected without a second sendmail invocation.')
        finally:
            adapter.terminate()
            adapter.wait(timeout=5)


if __name__ == '__main__':
    main()
