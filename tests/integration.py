"""Exercise the real HTTP server and filesystem, using only Python's stdlib."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import sys
import io
from contextlib import redirect_stdout
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clients"))
from mailbridge import Client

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
        print('PASS: authentication, messages, binary attachments, replacement, restart persistence, malformed requests, permissions, exclusive lock, addressed mail, terminal clients, replies, legacy compatibility')
    finally:
        proc.terminate()
        proc.wait(timeout=7)
        proc.stderr.close()
