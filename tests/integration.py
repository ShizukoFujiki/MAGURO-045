"""Exercise the real HTTP server and filesystem, using only Python's stdlib."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'integration-test-token-0123456789abcdef'

with tempfile.TemporaryDirectory(prefix='test-', dir=ROOT / 'build') as tmp:
    data = Path(tmp) / 'data'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]

    def request(method, path, body=None, auth=TOKEN):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=7)
        headers = {} if auth is None else {'Authorization': f'Bearer {auth}'}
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
        print('PASS: authentication, messages, binary attachments, replacement, restart persistence, malformed requests, permissions, exclusive lock')
    finally:
        proc.terminate()
        proc.wait(timeout=7)
        proc.stderr.close()
