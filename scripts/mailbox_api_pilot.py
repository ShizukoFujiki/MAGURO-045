"""Synthetic C API -> private adapter -> verified IMAP acceptance helper."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

from mailbox_backend import imap_session

PROJECT = Path(__file__).resolve().parents[1]


def exercise(base, imap_settings, journal, accounts, original):
    tokens = [secrets.token_urlsafe(32) for _ in accounts]
    config = {'journal': str(journal), 'imap': imap_settings, 'accounts': [
        {'address': address, 'password': password,
         'token_sha256': hashlib.sha256(token.encode()).hexdigest()}
        for (address, password), token in zip(accounts.items(), tokens)]}
    config_path = base / 'api-config.json'
    fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as output:
        json.dump(config, output)
    socket_path = base / 'api.sock'
    processes = []
    logs = []

    def start(command, name):
        fd = os.open(base / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        stream = os.fdopen(fd, 'wb')
        logs.append(stream)
        process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT)
        processes.append(process)
        return process

    try:
        adapter = start([sys.executable, str(PROJECT / 'scripts/mailbox_backend.py'),
                         '--config', str(config_path), '--socket', str(socket_path)], 'api-adapter.log')
        for _ in range(100):
            if adapter.poll() is not None:
                raise RuntimeError('Private IMAP adapter failed during startup')
            if socket_path.exists():
                break
            time.sleep(.05)
        else:
            raise RuntimeError('Private IMAP adapter did not become ready')
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        api = start([str(PROJECT / 'build/mailbridge'), '--mailbox-pilot',
                     str(socket_path), str(port)], 'api-c.log')
        for _ in range(100):
            if api.poll() is not None:
                raise RuntimeError('C mailbox pilot failed during startup')
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.1):
                    break
            except OSError:
                time.sleep(.05)
        else:
            raise RuntimeError('C mailbox pilot did not become ready')

        def request(path='/v1/mailbox/messages', token=tokens[0], method='GET'):
            client = http.client.HTTPConnection('127.0.0.1', port, timeout=20)
            try:
                client.request(method, path, headers={'Authorization': 'Bearer ' + token})
                response = client.getresponse()
                return response.status, response.read()
            finally:
                client.close()

        code, body = request()
        assert code == 200, (code, body)
        first = json.loads(body)
        assert first['account'] == next(iter(accounts))
        assert len(first['messages']) == 2
        ids = {item['id'] for item in first['messages']}
        code, body = request('/v1/mailbox/messages?after=' + min(ids))
        assert code == 200
        continuation = json.loads(body)
        assert [item['id'] for item in continuation['messages']] == [max(ids)]
        assert continuation['next_cursor'] is None
        assert json.loads(request('/v1/mailbox/messages?after=' + max(ids))[1])['messages'] == []
        for delivery_id in ids:
            code, raw = request('/v1/mailbox/messages/' + delivery_id + '/raw')
            assert code == 200 and raw.endswith(original), 'C API original MIME mismatch'
            assert request('/v1/mailbox/messages/' + delivery_id + '/raw', token=tokens[1])[0] == 404
            code, header = request('/v1/mailbox/messages/' + delivery_id + '/headers')
            assert (code == 200 and header.endswith(b'\r\n\r\n')
                    and b'X-Mailbridge-Delivery-ID: ' + delivery_id.encode() in header
                    and b'Plain text preserved.' not in header), 'C API did not return headers only'
            assert request('/v1/mailbox/messages/' + delivery_id + '/headers', token=tokens[1])[0] == 404
        client_command = [sys.executable, str(PROJECT / 'clients/shared_mailbox.py'),
                          '--url', 'http://127.0.0.1:' + str(port)]
        client_env = {**os.environ, 'MAILBRIDGE_MAILBOX_TOKEN': tokens[0]}
        listing = subprocess.run([*client_command, 'inbox'], env=client_env,
                                 capture_output=True, text=True, timeout=30)
        assert listing.returncode == 0 and all(ident in listing.stdout for ident in ids)
        delivery_id = min(ids)
        reading = subprocess.run([*client_command, 'read', delivery_id], env=client_env,
                                 capture_output=True, text=True, timeout=30)
        assert reading.returncode == 0 and 'Attachments (retained in original MIME):' in reading.stdout
        header_view = subprocess.run([*client_command, 'headers', delivery_id], env=client_env,
                                     capture_output=True, text=True, timeout=30)
        assert (header_view.returncode == 0 and 'X-Mailbridge-Delivery-ID: ' + delivery_id in header_view.stdout
                and 'Plain text preserved.' not in header_view.stdout)

        code, inbox_body = request('/v1/mailbox/inbox')
        assert code == 200
        inbox_messages = json.loads(inbox_body)['messages']
        assert inbox_messages
        inbox_id = inbox_messages[0]['id']
        code, inbox_header = request('/v1/mailbox/inbox/' + inbox_id + '/headers')
        assert code == 200 and inbox_header.endswith(b'\r\n\r\n')
        imap_header_view = subprocess.run([*client_command, 'headers', inbox_id, '--imap'],
                                          env=client_env, capture_output=True, text=True, timeout=30)
        assert imap_header_view.returncode == 0 and 'Subject:' in imap_header_view.stdout
        downloaded = base / 'client-original.eml'
        download = subprocess.run([*client_command, 'download', delivery_id, '--output', str(downloaded)],
                                  env=client_env, capture_output=True, text=True, timeout=30)
        assert download.returncode == 0 and downloaded.read_bytes().endswith(original)
        assert downloaded.stat().st_mode & 0o777 == 0o600
        denied = subprocess.run([*client_command, 'read', delivery_id],
            env={**os.environ, 'MAILBRIDGE_MAILBOX_TOKEN': tokens[1]},
            capture_output=True, text=True, timeout=30)
        assert denied.returncode == 1
        assert json.loads(request(token=tokens[1])[1])['messages'] == []
        assert request(token=secrets.token_urlsafe(32))[0] == 401
        assert request(method='POST')[0] == 405
        assert request('/v1/messages')[0] == 404

        # Change the actual mailbox through IMAP after the first C API read.
        # Subsequent C calls must resolve fresh locations and observe deletion.
        with imap_session(config, config['accounts'][0]) as client:
            assert client.create('"API review"')[0] == 'OK'
            assert client.select('INBOX')[1] == [b'1']
            code, values = client.uid('SEARCH', None, 'ALL')
            assert code == 'OK' and len(values[0].split()) == 1
            uid = values[0].split()[0]
            assert client.uid('COPY', uid, '"API review"')[0] == 'OK'
            assert client.uid('STORE', uid, '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
            assert client.expunge()[0] == 'OK'
        code, body = request()
        moved = json.loads(body)
        assert code == 200 and {item['id'] for item in moved['messages']} == ids
        moved_item = next(item for item in moved['messages'] if 'API review' in item['mailbox'])
        with imap_session(config, config['accounts'][0]) as client:
            assert client.select('"API review"')[1] == [b'1']
            assert client.uid('STORE', str(moved_item['uid']), '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
            assert client.expunge()[0] == 'OK'
        code, body = request()
        assert code == 200 and len(json.loads(body)['messages']) == 1
        assert request('/v1/mailbox/messages/' + moved_item['id'] + '/raw')[0] == 404
        with imap_session(config, config['accounts'][0]) as client:
            assert client.select('Projects')[1] == [b'1']
            assert client.search(None, 'UNSEEN')[1] == [b'1'], 'C API changed unread state'
        print('PASS: terminal client and C HTTP API -> private adapter -> verified TLS IMAP; account isolation, original MIME, private downloads, stable delivery IDs across folder moves, deletion visibility, read-only access and unchanged unread state.')
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for stream in logs:
            stream.close()
