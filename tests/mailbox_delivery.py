"""Delivery retries, uncertainty and restart recovery against a real journal."""
import hashlib
from contextlib import closing
import importlib.util
import multiprocessing
import os
from pathlib import Path
import smtplib
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

spec = importlib.util.spec_from_file_location(
    'delivery', Path(__file__).resolve().parents[1] / 'scripts/mailbox_delivery.py')
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)
RAW = b'From: sender@example.com\r\nSubject: Original\r\n\r\nbody\r\n'
RECIPIENT = 'pilot@hymecymeyseh.fun'


class Client:
    def __init__(self, action):
        self.action = action

    def sendmail(self, sender, recipients, raw):
        return self.action(sender, recipients, raw)

    def close(self):
        pass


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / 'journal'
        self.sent = []

    def tearDown(self):
        self.temp.cleanup()

    def send(self, sender, recipients, raw):
        self.sent.append((sender, recipients, raw))
        return {}

    def deliver(self, **changes):
        args = dict(directory=self.directory, source_id='archive-1',
                    sender='sender@example.com', recipient=RECIPIENT, raw=RAW,
                    connect=lambda: Client(self.send))
        args.update(changes)
        return delivery.deliver(**args)

    def test_persist_original_and_receipt_then_skip_restarted_retry(self):
        first = self.deliver()
        self.assertEqual(first['sha256'], hashlib.sha256(RAW).hexdigest())
        self.assertEqual(first, self.deliver(connect=lambda: self.fail('Unexpected resend')))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][:2], ('sender@example.com', [RECIPIENT]))
        self.assertTrue(self.sent[0][2].endswith(RAW))
        self.assertTrue(self.sent[0][2].startswith(b'X-Mailbridge-Delivery-ID: '))
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            self.assertEqual(db.execute('SELECT raw,state FROM deliveries').fetchone(),
                             (RAW, 'delivered'))
        self.assertEqual((self.directory.stat().st_mode & 0o777), 0o700)
        self.assertEqual(((self.directory / 'delivery.sqlite').stat().st_mode & 0o777), 0o600)

    def test_changed_original_or_envelope_cannot_reuse_source(self):
        self.deliver()
        for changes in ({'raw': RAW + b'changed\r\n'}, {'sender': 'other@example.com'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.deliver(**changes)
        self.assertEqual(len(self.sent), 1)

    def test_directory_entries_are_synced_before_connect(self):
        events = []
        original = delivery.sync_directory
        def synced(path):
            original(path)
            events.append(Path(path))
        def connect():
            self.assertIn(self.directory.parent, events)
            self.assertIn(self.directory, events)
            return Client(self.send)
        with patch.object(delivery, 'sync_directory', side_effect=synced):
            self.deliver(connect=connect)
        self.assertEqual(len(self.sent), 1)

    def test_parent_sync_failure_prevents_send_and_retry_resyncs(self):
        original = delivery.sync_directory
        def failed(path):
            if Path(path) == self.directory.parent:
                raise OSError('Injected parent-directory sync failure')
            original(path)
        with patch.object(delivery, 'sync_directory', side_effect=failed):
            with self.assertRaises(OSError):
                self.deliver()
        self.assertTrue(self.directory.exists())
        self.assertEqual(self.sent, [])
        # The directory now exists, but still needs syncing on retry.
        with patch.object(delivery, 'sync_directory', wraps=original) as sync:
            self.deliver()
        self.assertIn((self.directory.parent,), [call.args for call in sync.call_args_list])

    def test_database_directory_sync_failure_resumes_ready_without_duplicate(self):
        original = delivery.sync_directory
        def failed(path):
            if Path(path) == self.directory:
                raise OSError('Injected database-directory sync failure')
            original(path)
        with patch.object(delivery, 'sync_directory', side_effect=failed):
            with self.assertRaises(OSError):
                self.deliver()
        self.assertEqual(self.sent, [])
        with closing(sqlite3.connect(self.directory / 'delivery.sqlite')) as db:
            self.assertEqual(db.execute('SELECT state FROM deliveries').fetchone(), ('ready',))
        def connect():
            self.assertIn((self.directory,), [call.args for call in sync.call_args_list])
            return Client(self.send)
        with patch.object(delivery, 'sync_directory', wraps=original) as sync:
            self.deliver(connect=connect)
        self.assertEqual(len(self.sent), 1)

    def test_uncertain_acceptance_requires_reconciliation(self):
        def lose_reply(*args):
            self.sent.append(args)
            raise smtplib.SMTPServerDisconnected('Final reply lost')
        with self.assertRaises(smtplib.SMTPServerDisconnected):
            self.deliver(connect=lambda: Client(lose_reply))
        with self.assertRaises(delivery.ReconciliationRequired):
            self.deliver()
        self.assertEqual(len(self.sent), 1)

    def test_process_crash_during_send_blocks_retry(self):
        # Fork a process that dies after the network-attempt boundary, bypassing
        # normal cleanup. The committed attempt must survive and prevent resend.
        def crash():
            self.deliver(connect=lambda: Client(lambda *args: os._exit(73)))
        process = multiprocessing.get_context('fork').Process(target=crash)
        process.start()
        process.join(timeout=10)
        self.assertFalse(process.is_alive())
        self.assertEqual(process.exitcode, 73)
        with self.assertRaises(delivery.ReconciliationRequired):
            self.deliver()
        self.assertEqual(self.sent, [])

    def test_known_temporary_failure_can_retry(self):
        def defer(*args):
            raise smtplib.SMTPDataError(451, b'try later')
        with self.assertRaises(smtplib.SMTPDataError):
            self.deliver(connect=lambda: Client(defer))
        self.assertEqual(self.deliver()['state'], 'delivered')
        self.assertEqual(len(self.sent), 1)

    def test_known_recipient_rejection_is_not_retried(self):
        def reject(*args):
            raise smtplib.SMTPRecipientsRefused({RECIPIENT: (550, b'unknown')})
        with self.assertRaises(smtplib.SMTPRecipientsRefused):
            self.deliver(connect=lambda: Client(reject))
        with self.assertRaises(delivery.ReconciliationRequired):
            self.deliver()

    def test_changed_recipient_has_independent_delivery(self):
        self.deliver()
        self.deliver(recipient='other@hymecymeyseh.fun')
        self.assertEqual(len(self.sent), 2)

    def test_legacy_journal_preserves_ready_delivered_and_uncertain_states(self):
        self.directory.mkdir(mode=0o700)
        for old_state in ('ready', 'delivered', 'attempted'):
            folder = self.directory / old_state
            folder.mkdir(mode=0o700)
            database = folder / 'delivery.sqlite'
            fd = os.open(database, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.close(fd)
            with closing(sqlite3.connect(database)) as db:
                db.execute('CREATE TABLE deliveries (source_id TEXT,recipient TEXT,sender TEXT,'
                           'digest TEXT,raw BLOB,state TEXT,PRIMARY KEY(source_id,recipient))')
                db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?)',
                           ('archive-1', RECIPIENT, 'sender@example.com',
                            hashlib.sha256(RAW).hexdigest(), RAW, old_state))
                db.commit()
            with self.subTest(state=old_state):
                if old_state == 'attempted':
                    with self.assertRaises(delivery.ReconciliationRequired):
                        self.deliver(directory=folder)
                elif old_state == 'delivered':
                    self.assertEqual(self.deliver(directory=folder,
                        connect=lambda: self.fail('Confirmed legacy mail must not resend'))['state'], 'delivered')
                else:
                    self.assertEqual(self.deliver(directory=folder)['state'], 'delivered')
            with closing(sqlite3.connect(database)) as db:
                row = db.execute('SELECT state,raw,delivery_id FROM deliveries').fetchone()
            self.assertEqual(row[:2], ('attempted' if old_state == 'attempted' else 'delivered', RAW))
            self.assertEqual(row[2] is not None, old_state == 'ready')
        self.assertEqual(len(self.sent), 1)

    def test_unsafe_input_never_connects(self):
        for changes in ({'raw': b'bare\n'}, {'raw': b'no ending'},
                        {'raw': b'X-Mailbridge-Delivery-ID: forged\r\n' + RAW},
                        {'recipient': 'victim@example.com\r\nRCPT TO:<other@example.com>'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.deliver(connect=lambda: self.fail('Unexpected connection'), **changes)


if __name__ == '__main__':
    unittest.main(verbosity=2)
