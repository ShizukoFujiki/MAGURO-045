"""Historical APPEND policy, durable uncertainty and read-only date evidence."""
from contextlib import closing
import imaplib
import json
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_delivery import deliver, ReconciliationRequired
from mailbox_placement import (append_date, archived_placement, internaldate_epoch,
                               placement_json)
from mailbox_reconcile import reconcile

RAW = b'From: sender@example.test\r\nDate: Mon, 01 Jan 2040 00:00:00 +0000\r\n\r\nOriginal.\r\n'
ACCOUNT = 'pilot@hymecymeyseh.fun'
PLACEMENT = archived_placement({'receivedAt': '2020-11-05T00:30:00.999-05:00'})


class StoredIMAP:
    def __init__(self, mailbox, *, lose_reply=False, status='OK', wrong_date=False):
        self.mailbox = mailbox
        self.lose_reply = lose_reply
        self.status = status
        self.wrong_date = wrong_date
        self.logged_out = False

    def append(self, folder, flags, date, raw):
        if self.wrong_date:
            date = '"05-Nov-2020 05:30:01 +0000"'
        self.mailbox.append((folder, flags, date, raw))
        if self.lose_reply:
            raise imaplib.IMAP4.abort('Lost final APPEND acceptance')
        return self.status, [b'APPEND complete']

    def logout(self):
        self.logged_out = True

    def list(self):
        return 'OK', [b'(\\HasNoChildren) "/" INBOX']

    def select(self, folder, readonly=False):
        assert readonly, 'Accepted APPEND must be verified read-only'
        return 'OK', [str(len(self.mailbox)).encode()]

    def response(self, name):
        return name, [b'99']

    def uid(self, command, *args):
        if command == 'SEARCH':
            marker = args[-1].encode()
            return 'OK', [b' '.join(str(i).encode() for i, row in enumerate(self.mailbox, 1)
                                   if marker in row[3].split(b'\r\n', 1)[0])]
        assert command == 'FETCH' and 'BODY.PEEK[]<' in args[1]
        date, raw = self.mailbox[int(args[0]) - 1][2:]
        description = b'1 (UID ' + args[0] + b' INTERNALDATE ' + date.encode() + b' BODY[]<0> {100}'
        return 'OK', [(description, raw), b')']


class EvidenceIMAP:
    def __init__(self, wire, date=None):
        self.wire, self.date = wire, append_date(PLACEMENT['internaldate']) if date is None else date
        self.logged_out = False

    def list(self):
        return 'OK', [b'(\\HasNoChildren) "/" "Moved history"']

    def select(self, folder, readonly=False):
        assert readonly, 'Date verification must use EXAMINE'
        return 'OK', [b'1']

    def response(self, name):
        return name, [b'99']

    def uid(self, command, *args):
        if command == 'SEARCH':
            return 'OK', [b'7']
        assert command == 'FETCH' and 'BODY.PEEK[]<' in args[1] and 'INTERNALDATE' in args[1]
        date = (' INTERNALDATE ' + self.date).encode() if self.date else b''
        return 'OK', [(b'1 (UID 7' + date + b' BODY[]<0> {100}', self.wire), b')']

    def logout(self):
        self.logged_out = True


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / 'journal'
        self.mailbox = []
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.temp.cleanup()

    def send(self, **changes):
        args = dict(directory=self.directory, source_id='archive-history-1', sender='sender@example.test',
                    recipient=ACCOUNT, raw=RAW, placement=PLACEMENT, account=ACCOUNT,
                    connect=lambda: StoredIMAP(self.mailbox))
        args.update(changes)
        return deliver(**args)

    def state(self):
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            return db.execute('SELECT state FROM deliveries').fetchone()[0]

    def uncertain(self):
        with self.assertRaises(imaplib.IMAP4.abort):
            self.send(connect=lambda: StoredIMAP(self.mailbox, lose_reply=True))
        return self.mailbox[0][3]

    def recover(self, client):
        return reconcile(self.directory, 'archive-history-1', ACCOUNT, account=ACCOUNT, connect=lambda: client)

    def test_explicit_gateway_time_truncation_and_timezone_equivalence(self):
        self.assertEqual(PLACEMENT, archived_placement({'receivedAt': '2020-11-05T05:30:00Z'}))
        self.assertEqual(append_date(PLACEMENT['internaldate']), '"05-Nov-2020 05:30:00 +0000"')
        for date in ('"05-Nov-2020 05:30:00 +0000"', '"05-Nov-2020 00:30:00 -0500"'):
            self.assertEqual(internaldate_epoch(('INTERNALDATE ' + date).encode()), PLACEMENT['internaldate'])

    def test_missing_naive_or_unsupported_date_never_falls_back(self):
        for metadata in ({}, {'Date': '2020-11-05'}, {'receivedAt': None},
                         {'receivedAt': 123}, {'receivedAt': '2020-11-05T05:30:00'},
                         {'receivedAt': '2020-02-30T05:30:00Z'},
                         {'receivedAt': '1960-01-01T00:00:00Z'},
                         {'receivedAt': '2020-11-05T05:30:60Z'},
                         {'receivedAt': '2020-11-05T05:30:00.1234567Z'}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                archived_placement(metadata)

    def test_inbox_unread_exact_original_and_duplicate_free_retry(self):
        client = StoredIMAP(self.mailbox)
        first = self.send(connect=lambda: client)
        folder, flags, date, wire = self.mailbox[0]
        self.assertEqual((folder, flags, date), ('INBOX', None, '"05-Nov-2020 05:30:00 +0000"'))
        self.assertTrue(wire.endswith(RAW))
        self.assertTrue(client.logged_out)
        self.assertEqual(first['placement'], PLACEMENT)
        self.assertEqual(self.send(connect=lambda: self.fail('Unexpected second APPEND')), first)
        self.assertEqual(len(self.mailbox), 1)
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            self.assertEqual(db.execute('SELECT delivery_method,placement,raw FROM deliveries').fetchone(),
                             ('imap-append', placement_json(PLACEMENT), RAW))

    def test_changed_date_folder_method_or_account_never_bypasses_identity(self):
        self.send()
        changed = {**PLACEMENT, 'internaldate': PLACEMENT['internaldate'] + 1}
        for kwargs in ({'placement': changed}, {'placement': {**PLACEMENT, 'folder': 'Sent'}},
                       {'placement': None}, {'account': 'other@example.test'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.send(connect=lambda: self.fail('No connection allowed'), **kwargs)
        self.assertEqual(len(self.mailbox), 1)

    def test_bad_policy_is_refused_before_creating_a_journal(self):
        for placement in ({**PLACEMENT, 'internaldate': True}, {**PLACEMENT, 'internaldate': 1.0},
                          {**PLACEMENT, 'folder': 'INBOX\r\nLOGOUT'},
                          {**PLACEMENT, 'date_source': 'header-Date'}, {}):
            with self.subTest(placement=placement), self.assertRaises(ValueError):
                self.send(placement=placement, connect=lambda: self.fail('No connection allowed'))
        with self.assertRaises(ValueError):
            self.send(account=None)
        self.assertFalse(self.directory.exists())

    def test_original_policy_cannot_change_during_connection(self):
        placement = dict(PLACEMENT)
        def connect():
            placement['internaldate'] += 123
            return StoredIMAP(self.mailbox)
        self.send(placement=placement, connect=connect)
        self.assertEqual(self.mailbox[0][2], append_date(PLACEMENT['internaldate']))

    def test_disconnect_and_no_response_never_automatically_retry(self):
        self.uncertain()
        self.assertEqual(self.state(), 'attempted')
        with self.assertRaises(ReconciliationRequired):
            self.send(connect=lambda: self.fail('No resend after uncertain APPEND'))
        self.assertEqual(len(self.mailbox), 1)

    def test_negative_append_response_is_conservatively_held(self):
        with self.assertRaises(ReconciliationRequired):
            self.send(connect=lambda: StoredIMAP(self.mailbox, status='NO'))
        self.assertEqual(self.state(), 'attempted')
        with self.assertRaises(ReconciliationRequired):
            self.send(connect=lambda: self.fail('NO response must be reviewed before retry'))

    def test_success_response_with_wrong_stored_date_never_confirms_delivery(self):
        with self.assertRaises(ReconciliationRequired):
            self.send(connect=lambda: StoredIMAP(self.mailbox, wrong_date=True))
        self.assertEqual(self.state(), 'attempted')
        with self.assertRaises(ReconciliationRequired):
            self.send(connect=lambda: self.fail('Wrong date must not cause another APPEND'))

    def test_lost_acceptance_recovers_date_and_moved_folder_without_resending(self):
        wire = self.uncertain()
        client = EvidenceIMAP(wire)
        result = self.recover(client)
        self.assertEqual(result['placement'], PLACEMENT)
        self.assertEqual(result['evidence']['internaldate'], PLACEMENT['internaldate'])
        self.assertEqual(result['evidence']['mailbox'], '"Moved history"')
        self.assertTrue(client.logged_out)
        self.assertEqual(self.state(), 'delivered')
        self.assertEqual(self.send(connect=lambda: self.fail('No resend'))['state'], 'delivered')

    def test_wrong_missing_or_ambiguous_date_keeps_acceptance_uncertain(self):
        wire = self.uncertain()
        for date in ('', '"05-Nov-2020 05:30:01 +0000"', '"31-Feb-2020 05:30:00 +0000"',
                     '"05-Nov-2020 05:30:00 +0000" INTERNALDATE "05-Nov-2020 05:30:00 +0000"'):
            with self.subTest(date=date), self.assertRaises(ReconciliationRequired):
                self.recover(EvidenceIMAP(wire, date=date))
            self.assertEqual(self.state(), 'attempted')

    def test_malformed_saved_placement_is_refused_before_imap(self):
        self.uncertain()
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            db.execute('UPDATE deliveries SET placement=?', (json.dumps({**PLACEMENT, 'folder': 'Sent'}),))
            db.commit()
        with self.assertRaises(ValueError):
            reconcile(self.directory, 'archive-history-1', ACCOUNT, account=ACCOUNT,
                      connect=lambda: self.fail('Invalid saved policy reached IMAP'))

    def test_existing_lmtp_receipt_cannot_be_reinterpreted_as_historical_append(self):
        class LMTP:
            def sendmail(self, sender, recipients, raw):
                return {}
            def close(self):
                pass
        self.send(placement=None, connect=LMTP)
        with self.assertRaises(ValueError):
            self.send(connect=lambda: self.fail('Existing LMTP cannot be appended again'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
