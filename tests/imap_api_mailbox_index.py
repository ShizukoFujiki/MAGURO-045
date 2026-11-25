"""Check batched message indexing across built-in and user-created folders."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from imap_api_sidecar import mailbox_index, message_id


PILOT_ID = 'a' * 32
CUSTOM_ID = 'b' * 32
CUSTOM_TOKEN = b'"Custom Projects 2026"'


class FakeIMAP:
    def __init__(self):
        self.selected = None
        self.fetch_calls = []

    def list(self):
        return 'OK', [
            b'(\\HasNoChildren) "/" INBOX',
            b'(\\HasNoChildren) "/" "Custom Projects 2026"',
        ]

    def select(self, mailbox, readonly=False):
        self.selected = mailbox
        return 'OK', [b'1']

    def response(self, name):
        return name, [b'42']

    def uid(self, command, *args):
        if command == 'SEARCH':
            return 'OK', [b'7 9' if self.selected == b'INBOX' else b'4']
        if command == 'FETCH':
            self.fetch_calls.append((self.selected, args[0]))
            if self.selected == b'INBOX':
                return 'OK', [
                    (b'1 (UID 7 BODY[HEADER.FIELDS] {47}',
                     f'X-Mailbridge-Pilot-ID: {PILOT_ID}\r\n\r\n'.encode()),
                    (b'2 (UID 9 BODY[HEADER.FIELDS] {2}', b'\r\n'),
                    b')',
                ]
            return 'OK', [
                (b'1 (UID 4 BODY[HEADER.FIELDS] {47}',
                 f'X-Mailbridge-Pilot-ID: {CUSTOM_ID}\r\n\r\n'.encode()),
                b')',
            ]
        raise AssertionError('Unexpected IMAP command')


class MailboxIndexTests(unittest.TestCase):
    def test_fetches_headers_once_per_folder_and_indexes_custom_folder(self):
        client = FakeIMAP()
        rows = mailbox_index(client)
        fallback_id = message_id('INBOX', '42', '9')

        self.assertEqual(client.fetch_calls, [(b'INBOX', '1:*'), (CUSTOM_TOKEN, '1:*')])
        self.assertEqual(rows[PILOT_ID].folder, 'INBOX')
        self.assertEqual(rows[fallback_id].uid, '9')
        self.assertEqual(rows[CUSTOM_ID].folder, 'Custom Projects 2026')
        self.assertEqual(rows[CUSTOM_ID].select_arg, CUSTOM_TOKEN)


if __name__ == '__main__':
    unittest.main(verbosity=2)
