"""Generated IMAP responses; no passwords, real mail or network."""
from pathlib import Path
import ssl
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'clients'))
from inspect_mail import Mailbox, number, literals

RAW = b'From: sender@example.test\r\nSubject: Test\r\n\r\nExact body\r\n'
HEADERS = RAW.split(b'\r\n\r\n')[0] + b'\r\n\r\n'


class IMAP:
    def __init__(self, *args, **kwargs):
        self.context = kwargs['ssl_context']
        self.calls = []
        self.size = len(RAW)
        self.response_uid = b'2'
        self.auth_ok = True

    def login(self, account, password):
        return ('OK' if self.auth_ok else 'NO'), []

    def select(self, folder, readonly):
        self.calls.append(('select', folder, readonly))
        return 'OK', [b'2']

    def response(self, name):
        return name, [b'42']

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == 'SEARCH':
            return 'OK', [b'1 2']
        uid, query = args
        prefix = b'1 (UID ' + self.response_uid
        if query == '(UID RFC822.SIZE)':
            return 'OK', [prefix + b' RFC822.SIZE ' + str(self.size).encode() + b')']
        payload = HEADERS if 'HEADER' in query else RAW
        return 'OK', [(prefix + b' BODY[] {' + str(len(payload)).encode() + b'}', payload), b')']

    def logout(self):
        return 'BYE', []


class InspectionTests(unittest.TestCase):
    def mailbox(self):
        return Mailbox('postoffice.example.test', 'user@example.test', 'synthetic-password', connect=IMAP)

    def test_login_always_requires_hostname_and_certificate_verification(self):
        box = self.mailbox()
        self.assertEqual(box.client.context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(box.client.context.check_hostname)
        self.assertFalse(hasattr(box, 'password'))

    def test_headers_and_raw_reads_are_readonly_and_use_peek(self):
        box = self.mailbox()
        self.assertEqual(box.fetch('2', '42', headers=True), HEADERS)
        self.assertEqual(box.fetch('2', '42'), RAW)
        selects = [call for call in box.client.calls if call[0] == 'select']
        self.assertTrue(all(call[2] is True for call in selects))
        self.assertTrue(all('PEEK' in call[2] for call in box.client.calls
                            if call[0] == 'FETCH' and 'BODY' in call[2]))

    def test_changed_uidvalidity_never_fetches_a_different_message(self):
        box = self.mailbox()
        with self.assertRaises(ValueError):
            box.fetch('2', '43')
        self.assertFalse(any(c[0] == 'FETCH' for c in box.client.calls))

    def test_oversized_missing_or_different_uid_never_returns_payload(self):
        for size, uid in ((100000000, b'2'), (len(RAW), b'3'), (0, b'2')):
            box = self.mailbox()
            box.client.size, box.client.response_uid = size, uid
            with self.assertRaises(ValueError):
                box.fetch('2', '42')
            self.assertFalse(any('BODY' in c[-1] for c in box.client.calls if c[0] == 'FETCH'))

    def test_raw_size_change_is_refused(self):
        box = self.mailbox()
        box.client.size += 1
        with self.assertRaises(ValueError):
            box.fetch('2', '42')

    def test_literal_size_and_duplicate_message_responses_refused(self):
        for rows in ([(b'1 (UID 2 BODY[] {1}', RAW)],
                     [(b'1 (UID 2 BODY[] {1}', b'x'), (b'2 (UID 2 BODY[] {1}', b'x')]):
            with self.assertRaises(ValueError):
                literals(rows, '2')

    def test_listing_and_quoted_folder_names(self):
        box = self.mailbox()
        self.assertEqual(box.listing('Archive "review"'), ('42', ['1', '2']))
        self.assertEqual(box.client.calls[0], ('select', '"Archive \\"review\\""', True))
        with self.assertRaises(ValueError):
            box.listing('INBOX\r\nDELETE Sent')
        for bad in ('0', '-1', '4294967296', '1 ALL'):
            with self.assertRaises(ValueError):
                number(bad)


if __name__ == '__main__':
    unittest.main(verbosity=2)
