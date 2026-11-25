"""Verify inbound source-key recovery searches every selectable mailbox."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from imap_api_sidecar import find_imported_source, listed_mailboxes


SOURCE = 'a' * 64
MESSAGE = '1' * 32


class FakeIMAP:
    def __init__(self, stored_in):
        self.stored_in = stored_in
        self.selected = None
        self.searched = []
        self.mailboxes = [
            b'(\\HasNoChildren) "/" INBOX',
            b'(\\HasNoChildren) "/" Junk',
            b'(\\HasNoChildren) "/" "Projects \\"2026\\""',
            b'(\\Noselect) "/" Archive',
        ]

    def list(self):
        return 'OK', self.mailboxes

    def select(self, mailbox, readonly=False):
        assert readonly
        self.selected = mailbox
        return 'OK', [b'0']

    def uid(self, command, *args):
        if command == 'SEARCH':
            self.searched.append(self.selected)
            return 'OK', [b'1' if self.selected == self.stored_in else b'']
        if command == 'FETCH':
            header = (f'X-Mailbridge-Pilot-ID: {MESSAGE}\r\n'
                      f'X-Mailbridge-Source-Key: {SOURCE}\r\n\r\n').encode()
            return 'OK', [(b'1 (BODY[HEADER.FIELDS] {100}', header), b')']
        raise AssertionError('Unexpected IMAP command')


class SourceIdempotencyTests(unittest.TestCase):
    def test_existing_source_in_junk_is_found_without_reimport(self):
        client = FakeIMAP(b'Junk')
        self.assertEqual(find_imported_source(client, SOURCE), MESSAGE)
        self.assertEqual(client.searched, [b'INBOX', b'Junk', b'"Projects \\"2026\\""'])

    def test_existing_source_in_user_created_folder_is_found(self):
        custom = b'"Projects \\"2026\\""'
        client = FakeIMAP(custom)
        self.assertEqual(find_imported_source(client, SOURCE), MESSAGE)
        self.assertEqual(client.searched, [b'INBOX', b'Junk', custom])

    def test_noselect_mailboxes_are_not_searched(self):
        self.assertNotIn(b'Archive', listed_mailboxes(FakeIMAP(b'INBOX')))

    def test_unsupported_list_response_fails_closed(self):
        client = FakeIMAP(b'INBOX')
        client.mailboxes.append(b'malformed LIST row')
        with self.assertRaisesRegex(RuntimeError, 'unsupported mailbox listing'):
            find_imported_source(client, SOURCE)


if __name__ == '__main__':
    unittest.main(verbosity=2)
