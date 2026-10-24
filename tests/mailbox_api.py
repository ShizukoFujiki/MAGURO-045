"""Real C listener/private adapter tests with controlled account-bound IMAP."""
from collections import OrderedDict
import hashlib
import http.client
import imaplib
import json
import os
from pathlib import Path
import smtplib
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import mailbox_backend as backend
from mailbox_delivery import deliver

ACCOUNTS = ['pilot@hymecymeyseh.fun', 'other@hymecymeyseh.fun']
TOKENS = ['a'*40, 'b'*40]
RAW = b'From: sender@example.com\r\nSubject: private pilot\r\n\r\nOriginal body.\r\n'


class IMAP:
    def __init__(self, folders):
        self.folders = folders
    def list(self):
        return 'OK', [b'() "/" ' + folder for folder in self.folders]
    def select(self, folder, readonly=False):
        assert readonly
        self.folder = folder
        return 'OK', [str(len(self.folders[folder])).encode()]
    def response(self, name):
        return name, [b'99']
    def uid(self, command, *args):
        messages = self.folders[self.folder]
        if command == 'SEARCH':
            marker = b'X-Mailbridge-Delivery-ID: ' + args[-1].encode()
            return 'OK', [b' '.join(uid for uid, wire in messages.items() if marker in wire)]
        assert command == 'FETCH' and 'BODY.PEEK[]<' in args[1]
        uid = args[0]
        return 'OK', [(b'1 (UID ' + uid + b' BODY[]<0> {100}', messages[uid]), b')']
    def logout(self):
        pass


class APITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mb-api-')
        self.base = Path(self.temp.name)
        self.mail = {address: OrderedDict({b'INBOX': {}}) for address in ACCOUNTS}
        for address in ACCOUNTS:
            case = self
            class LMTP:
                def sendmail(self, sender, recipients, wire):
                    case.mail[address][b'INBOX'][b'1'] = b'Received: local\r\n' + wire
                    return {}
                def close(self):
                    pass
            deliver(self.base / 'journal', 'source-' + address, 'sender@example.com',
                    address, RAW, connect=LMTP)
        self.config = {'journal': str(self.base / 'journal'), 'imap': {
            'host': 'postoffice.hymecymeyseh.fun', 'connect_host': '127.0.0.1',
            'port': 1993, 'ca_file': str(self.base / 'test-ca.pem')}, 'accounts': [
            {'address': address, 'password': 'not-a-real-password',
             'token_sha256': hashlib.sha256(token.encode()).hexdigest()}
            for address, token in zip(ACCOUNTS, TOKENS)]}
        self.imap = patch.object(backend, 'imap_session',
                                side_effect=lambda cfg, account: IMAP(self.mail[account['address']]))
        self.imap.start()
        self.sock = self.base / 'adapter.sock'
        self.server = socketserver.UnixStreamServer(str(self.sock), backend.Handler)
        self.sock.chmod(0o600)
        self.server.config = self.config
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.process = subprocess.Popen([str(ROOT / 'build/mailbridge'), '--mailbox-pilot',
                                         str(self.sock), str(self.port)],
            env={**os.environ, 'MAILBRIDGE_TOKEN': 'legacy-shared-token-that-must-not-work'},
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(100):
            if self.process.poll() is not None:
                raise RuntimeError('C pilot failed: ' + self.process.stderr.read().decode())
            try:
                with socket.create_connection(('127.0.0.1', self.port), timeout=.1):
                    break
            except OSError:
                time.sleep(.02)
        else:
            raise RuntimeError('C pilot did not start')

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=10)
        self.process.stderr.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.imap.stop()
        self.temp.cleanup()

    def request(self, path='/v1/mailbox/messages', token=TOKENS[0], method='GET', extra=None):
        client = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        headers = {'Authorization': 'Bearer ' + token, **(extra or {})}
        client.request(method, path, headers=headers)
        response = client.getresponse()
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        result = response.status, response.read()
        client.close()
        return result

    def listing(self, token=TOKENS[0]):
        code, body = self.request(token=token)
        self.assertEqual(code, 200)
        return json.loads(body)

    def test_account_tokens_never_expose_other_mailbox(self):
        first = self.listing()
        second = self.listing(TOKENS[1])
        self.assertEqual(first['account'], ACCOUNTS[0])
        self.assertEqual(second['account'], ACCOUNTS[1])
        own_id = first['messages'][0]['id']
        self.assertNotEqual(own_id, second['messages'][0]['id'])
        self.assertEqual(self.request('/v1/mailbox/messages/' + own_id + '/raw', token=TOKENS[1])[0], 404)
        code, raw = self.request('/v1/mailbox/messages/' + own_id + '/raw')
        self.assertEqual(code, 200)
        self.assertTrue(raw.endswith(RAW))

    def test_move_and_delete_are_reflected_without_another_store(self):
        item = self.listing()['messages'][0]
        mail = self.mail[ACCOUNTS[0]]
        mail[b'"Projects folder"'] = {b'7': mail[b'INBOX'].pop(b'1')}
        moved = self.listing()['messages'][0]
        self.assertEqual(moved['id'], item['id'])
        self.assertEqual(moved['mailbox'], '"Projects folder"')
        self.assertEqual(moved['uid'], 7)
        mail[b'"Projects folder"'].clear()
        self.assertEqual(self.listing()['messages'], [])
        self.assertEqual(self.request('/v1/mailbox/messages/' + item['id'] + '/raw')[0], 404)

    def test_invalid_shared_and_spoofed_credentials_or_selectors(self):
        for token in ('x'*40, 'legacy-shared-token-that-must-not-work'):
            self.assertEqual(self.request(token=token)[0], 401)
        self.assertEqual(self.request(extra={'X-Mailbridge-To': ACCOUNTS[1]})[0], 400)
        self.assertEqual(self.request('/v1/mailbox/messages?account=other')[0], 404)
        self.assertEqual(self.request('/v1/messages')[0], 404)
        self.assertEqual(self.request(method='POST')[0], 405)

    def test_imap_failure_never_falls_back_or_leaks_details(self):
        self.imap.stop()
        self.imap = patch.object(backend, 'imap_session', side_effect=imaplib.IMAP4.error('private credential detail'))
        self.imap.start()
        code, body = self.request()
        self.assertEqual(code, 503)
        self.assertNotIn(b'credential detail', body)

    def test_ambiguous_or_changed_mail_never_returns_a_stored_copy(self):
        item = self.listing()['messages'][0]
        path = '/v1/mailbox/messages/' + item['id'] + '/raw'
        mail = self.mail[ACCOUNTS[0]]
        original = mail[b'INBOX'][b'1']
        mail[b'Archive'] = {b'2': original}
        for route in ('/v1/mailbox/messages', path):
            code, body = self.request(route)
            self.assertEqual(code, 503)
            self.assertNotIn(b'Original body', body)
        del mail[b'Archive']
        mail[b'INBOX'][b'1'] = original.replace(b'Original body.', b'Altered body.')
        for route in ('/v1/mailbox/messages', path):
            code, body = self.request(route)
            self.assertEqual(code, 503)
            self.assertNotIn(b'Original body', body)
            self.assertNotIn(b'Altered body', body)
        mail[b'INBOX'][b'1'] = original
        self.assertEqual(self.request(path), (200, original))

    def test_backend_outage_is_closed(self):
        self.server.shutdown()
        self.server.server_close()
        self.assertEqual(self.request()[0], 502)

    def test_journal_byte_budget_rejects_before_imap_and_accepts_boundary(self):
        item = self.listing()['messages'][0]
        backend.imap_session.reset_mock()
        with patch.object(backend, 'MAX_JOURNAL_BYTES', len(RAW) - 1):
            self.assertEqual(self.request()[0], 413)
            self.assertEqual(self.request('/v1/mailbox/messages/' + item['id'] + '/raw')[0], 413)
        backend.imap_session.assert_not_called()
        with patch.object(backend, 'MAX_JOURNAL_BYTES', len(RAW)):
            self.assertEqual(self.request()[0], 200)

    def test_journal_record_limit_rejects_before_imap(self):
        with patch.object(backend, 'MAX_RECORDS', 0):
            self.assertEqual(self.request()[0], 413)
        backend.imap_session.assert_not_called()

    def test_credential_config_requires_private_permissions_and_unique_tokens(self):
        path = self.base / 'config.json'
        path.write_text(json.dumps(self.config))
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            backend.load_config(path)
        path.chmod(0o600)
        backend.load_config(path)
        self.config['accounts'][1]['token_sha256'] = self.config['accounts'][0]['token_sha256']
        path.write_text(json.dumps(self.config))
        with self.assertRaises(ValueError):
            backend.load_config(path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
