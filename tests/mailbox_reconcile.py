"""Evidence-based recovery with a real journal and controlled IMAP responses."""
from contextlib import closing
from pathlib import Path
import smtplib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_delivery import deliver, ReconciliationRequired
from mailbox_reconcile import reconcile

RAW = b'From: sender@example.com\r\nSubject: Recovery\r\n\r\nOriginal body.\r\n'
ACCOUNT = 'pilot@hymecymeyseh.fun'


class IMAP:
    def __init__(self, folders):
        self.folders = folders
        self.logged_out = False

    def list(self):
        return 'OK', [b'(\\HasNoChildren) "/" ' + folder for folder in self.folders]

    def select(self, folder, readonly=False):
        assert readonly, 'Reconciliation must use EXAMINE'
        self.folder = folder
        return 'OK', [b'1']

    def response(self, name):
        assert name == 'UIDVALIDITY'
        return name, [b'99']

    def uid(self, command, *args):
        messages = self.folders[self.folder]
        if command == 'SEARCH':
            return 'OK', [b' '.join(messages)]
        assert command == 'FETCH' and 'BODY.PEEK[]<' in args[1]
        uid = args[0]
        return 'OK', [(b'1 (UID ' + uid + b' BODY[]<0> {100}', messages[uid]), b')']

    def logout(self):
        self.logged_out = True


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / 'journal'
        case = self
        class LostReply:
            def sendmail(self, sender, recipients, wire):
                case.wire = wire
                raise smtplib.SMTPServerDisconnected('Simulated final-reply loss')
            def close(self):
                pass
        with self.assertRaises(smtplib.SMTPServerDisconnected):
            deliver(self.directory, 'source-1', 'sender@example.com', ACCOUNT, RAW, connect=LostReply)

    def tearDown(self):
        self.temp.cleanup()

    def state(self):
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            return db.execute('SELECT state FROM deliveries').fetchone()[0]

    def recover(self, client):
        return reconcile(self.directory, 'source-1', ACCOUNT, account=ACCOUNT, connect=lambda: client)

    def test_unique_copy_in_moved_folder_confirms_receipt_without_resend(self):
        client = IMAP({b'INBOX': {}, b'"Projects folder"': {b'7': b'Received: local\r\n' + self.wire}})
        result = self.recover(client)
        self.assertEqual(result['state'], 'delivered')
        self.assertEqual(result['evidence'], {'mailbox': '"Projects folder"', 'uidvalidity': 99, 'uid': 7})
        self.assertEqual(self.state(), 'delivered')
        self.assertTrue(client.logged_out)
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            self.assertEqual(db.execute('SELECT uid FROM delivery_evidence').fetchone(), (7,))
        def no_resend():
            self.fail('Recovery must not cause another LMTP connection')
        self.assertEqual(deliver(self.directory, 'source-1', 'sender@example.com', ACCOUNT,
                                 RAW, connect=no_resend)['state'], 'delivered')

    def test_missing_copy_does_not_reset_attempt(self):
        client = IMAP({b'INBOX': {}})
        with self.assertRaises(ReconciliationRequired):
            self.recover(client)
        self.assertEqual(self.state(), 'attempted')
        self.assertTrue(client.logged_out)

    def test_duplicate_copies_require_manual_review(self):
        client = IMAP({b'INBOX': {b'1': self.wire}, b'Projects': {b'2': self.wire}})
        with self.assertRaises(ReconciliationRequired):
            self.recover(client)
        self.assertEqual(self.state(), 'attempted')

    def test_wrong_bytes_or_duplicate_marker_cannot_confirm(self):
        marker = self.wire.split(b'\r\n', 1)[0] + b'\r\n'
        for message in (self.wire + b'changed', marker + self.wire):
            with self.subTest(message=message), self.assertRaises(ReconciliationRequired):
                self.recover(IMAP({b'INBOX': {b'1': message}}))
            self.assertEqual(self.state(), 'attempted')

    def test_mailbox_query_failure_keeps_attempt_uncertain(self):
        client = IMAP({b'INBOX': {b'1': self.wire}})
        client.list = lambda: ('NO', [b'not available'])
        with self.assertRaises(ReconciliationRequired):
            self.recover(client)
        self.assertEqual(self.state(), 'attempted')
        self.assertTrue(client.logged_out)

    def test_wrong_account_rejected_before_connect(self):
        with self.assertRaises(ValueError):
            reconcile(self.directory, 'source-1', ACCOUNT, account='other@example.com',
                      connect=lambda: self.fail('Wrong account must not be used'))

    def test_legacy_unmarked_attempt_needs_manual_review(self):
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            db.execute('UPDATE deliveries SET delivery_id=NULL')
            db.commit()
        with self.assertRaises(ReconciliationRequired):
            reconcile(self.directory, 'source-1', ACCOUNT, account=ACCOUNT,
                      connect=lambda: self.fail('Legacy attempt has no usable marker'))
        self.assertEqual(self.state(), 'attempted')

    def test_unverified_uid_or_unsupported_list_is_not_evidence(self):
        client = IMAP({b'INBOX': {b'1': self.wire}})
        client.response = lambda name: (name, [None])
        with self.assertRaises(ReconciliationRequired):
            self.recover(client)
        client = IMAP({b'INBOX': {b'1': self.wire}})
        client.list = lambda: ('OK', [(b'() "/" {5}', b'INBOX')])
        with self.assertRaises(ReconciliationRequired):
            self.recover(client)
        self.assertEqual(self.state(), 'attempted')


if __name__ == '__main__':
    unittest.main(verbosity=2)
