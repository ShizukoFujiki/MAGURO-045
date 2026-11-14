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
from mailbridge import Client, tunnel_command
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from import_eml import import_message, parse_eml
from fetch_inbound import fetch_pending, receipt_key
from ack_inbound import acknowledge
from poll_inbound import poll_once
from inbound_poll import RAW as POLL_RAW, META as POLL_META, SINCE, SENDERS
from unittest.mock import patch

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
        assert tunnel_command({'url': 'http://127.0.0.1:8787', 'ssh': 'maildev@example.net',
                               'server_port': 8788}) == [
            'ssh', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=30',
            '-N', '-L', '127.0.0.1:8787:127.0.0.1:8788', 'maildev@example.net']
        assert tunnel_command({'url': 'http://127.0.0.1:8787', 'ssh': 'maildev@example.net'})[-2] == \
            '127.0.0.1:8787:127.0.0.1:8787'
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
            assert bot.listing('inbox', 'RÉSUMÉ')[0]['id'] == original
            assert bot.listing('inbox', 'PLEASE REVIEW')[0]['id'] == original
            assert bot.listing('inbox', 'document ü.bin')[0]['id'] == original
            assert bot.resolve('1') == original
            assert alice.listing('inbox', 'Please review') == []
            assert bot.listing('inbox', 'missing search phrase') == []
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
        assert parsed['attachments'] == [('sample.bin', binary)]
        eml_path = Path(tmp) / 'incoming.eml'
        eml_path.write_bytes(eml)
        imported = import_message(eml_path, bot.address, f'http://127.0.0.1:{port}', TOKEN)
        assert bot.metadata(imported)['to'] == bot.address
        assert bot.metadata(imported)['from'] == 'sender@example.net'
        assert urllib.parse.unquote(bot.metadata(imported)['subject']) == 'Résumé'
        assert request('GET', f'/v1/messages/{imported}')[1] == parsed['body']
        assert request('GET', f'/v1/messages/{imported}/attachment')[1] == binary
        assert json.loads(request('GET', f'/v1/messages/{imported}/attachments')[1]) == ['sample.bin']
        assert request('GET', f'/v1/messages/{imported}/attachments/0')[1] == binary
        before_retry = json.loads(request('GET', '/v1/messages')[1])
        proc.terminate()
        proc.wait(timeout=7)
        proc = start()
        retried = import_message(eml_path, bot.address, f'http://127.0.0.1:{port}', TOKEN)
        assert retried == imported
        assert json.loads(request('GET', '/v1/messages')[1]) == before_retry
        two_files = eml.replace(b'--mb-test--', b'--mb-test\r\nContent-Type: application/octet-stream\r\nContent-Disposition: attachment; filename="second.bin"\r\n\r\nsecond\r\n--mb-test--')
        multi_parsed = parse_eml(two_files, bot.address)
        assert multi_parsed['attachments'] == [('sample.bin', binary), ('second.bin', b'second')]
        multi_path = Path(tmp) / 'two-attachments.eml'
        multi_path.write_bytes(two_files)
        # Cloudflare KV poller copies to a private review spool and retains KV values.
        class FakeKV:
            def __init__(self):
                self.gets = 0
                self.pages = 0
                self.receipts = {}
                self.writes = 0
                self.remote_raw = eml
                self.recipient = bot.address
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
            def get_value(self, key, *, missing_ok=False):
                if key.startswith('processed/'):
                    assert missing_ok
                    return self.receipts.get(key)
                self.gets += 1
                assert key.startswith('pending/') and key.endswith('.eml')
                return self.remote_raw
            def get_metadata(self, key):
                return {'envelopeTo': self.recipient}
            def put_receipt(self, key, receipt):
                self.writes += 1
                self.receipts[receipt_key(key)] = json.dumps(receipt).encode()
        review_spool = Path(tmp) / 'review'
        fake_kv = FakeKV()
        copied = fetch_pending(fake_kv, review_spool)
        assert len(copied) == 1 and copied[0][0].read_bytes() == eml
        assert (review_spool / '01234567-89ab-cdef-0123-456789abcdef.json').exists()
        assert review_spool.stat().st_mode & 0o777 == 0o700
        assert fetch_pending(fake_kv, review_spool) == []
        assert fake_kv.gets == 1 and fake_kv.pages == 4
        # Acknowledge only a fully verified import, preserving both originals.
        review_path = copied[0][0]
        ack_path = review_path.with_suffix('.ack.json')
        api_url = f'http://127.0.0.1:{port}'
        multi_id = import_message(multi_path, bot.address, api_url, TOKEN)
        assert json.loads(request('GET', f'/v1/messages/{multi_id}/attachments')[1]) == [
            'sample.bin', 'second.bin']
        assert request('GET', f'/v1/messages/{multi_id}/attachments/0')[1] == binary
        assert request('GET', f'/v1/messages/{multi_id}/attachments/1')[1] == b'second'
        with redirect_stdout(io.StringIO()):
            matching = [row for row in bot.listing('inbox') if row['id'] == multi_id]
            assert len(matching) == 1 and len(matching[0]['attachments']) == 2
            downloaded_multi = Path(tmp) / 'second-attachment.bin'
            bot.download(multi_id, downloaded_multi, attachment_index=1)
        assert downloaded_multi.read_bytes() == b'second'
        before_retry = json.loads(request('GET', '/v1/messages')[1])
        image_only = (b'From: sender@example.net\r\nTo: codex@hymecymeyseh.fun\r\n'
                      b'Subject: Inline image only\r\nContent-Type: multipart/mixed; boundary="img"\r\n\r\n'
                      b'--img\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n \r\n'
                      b'--img\r\nContent-Type: image/png\r\n'
                      b'Content-Disposition: inline; filename="logo.png"\r\n'
                      b'Content-Transfer-Encoding: base64\r\n\r\ncG5nLWJ5dGVz\r\n--img--\r\n')
        image_path = Path(tmp) / 'attachment-only.eml'
        image_path.write_bytes(image_only)
        image_id = import_message(image_path, bot.address, api_url, TOKEN)
        assert request('GET', f'/v1/messages/{image_id}')[1] == b''
        assert json.loads(request('GET', f'/v1/messages/{image_id}/attachments')[1]) == ['logo.png']
        assert request('GET', f'/v1/messages/{image_id}/attachments/0')[1] == b'png-bytes'
        with redirect_stdout(io.StringIO()) as shown:
            bot.read(image_id)
        assert 'No readable text body' in shown.getvalue()
        before_retry = json.loads(request('GET', '/v1/messages')[1])
        archive_key = 'pending/' + review_path.name
        def ack(dry_run=False, message_id=imported):
            return acknowledge(fake_kv, review_path, message_id, api_url, TOKEN, dry_run)
        def refused(fragment):
            try:
                ack()
                raise AssertionError('unsafe acknowledgment succeeded')
            except ValueError as exc:
                assert fragment in str(exc), str(exc)
            assert not fake_kv.receipts and not ack_path.exists()
        planned = ack(dry_run=True)
        assert planned['message_id'] == imported
        assert not fake_kv.receipts and not ack_path.exists()
        multi_review = review_spool / 'abcdef02-2345-6789-abcd-ef0123456789.eml'
        multi_review.write_bytes(two_files)
        multi_review.chmod(0o600)
        fake_kv.remote_raw = two_files
        assert acknowledge(fake_kv, multi_review, multi_id, api_url, TOKEN, dry_run=True)['message_id'] == multi_id
        fake_kv.remote_raw = eml
        fake_kv.remote_raw = eml + b'changed'
        refused('originals differ')
        fake_kv.remote_raw = eml
        fake_kv.recipient = alice.address
        refused('metadata')
        fake_kv.recipient = bot.address
        assert request('PUT', f'/v1/messages/{imported}/attachment', b'incomplete')[0] == 204
        refused('attachment')
        (data / imported / 'attachment-0').unlink()
        refused('attachment')
        assert import_message(eml_path, bot.address, api_url, TOKEN) == imported
        stored_body = data / imported / 'body'
        stored_body.write_bytes(b'changed')
        refused('body')
        stored_body.write_bytes(parsed['body'])
        # Legacy imports have no source key; explicit IDs plus byte checks suffice.
        metadata_path = data / imported / 'metadata'
        metadata_bytes = metadata_path.read_bytes()
        wrong_source = {**json.loads(metadata_bytes), 'source_key': '0' * 64}
        metadata_path.write_text(json.dumps(wrong_source))
        refused('source key')
        legacy_meta = json.loads(metadata_bytes)
        legacy_meta.pop('source_key')
        metadata_path.write_text(json.dumps(legacy_meta))
        assert ack(dry_run=True) == planned
        metadata_path.write_bytes(metadata_bytes)
        # Remote failure never creates a local success receipt.
        with patch.object(fake_kv, 'put_receipt', side_effect=RuntimeError('HTTP 403')):
            try:
                ack()
                raise AssertionError('remote failure was ignored')
            except RuntimeError as exc:
                assert '403' in str(exc)
        assert not ack_path.exists() and not fake_kv.receipts
        # Simulate accepted write with a lost response; the retry must recover.
        real_put = fake_kv.put_receipt
        def lost_response(key, receipt):
            real_put(key, receipt)
            raise RuntimeError('response lost')
        with patch.object(fake_kv, 'put_receipt', side_effect=lost_response):
            try:
                ack()
                raise AssertionError('lost response was ignored')
            except RuntimeError as exc:
                assert 'response lost' in str(exc)
        assert fake_kv.writes == 1 and not ack_path.exists()
        assert ack() == planned
        assert ack() == planned and fake_kv.writes == 1
        assert ack_path.stat().st_mode & 0o777 == 0o600
        assert json.loads(ack_path.read_bytes()) == planned
        assert review_path.read_bytes() == fake_kv.remote_raw == eml
        assert json.loads(request('GET', '/v1/messages')[1]) == before_retry
        # A clean polling spool skips acknowledged mail without downloading it.
        previous_gets = fake_kv.gets
        assert fetch_pending(fake_kv, Path(tmp) / 'fresh-review') == []
        assert fake_kv.gets == previous_gets
        # Local receipt loss/failure can be recovered from the remote receipt.
        ack_path.unlink()
        with patch('ack_inbound.save_receipt', side_effect=OSError('disk full')):
            try:
                ack()
                raise AssertionError('local failure was ignored')
            except RuntimeError as exc:
                assert 'retry this acknowledgment' in str(exc)
        assert not ack_path.exists() and fake_kv.writes == 1
        assert ack() == planned and fake_kv.writes == 1
        # Conflicting and corrupt receipts must not silently hide pending mail.
        receipt_bytes = fake_kv.receipts[receipt_key(archive_key)]
        conflict = {**planned, 'message_id': '0' * 32}
        fake_kv.receipts[receipt_key(archive_key)] = json.dumps(conflict).encode()
        try:
            ack()
            raise AssertionError('conflicting receipt overwritten')
        except ValueError as exc:
            assert 'Conflicting Cloudflare' in str(exc)
        fake_kv.receipts[receipt_key(archive_key)] = b'{}'
        try:
            fetch_pending(fake_kv, Path(tmp) / 'invalid-review')
            raise AssertionError('invalid receipt ignored')
        except ValueError as exc:
            assert 'Invalid acknowledgment' in str(exc)
        fake_kv.receipts[receipt_key(archive_key)] = receipt_bytes
        # Plain-text mail requires no attachment; even an unexpected empty file fails.
        plain_kv = FakeKV()
        plain_kv.remote_raw = (b'From: sender@example.net\r\nTo: codex@hymecymeyseh.fun\r\n'
                               b'Subject: Plain test\r\n\r\nHello.\r\n')
        plain_path = fetch_pending(plain_kv, Path(tmp) / 'plain-review')[0][0]
        plain_id = import_message(plain_path, bot.address, api_url, TOKEN)
        assert request('PUT', f'/v1/messages/{plain_id}/attachment', b'')[0] == 404
        (data / plain_id / 'attachment').write_bytes(b'')
        try:
            acknowledge(plain_kv, plain_path, plain_id, api_url, TOKEN)
            raise AssertionError('unexpected attachment was ignored')
        except ValueError as exc:
            assert 'attachment' in str(exc)
        assert plain_kv.writes == 0
        (data / plain_id / 'attachment').unlink()
        acknowledge(plain_kv, plain_path, plain_id, api_url, TOKEN)
        assert plain_kv.writes == 1
        # Automatic polling uses the real API: screening, dry-run, interrupted
        # acknowledgment, retry without duplication, and local receipt recovery.
        poll_kv = FakeKV()
        poll_kv.remote_raw = POLL_RAW
        poll_kv.get_metadata = lambda key: dict(POLL_META)
        poll_spool = Path(tmp) / 'poll-review'
        def poll(dry_run=False):
            return poll_once(poll_kv, poll_spool, SENDERS, SINCE, api_url, TOKEN,
                             dry_run=dry_run)
        before_poll = request('GET', '/v1/messages')[1]
        assert poll(True)['eligible'] == 1
        assert request('GET', '/v1/messages')[1] == before_poll
        assert poll_kv.writes == 0
        with patch.object(poll_kv, 'put_receipt', side_effect=RuntimeError('denied')):
            assert poll()['errors'] == 1
        after_import = request('GET', '/v1/messages')[1]
        assert after_import != before_poll
        assert poll()['imported'] == 1
        assert request('GET', '/v1/messages')[1] == after_import
        assert poll()['processed'] == 1
        poll_path = poll_spool / '01234567-89ab-cdef-0123-456789abcdef.eml'
        poll_path.with_suffix('.ack.json').unlink()
        assert poll()['processed'] == 1
        assert poll_path.with_suffix('.ack.json').exists()
        assert poll_kv.writes == 1
        # Altered local mail and DMARC-failing mail never reach the inbox.
        held_kv = FakeKV()
        held_kv.remote_raw = POLL_RAW.replace(b'dmarc=pass', b'dmarc=fail')
        held_kv.get_metadata = lambda key: dict(POLL_META)
        held_spool = Path(tmp) / 'held-review'
        assert poll_once(held_kv, held_spool, SENDERS, SINCE, api_url, TOKEN)['held'] == 1
        assert request('GET', '/v1/messages')[1] == after_import
        assert held_kv.writes == 0
        held_path = next(held_spool.glob('*.eml'))
        held_path.write_bytes(POLL_RAW)
        assert poll_once(held_kv, held_spool, SENDERS, SINCE, api_url, TOKEN)['errors'] == 1
        assert request('GET', '/v1/messages')[1] == after_import
        # A configured relay return path passes the same real import/ack flow.
        relay_kv = FakeKV()
        envelope = 'bounce.test=key@em123.example.net'
        relay_kv.remote_raw = POLL_RAW.replace(b'header.d=example.net', b'header.i=@example.net').replace(
            b'smtp.mailfrom=sender@example.net', ('smtp.mailfrom=' + envelope).encode())
        relay_kv.get_metadata = lambda key: {**POLL_META, 'envelopeFrom': envelope}
        relay_spool = Path(tmp) / 'relay-review'
        paths = {'sender@example.net': ['em123.example.net']}
        assert poll_once(relay_kv, relay_spool, SENDERS, SINCE, api_url, TOKEN)['held'] == 1
        assert poll_once(relay_kv, relay_spool, SENDERS, SINCE, api_url, TOKEN,
                         return_path_domains=paths)['imported'] == 1
        assert relay_kv.writes == 1
        assert poll_once(relay_kv, relay_spool, SENDERS, SINCE, api_url, TOKEN,
                         return_path_domains=paths)['processed'] == 1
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
        searched = subprocess.run(command + ['--mailbox', bot.address, 'search', 'PLEASE REVIEW'],
                                  text=True, capture_output=True,
                                  env={**os.environ, 'MAILBRIDGE_TOKEN': TOKEN}, timeout=15)
        assert searched.returncode == 0, searched.stderr
        assert original in searched.stdout and reply not in searched.stdout
        assert json.loads(cfg.read_text(encoding='utf-8-sig'))['address'] == alice.address
        # Metadata survives a server restart alongside the attachment.
        proc.terminate()
        proc.wait(timeout=7)
        proc.stderr.close()
        proc = start()
        assert bot.metadata(reply)['reply_to'] == original
        assert request('GET', f'/v1/messages/{reply}/attachment') == (200, binary)
        print('PASS: inbox search, authentication, messages, binary attachments, replacement, restart persistence, malformed requests, permissions, exclusive lock, addressed mail, terminal clients, replies, MIME inbound import, private KV review spool, verified acknowledgment and recovery, legacy compatibility')
    finally:
        proc.terminate()
        proc.wait(timeout=7)
        proc.stderr.close()
