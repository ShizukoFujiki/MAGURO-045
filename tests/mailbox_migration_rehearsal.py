"""Offline replay selection and checkpoint refusal; no real mail or sockets."""
from contextlib import closing
import copy
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_delivery import deliver, ReconciliationRequired
from mailbox_inventory import inventory
from mailbox_migration_rehearsal import (backup_digest, fixture, verified_entries,
                                         verify_checkpoint)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.store, self.spool, self.entries = fixture(self.base / 'fixture')
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.temp.cleanup()

    def test_inventory_accounts_for_excluded_records_without_writing_inputs(self):
        before = backup_digest(self.store, self.spool)
        report = inventory(self.store, self.spool)
        self.assertEqual(report['counts']['messages'], {
            'archive-verified': 2, 'local-or-unlinked-legacy': 1, 'unresolved': 1})
        self.assertEqual(report['counts']['archives'], {
            'linked-verified': 2, 'held-or-unacknowledged': 1})
        self.assertFalse(report['delivery_authorized'])
        self.assertEqual(verified_entries(report, self.entries), self.entries)
        self.assertEqual(backup_digest(self.store, self.spool), before)
        self.assertEqual(self.entries[0]['sha256'], self.entries[1]['sha256'])
        self.assertNotEqual(self.entries[0]['recipient'], self.entries[1]['recipient'])

    def test_changed_original_alias_or_identity_refuses_replay_selection(self):
        report = inventory(self.store, self.spool)
        changes = {'raw': b'Changed original.\r\n', 'recipient': self.entries[1]['recipient'],
                   'source_id': 'invented', 'sha256': '0' * 64}
        for key, value in changes.items():
            with self.subTest(key=key):
                entries = copy.deepcopy(self.entries)
                entries[0][key] = value
                with self.assertRaises(ValueError):
                    verified_entries(report, entries)
        with self.assertRaises(ValueError):
            verified_entries(report, self.entries + [self.entries[0]])

    def test_held_or_unresolved_evidence_is_not_replay_permission(self):
        for classification in ('held-or-unacknowledged', 'unresolved'):
            report = inventory(self.store, self.spool)
            report['archives'][0]['classification'] = classification
            with self.assertRaises(ValueError):
                verified_entries(report, self.entries)
        report = inventory(self.store, self.spool)
        report['messages'][0]['classification'] = 'unresolved'
        with self.assertRaises(ValueError):
            verified_entries(report, self.entries)

    def create_journal(self):
        class LMTP:
            def sendmail(self, sender, recipients, raw):
                return {}

            def close(self):
                pass
        journal = self.base / 'journal'
        for entry in self.entries:
            deliver(journal, entry['source_id'], entry['sender'], entry['recipient'],
                    entry['raw'], connect=LMTP)
        return journal

    def no_imap(self, address):
        self.fail('Invalid checkpoint must be refused before any IMAP session')

    def test_missing_journal_record_blocks_resume_before_imap(self):
        journal = self.create_journal()
        with closing(sqlite3.connect(journal / 'delivery.sqlite')) as db:
            db.execute('DELETE FROM deliveries WHERE recipient=?', (self.entries[0]['recipient'],))
            db.commit()
        with self.assertRaises(ReconciliationRequired):
            verify_checkpoint(journal, self.entries, self.no_imap)

    def test_uncertain_corrupt_or_unmarked_journal_blocks_resume_before_imap(self):
        journal = self.create_journal()
        for column, value in (('state', 'attempted'), ('raw', b'changed'),
                              ('delivery_id', None), ('delivery_id', 'bad-marker')):
            with self.subTest(column=column, value=value):
                with closing(sqlite3.connect(journal / 'delivery.sqlite')) as db:
                    # Roll back after the assertion to preserve the known fixture.
                    db.execute(f'UPDATE deliveries SET {column}=?', (value,))
                    db.commit()
                    with self.assertRaises(ReconciliationRequired):
                        verify_checkpoint(journal, self.entries, self.no_imap)
                    for entry in self.entries:
                        db.execute('UPDATE deliveries SET state=?,raw=?,delivery_id=? WHERE recipient=?',
                                   ('delivered', entry['raw'], 'a' * 32, entry['recipient']))
                    db.commit()


if __name__ == '__main__':
    unittest.main(verbosity=2)
