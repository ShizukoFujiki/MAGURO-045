"""Offline replay selection and checkpoint refusal; no real mail or sockets."""
from contextlib import closing
import copy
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
from mailbox_inventory import inventory
from mailbox_inventory import write_report
from mailbox_migration_manifest import candidate, digest
import mailbox_migration_rehearsal as rehearsal
from mailbox_migration_rehearsal import (backup_digest, fixture, verified_entries,
                                         verify_checkpoint, ALIASES)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.store, self.spool, self.entries = fixture(self.base / 'fixture')
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()
        self.path = self.base / 'candidate.json'
        write_report(self.path, candidate(self.store, self.spool, ALIASES))

    def tearDown(self):
        self.network.stop()
        self.temp.cleanup()

    def selected(self):
        return verified_entries(self.store, self.spool, self.path, self.entries)

    def replace_candidate(self, saved):
        saved = copy.deepcopy(saved)
        saved.pop('manifest_sha256', None)
        saved['manifest_sha256'] = digest(saved)
        self.path.write_text(json.dumps(saved))

    def test_inventory_accounts_for_excluded_records_without_writing_inputs(self):
        before = backup_digest(self.store, self.spool)
        report = inventory(self.store, self.spool)
        self.assertEqual(report['counts']['messages'], {
            'archive-verified': 2, 'local-or-unlinked-legacy': 1, 'unresolved': 1})
        self.assertEqual(report['counts']['archives'], {
            'linked-verified': 2, 'held-or-unacknowledged': 1})
        self.assertFalse(report['delivery_authorized'])
        self.assertEqual(self.selected(), self.entries)
        self.assertEqual(backup_digest(self.store, self.spool), before)
        self.assertEqual(self.entries[0]['sha256'], self.entries[1]['sha256'])
        self.assertNotEqual(self.entries[0]['recipient'], self.entries[1]['recipient'])
        self.assertTrue(self.entries[0]['source_id'].startswith('archive-sha256:'))
        self.assertNotEqual(self.entries[0]['sender'], 'synthetic@example.test')
        self.assertFalse(json.loads(self.path.read_bytes())['delivery_authorized'])

    def test_changed_original_alias_or_identity_refuses_replay_selection(self):
        original = json.loads(self.path.read_bytes())
        changes = {'recipient': self.entries[1]['recipient'], 'source_id': 'invented',
                   'source_sha256': '0' * 64, 'envelope_sender': 'other@example.test'}
        for key, value in changes.items():
            with self.subTest(key=key):
                saved = copy.deepcopy(original)
                saved['entries'][0][key] = value
                self.replace_candidate(saved)
                with self.assertRaises(ValueError):
                    self.selected()
        saved = copy.deepcopy(original)
        saved['entries'].append(copy.deepcopy(saved['entries'][0]))
        self.replace_candidate(saved)
        with self.assertRaises(ValueError):
            self.selected()

    def test_held_or_unresolved_evidence_is_not_replay_permission(self):
        original = json.loads(self.path.read_bytes())
        for key in ('excluded_messages', 'excluded_archives'):
            saved = copy.deepcopy(original)
            saved[key] = []
            self.replace_candidate(saved)
            with self.assertRaises(ValueError):
                self.selected()
        saved = copy.deepcopy(original)
        saved['delivery_authorized'] = True
        self.replace_candidate(saved)
        with self.assertRaises(ValueError):
            self.selected()

    def test_changed_backups_and_changed_aliases_invalidate_saved_candidate(self):
        body = self.store / ('1' * 32) / 'body'
        original = body.read_bytes()
        body.write_bytes(b'Changed body after candidate creation')
        with self.assertRaises(ValueError):
            self.selected()
        body.write_bytes(original)
        reversed_aliases = dict(zip(ALIASES, reversed(list(ALIASES.values()))))
        with patch.object(rehearsal, 'ALIASES', reversed_aliases), self.assertRaises(ValueError):
            self.selected()

    def test_verified_candidate_alone_does_not_authorize_arbitrary_fixture(self):
        other_store, other_spool, other_entries = fixture(self.base / 'other-fixture')
        other_path = self.base / 'other-candidate.json'
        write_report(other_path, candidate(other_store, other_spool, ALIASES))
        # This other generated candidate verifies against its own backups, but
        # is not the exact fixture the current synthetic harness approved.
        different_expected = copy.deepcopy(other_entries)
        different_expected[0]['raw'] += b'Unapproved bytes.\r\n'
        with self.assertRaises(ValueError):
            verified_entries(other_store, other_spool, other_path, different_expected)

    def test_replay_preflight_refuses_stale_or_edited_candidates_before_connecting(self):
        for mutation in ('recipient', 'exclusions', 'stale-backup'):
            with self.subTest(mutation=mutation):
                base = self.base / ('exercise-' + mutation)
                base.mkdir(mode=0o700)

                def edited(path, value):
                    write_report(path, value)
                    if mutation == 'stale-backup':
                        (base / 'migration-fixture/store' / ('3' * 32) / 'body').write_bytes(b'changed')
                    else:
                        saved = copy.deepcopy(value)
                        if mutation == 'recipient':
                            saved['entries'][0]['recipient'] = 'third@hymecymeyseh.fun'
                        else:
                            saved['excluded_archives'] = []
                        saved.pop('manifest_sha256')
                        saved['manifest_sha256'] = digest(saved)
                        path.write_text(json.dumps(saved))

                def no_connection(*args):
                    self.fail('Invalid candidate reached delivery, IMAP or checkpoint')

                with patch.object(rehearsal, 'write_report', side_effect=edited), self.assertRaises(ValueError):
                    rehearsal.exercise(base, lmtp=no_connection, imap=no_connection, checkpoint=no_connection)

    def test_historical_selection_binds_gateway_date_and_rejects_missing_time(self):
        selected = rehearsal.historical_entries(self.store, self.spool, self.path, self.entries)
        self.assertEqual(selected[0]['placement'], selected[1]['placement'])
        self.assertEqual(selected[0]['placement']['internaldate'], 1604554200)
        for value in (None, '2020-11-05T00:30:00', 'invalid'):
            meta_path = self.spool / (self.entries[0]['archive_id'] + '.json')
            meta = json.loads(meta_path.read_bytes())
            meta['kv_metadata']['receivedAt'] = value
            meta_path.write_text(json.dumps(meta))
            self.path.unlink()
            write_report(self.path, candidate(self.store, self.spool, ALIASES))
            with self.assertRaises(ValueError):
                rehearsal.historical_entries(self.store, self.spool, self.path, self.entries)

    def test_checkpoint_refuses_changed_delivery_method_or_date_before_imap(self):
        journal = self.create_journal()
        for method, placement in (('imap-append', None), ('lmtp', '{}')):
            with closing(sqlite3.connect(journal / 'delivery.sqlite')) as db:
                db.execute('UPDATE deliveries SET delivery_method=?,placement=?', (method, placement))
                db.commit()
            with self.assertRaises(ReconciliationRequired):
                verify_checkpoint(journal, self.entries, self.no_imap)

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
