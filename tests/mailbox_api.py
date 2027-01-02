"""Real C listener/private adapter tests with controlled account-bound IMAP."""
from collections import OrderedDict
import hashlib
import http.client
import imaplib
import json
import os
from pathlib import Path
import re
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
RAW = (b'From: sender@example.com\r\n'
       b'Received: hop-one.example.net\r\n'
       b'Received: hop-two.example.net\r\n'
       b'X-Trace: first\r\n\tfolded continuation\r\n'
       b'Subject: private pilot\r\n\r\nOriginal body.\r\n')


class IMAP:
    def __init__(self, folders, fetches):
        self.folders = folders
        self.fetches = fetches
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
        assert command == 'FETCH'
        uid = args[0] if isinstance(args[0], bytes) else str(args[0]).encode()
        self.fetches.append(args[1])
        if 'BODY.PEEK[HEADER]' in args[1]:
            header = messages[uid].split(b'\r\n\r\n', 1)[0] + b'\r\n\r\n'
            partial = re.search(r'<0\.(\d+)>', args[1])
            if partial:
                header = header[:int(partial.group(1))]
            return 'OK', [(b'1 (UID ' + uid + b' BODY[HEADER] {' + str(len(header)).encode() + b'}', header), b')']
        assert 'BODY.PEEK[]<' in args[1]
        return 'OK', [(b'1 (UID ' + uid + b' BODY[]<0> {100}', messages[uid]), b')']
    def logout(self):
        pass


class APITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mb-api-')
        self.base = Path(self.temp.name)
        self.mail = {address: OrderedDict({b'INBOX': {}}) for address in ACCOUNTS}
        self.fetches = []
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
                                side_effect=lambda cfg, account: IMAP(self.mail[account['address']], self.fetches))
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

    def add_message(self, number, account=ACCOUNTS[0]):
        case = self
        class LMTP:
            def sendmail(self, sender, recipients, wire):
                inbox = case.mail[account][b'INBOX']
                inbox[str(len(inbox) + 1).encode()] = b'Received: local\r\n' + wire
                return {}
            def close(self):
                pass
        deliver(self.base / 'journal', 'page-source-' + str(number), 'sender@example.com',
                account, RAW, connect=LMTP)

    def pages(self, token=TOKENS[0]):
        path, pages = '/v1/mailbox/messages', []
        for _ in range(100):
            code, body = self.request(path, token=token)
            self.assertEqual(code, 200)
            page = json.loads(body)
            pages.append(page)
            if page['next_cursor'] is None:
                return pages
            path = '/v1/mailbox/messages?after=' + page['next_cursor']
        self.fail('Pagination did not terminate')

    def test_more_than_twenty_messages_page_without_duplicates_or_account_leaks(self):
        for number in range(24):
            self.add_message(number)
        pages = self.pages()
        self.assertEqual([len(page['messages']) for page in pages], [20, 5])
        ids = [item['id'] for page in pages for item in page['messages']]
        self.assertEqual(len(set(ids)), 25)
        self.assertEqual(ids, sorted(ids))
        other = self.pages(token=TOKENS[1])
        self.assertEqual(sum(len(page['messages']) for page in other), 1)
        self.assertFalse(set(ids) & {item['id'] for page in other for item in page['messages']})
        self.assertEqual(self.request('/v1/mailbox/messages/' + ids[-1] + '/raw')[0], 200)

    def test_byte_budget_creates_smaller_pages_without_skipping_records(self):
        for number in range(4):
            self.add_message(number)
        with patch.object(backend, 'MAX_JOURNAL_BYTES', 2 * len(RAW)):
            pages = self.pages()
        self.assertEqual([len(page['messages']) for page in pages], [2, 2, 1])
        self.assertEqual(len({item['id'] for page in pages for item in page['messages']}), 5)

    def test_deleted_mail_can_produce_empty_pages_with_a_continuation(self):
        for number in range(4):
            self.add_message(number)
        self.mail[ACCOUNTS[0]][b'INBOX'].clear()
        with patch.object(backend, 'MAX_RECORDS', 2):
            pages = self.pages()
        self.assertEqual(len(pages), 3)
        self.assertTrue(all(page['messages'] == [] for page in pages))
        self.assertTrue(all(page['next_cursor'] is not None for page in pages[:-1]))
        self.assertIsNone(pages[-1]['next_cursor'])

    def test_cursor_syntax_is_strict_and_never_selects_an_account(self):
        for suffix in ('?after=bad', '?after=' + 'a'*32 + '&account=other',
                       '?after=' + 'A'*32, '?account=other', '?after=' + 'a'*32 + '&after=' + 'b'*32):
            self.assertEqual(self.request('/v1/mailbox/messages' + suffix)[0], 404)
        foreign = self.listing(TOKENS[1])['messages'][0]['id']
        code, body = self.request('/v1/mailbox/messages?after=' + foreign)
        self.assertEqual(code, 200)
        page = json.loads(body)
        self.assertEqual(page['account'], ACCOUNTS[0])
        self.assertNotIn(foreign, [item['id'] for item in page['messages']])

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

    def test_full_headers_preserve_repeated_and_folded_fields_without_fetching_body(self):
        item = self.listing()['messages'][0]
        self.fetches.clear()
        path = '/v1/mailbox/messages/' + item['id'] + '/headers'
        code, header = self.request(path)
        self.assertEqual(code, 200)
        self.assertTrue(header.endswith(b'\r\n\r\n'))
        self.assertIn(b'Received: hop-one.example.net\r\n', header)
        self.assertIn(b'Received: hop-two.example.net\r\n', header)
        self.assertIn(b'X-Trace: first\r\n\tfolded continuation\r\n', header)
        self.assertNotIn(b'Original body.', header)
        self.assertEqual(self.fetches, ['(UID BODY.PEEK[HEADER]<0.65537>)'])
        self.assertEqual(self.request(path, token=TOKENS[1])[0], 404)

    def test_oversized_header_is_bounded_and_refused(self):
        item = self.listing()['messages'][0]
        self.fetches.clear()
        mail = self.mail[ACCOUNTS[0]][b'INBOX']
        mail[b'1'] = b'X-Large: ' + b'a' * backend.MAX_HEADER_BYTES + b'\r\n' + mail[b'1']
        code, body = self.request('/v1/mailbox/messages/' + item['id'] + '/headers')
        self.assertEqual(code, 413)
        self.assertNotIn(b'Original body.', body)
        self.assertEqual(self.fetches, ['(UID BODY.PEEK[HEADER]<0.65537>)'])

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
