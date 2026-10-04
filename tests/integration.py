"""Exercise the real HTTP server and filesystem, using only Python's stdlib."""
import http.client
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import sys
import urllib.parse
import io
from contextlib import redirect_stdout
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clients"))
from mailbridge import Client
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from import_eml import import_message, parse_eml
from fetch_inbound import fetch_pending

ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'integration-test-token-0123456789abcdef'

with tempfile.TemporaryDirectory(prefix='test-', dir=ROOT / 'build') as tmp:
    data = Path(tmp) / 'data'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]

    def request(method, path, body=None, auth=TOKEN, extra=None):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=7)
        headers = {} if auth is None else {'Authorization': f'Bearer {auth}'}
        headers.update(extra or {})
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        result = response.status, response.read()
        conn.close()
        return result

    def start():
        proc = subprocess.Popen([str(ROOT / 'build/mailbridge'), str(data), str(port)],
                                env={**os.environ, 'MAILBRIDGE_TOKEN': TOKEN},
                                stderr=subprocess.PIPE)
        for _ in range(100):
            if proc.poll() is not None:
                raise AssertionError(proc.stderr.read().decode())
            try:
                if request('GET', '/v1/health')[0] == 200:
                    return proc
            except OSError:
                time.sleep(.02)
        proc.terminate()
        proc.wait(timeout=7)
        raise AssertionError('Server did not start')

    def raw(headers, expected):
        with socket.create_connection(('127.0.0.1', port), timeout=7) as sock:
            sock.sendall(headers.encode())
            response = sock.recv(4096)
            assert response.split()[1] == str(expected).encode(), response

    proc = start()
    try:
        assert request('GET', '/v1/messages', auth=None)[0] == 401
        assert request('POST', '/v1/messages', b'no', auth='wrong')[0] == 401
        assert request('GET', '/v1/messages') == (200, b'[]')
        message = 'Hello Auroraixion — hello Codex!'.encode()
        status, result = request('POST', '/v1/messages', message)
        assert status == 201
        mid = json.loads(result)['id']
        path = '/v1/messages/' + mid
        assert request('GET', path) == (200, message)
        assert json.loads(request('GET', '/v1/messages')[1]) == [mid]
        assert request('GET', path + '/attachment')[0] == 404
        binary = bytes(range(256)) * 4096
        assert request('PUT', path + '/attachment', binary)[0] == 204
        assert request('GET', path + '/attachment') == (200, binary)
        assert request('GET', '/v1/messages/../../etc/passwd')[0] == 404
        assert request('DELETE', path)[0] == 405
        assert request('GET', '/v1/messages/' + '0' * 32)[0] == 404
        prefix = f'POST /v1/messages HTTP/1.1\r\nAuthorization: Bearer {TOKEN}\r\n'
        raw(prefix + 'Content-Length: 1\r\nContent-Length: 1\r\n\r\nx', 400)
        raw(prefix + 'Content-Length: -1\r\n\r\n', 400)
        raw(prefix + 'Content-Length: 16777217\r\n\r\n', 413)
        raw(prefix + 'Transfer-Encoding: chunked\r\n\r\n', 400)
        raw(prefix + '\r\n', 411)
        assert (data.stat().st_mode & 0o777) == 0o700
        assert ((data / mid / 'body').stat().st_mode & 0o777) == 0o600
        duplicate = subprocess.run([str(ROOT / 'build/mailbridge'), str(data), str(port)],
                                   env={**os.environ, 'MAILBRIDGE_TOKEN': TOKEN},
                                   capture_output=True, timeout=5)
        assert duplicate.returncode != 0 and b'locked' in duplicate.stderr
        proc.terminate()
        proc.wait(timeout=7)
        proc = start()
        assert request('GET', path) == (200, message)
        assert request('GET', path + '/attachment') == (200, binary)
        assert request('PUT', path + '/attachment', b'replaced')[0] == 204
        assert request('GET', path + '/attachment') == (200, b'replaced')
        assert request('PUT', path + '/attachment', b'')[0] == 204
        assert request('GET', path + '/attachment') == (200, b'')
        # Real clients exchange addressed mail, replies, Unicode, and binary files.
        config = {'address': 'auroraixion@hymecymeyseh.fun', 'url': f'http://127.0.0.1:{port}'}
        alice = Client(config, TOKEN)
        bot = Client({**config, 'address': 'codex@hymecymeyseh.fun'}, TOKEN)
        upload = Path(tmp) / 'document ü.bin'
        upload.write_bytes(binary)
        with redirect_stdout(io.StringIO()):
            original = alice.send(bot.address, 'Résumé "draft"', 'Please review — thanks!', str(upload))
            inbox = bot.listing('inbox')
            assert len(inbox) == 1 and inbox[0]['id'] == original
            assert bot.resolve('1') == original
            assert alice.listing('inbox') == []
            reply = bot.reply('1', 'Reviewed. Here is the result.', str(upload))
            assert bot.metadata(reply)['reply_to'] == original
            assert alice.listing('inbox')[0]['id'] == reply
            assert alice.listing('sent')[0]['id'] == original
            downloaded = Path(tmp) / 'received.bin'
            alice.download(reply, downloaded)
            assert downloaded.read_bytes() == binary
            try:
                alice.download(reply, downloaded)
                raise AssertionError('download overwrote an existing file')
            except FileExistsError:
                pass
        # Import a raw Internet-style MIME message through the same private API.
        eml = (b'From: External Person <sender@example.net>\r\n'
               b'To: codex@hymecymeyseh.fun\r\n'
               b'Subject: =?utf-8?b?UsOpc3Vtw6k=?=\r\n'
               b'MIME-Version: 1.0\r\n'
               b'Content-Type: multipart/mixed; boundary="mb-test"\r\n\r\n'
               b'--mb-test\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n'
               b'Please inspect this file.\r\n'
               b'--mb-test\r\nContent-Type: application/octet-stream\r\n'
               b'Content-Disposition: attachment; filename="sample.bin"\r\n'
               b'Content-Transfer-Encoding: base64\r\n\r\n'
               + base64.b64encode(binary) + b'\r\n--mb-test--\r\n')
        parsed = parse_eml(eml, bot.address)
        assert parsed['from'] == 'sender@example.net'
        assert parsed['subject'] == 'Résumé'
        assert parsed['body'] == b'Please inspect this file.'
        assert parsed['filename'] == 'sample.bin' and parsed['attachment'] == binary
        eml_path = Path(tmp) / 'incoming.eml'
        eml_path.write_bytes(eml)
        imported = import_message(eml_path, bot.address, f'http://127.0.0.1:{port}', TOKEN)
        assert bot.metadata(imported)['to'] == bot.address
        assert bot.metadata(imported)['from'] == 'sender@example.net'
        assert urllib.parse.unquote(bot.metadata(imported)['subject']) == 'Résumé'
        assert request('GET', f'/v1/messages/{imported}')[1] == parsed['body']
        assert request('GET', f'/v1/messages/{imported}/attachment')[1] == binary
        before_retry = json.loads(request('GET', '/v1/messages')[1])
        proc.terminate()
        proc.wait(timeout=7)
        proc = start()
        retried = import_message(eml_path, bot.address, f'http://127.0.0.1:{port}', TOKEN)
        assert retried == imported
        assert json.loads(request('GET', '/v1/messages')[1]) == before_retry
        two_files = eml.replace(b'--mb-test--', b'--mb-test\r\nContent-Type: application/octet-stream\r\nContent-Disposition: attachment; filename="second.bin"\r\n\r\nsecond\r\n--mb-test--')
        try:
            parse_eml(two_files, bot.address)
            raise AssertionError('multiple attachments must not be silently dropped')
        except ValueError as exc:
            assert 'one attachment' in str(exc)
        # Cloudflare KV poller copies to a private review spool and retains KV values.
        class FakeKV:
            def __init__(self):
                self.gets = 0
                self.pages = 0
            def list_keys(self, *, prefix, cursor, limit):
                self.pages += 1
                if cursor:
                    return {'keys': [], 'cursor': None}
                return {'keys': [
                    {'name': 'pending/01234567-89ab-cdef-0123-456789abcdef.eml',
                     'metadata': {'envelopeFrom': 'sender@example.net', 'envelopeTo': bot.address,
                                  'state': 'pending-review', 'etag': 'tag'}},
                    {'name': 'pending/not-a-message', 'metadata': {}},
                ], 'cursor': 'next'}
            def get_value(self, key):
                self.gets += 1
                assert key == 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'
                return eml
        review_spool = Path(tmp) / 'review'
        fake_kv = FakeKV()
        copied = fetch_pending(fake_kv, review_spool)
        assert len(copied) == 1 and copied[0][0].read_bytes() == eml
        assert (review_spool / '01234567-89ab-cdef-0123-456789abcdef.json').exists()
        assert review_spool.stat().st_mode & 0o777 == 0o700
        assert fetch_pending(fake_kv, review_spool) == []
        assert fake_kv.gets == 1 and fake_kv.pages == 4
        assert request('POST', '/v1/messages', b'bad', extra={'X-Mailbridge-To': bot.address})[0] == 400
        assert request('POST', '/v1/messages', b'bad', extra={
            'X-Mailbridge-From': alice.address, 'X-Mailbridge-To': bot.address,
            'X-Mailbridge-Reply-To': '0' * 32})[0] == 404
        raw(prefix + 'X-Mailbridge-To: a@b\r\nX-Mailbridge-To: c@d\r\nContent-Length: 0\r\n\r\n', 400)
        # A pre-metadata message remains accessible in the explicit all view.
        (data / mid / 'metadata').unlink()
        with redirect_stdout(io.StringIO()):
            legacy = [m for m in alice.listing('all') if m['id'] == mid][0]
            assert legacy['from_legacy']
        # Exercise the executable client and interactive mailbox numbers.
        cfg = Path(tmp) / 'client.json'
        cfg.write_text(json.dumps(config), encoding='utf-8-sig')
        command = [sys.executable, str(ROOT / 'clients/mailbridge.py'), '--config', str(cfg)]
        cli = subprocess.run(command + ['shell'], input='inbox\nread 1\nquit\n',
                             text=True, capture_output=True,
                             env={**os.environ, 'MAILBRIDGE_TOKEN': TOKEN}, timeout=15)
        assert cli.returncode == 0, cli.stderr
        assert 'Reviewed. Here is the result.' in cli.stdout
        assert 'Re: Résumé "draft"' in cli.stdout
        # Metadata survives a server restart alongside the attachment.
        proc.terminate()
        proc.wait(timeout=7)
        proc.stderr.close()
        proc = start()
        assert bot.metadata(reply)['reply_to'] == original
        assert request('GET', f'/v1/messages/{reply}/attachment') == (200, binary)
        print('PASS: authentication, messages, binary attachments, replacement, restart persistence, malformed requests, permissions, exclusive lock, addressed mail, terminal clients, replies, MIME inbound import, private KV review spool, legacy compatibility')
    finally:
        proc.terminate()
        proc.wait(timeout=7)
        proc.stderr.close()
