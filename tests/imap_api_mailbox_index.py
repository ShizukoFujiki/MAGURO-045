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


class DuplicateStateIMAP:
    def __init__(self, folders):
        self.folders = folders
        self.selected = None

    def list(self):
        # Deliberately put the advanced state first; LIST order must not decide
        # whether a stale Drafts version hides the Outbox/Sent copy.
        return 'OK', [f'(\\HasNoChildren) "/" {name}'.encode()
                      for name in self.folders]

    def select(self, mailbox, readonly=False):
        self.selected = mailbox.decode('ascii') if isinstance(mailbox, bytes) else mailbox
        return 'OK', [b'1']

    def response(self, name):
        return name, [b'42']

    def uid(self, command, *args):
        if command == 'SEARCH':
            return 'OK', [b'1'] if self.folders[self.selected] else [b'']
        if command == 'FETCH':
            pilot_id = self.folders[self.selected]
            if not pilot_id:
                return 'OK', [b')']
            header = f'X-Mailbridge-Pilot-ID: {pilot_id}\r\n\r\n'.encode()
            return 'OK', [(b'1 (UID 1 BODY[HEADER.FIELDS] {48}', header), b')']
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

    def test_submission_state_beats_stale_draft_versions_independent_of_list_order(self):
        for folders, expected in [
            ({'Outbox': PILOT_ID, 'Drafts': PILOT_ID}, 'Outbox'),
            ({'Sent': PILOT_ID, 'Drafts': PILOT_ID}, 'Sent'),
        ]:
            with self.subTest(expected=expected):
                rows = mailbox_index(DuplicateStateIMAP(folders))
                self.assertEqual(rows[PILOT_ID].folder, expected)

    def test_duplicate_identity_across_unrelated_folders_fails_closed(self):
        client = DuplicateStateIMAP({'INBOX': PILOT_ID, 'Archive': PILOT_ID})
        with self.assertRaisesRegex(RuntimeError, 'Duplicate pilot message identity'):
            mailbox_index(client)


if __name__ == '__main__':
    unittest.main(verbosity=2)
