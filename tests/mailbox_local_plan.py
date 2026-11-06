"""Private synthetic snapshot planning; no delivery connections."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_local_plan import candidate, verified_exports
from mailbox_local_rehearsal import fixture, ACCOUNTS
from mailbox_migration_manifest import digest
from mailbox_placement import placement_json
import mailbox_local_rehearsal as rehearsal


class LocalPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store, self.spool, self.review, self.replies = fixture(Path(self.temp.name) / 'fixture')
        self.saved = self.plan()

    def tearDown(self):
        self.temp.cleanup()

    def plan(self):
        return candidate(self.store, self.spool, ACCOUNTS, self.review, reply_ids=self.replies)

    def load(self, saved=None):
        return verified_exports(self.saved if saved is None else saved, self.store, self.spool,
                                ACCOUNTS, self.review, reply_ids=self.replies)

    def test_four_explicit_copies_and_stable_generated_mime(self):
        exports = self.load()
        self.assertEqual(len(exports), 4)
        self.assertEqual(len({(e['source_id'], e['recipient']) for e in exports}), 4)
        self.assertEqual(self.saved, self.plan())
        self.assertFalse(self.saved['delivery_authorized'])
        self.assertFalse(self.saved['original_smtp_mime'])
        for entry in exports:
            placement_json(entry['placement'])
            self.assertNotIn('raw', self.saved['entries'][0])
        self.assertEqual(len({e['sha256'] for e in exports}), 2)

    def test_forged_saved_digest_exclusion_or_folder_never_verifies(self):
        for change in ('folder', 'exclusions', 'authorization'):
            saved = copy.deepcopy(self.saved)
            if change == 'folder':
                saved['entries'][0]['placement']['folder'] = 'Trash'
            elif change == 'exclusions':
                saved['excluded_messages'].append({'legacy_id': 'c' * 32, 'reason': 'invented'})
            else:
                saved['delivery_authorized'] = True
            saved.pop('manifest_sha256')
            saved['manifest_sha256'] = digest(saved)
            with self.assertRaises(ValueError):
                self.load(saved)

    def test_changed_body_mapping_or_review_invalidates_candidate(self):
        (self.store / ('a' * 32) / 'body').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.load()
        self.saved = self.plan()
        self.review['a' * 32] = self.review['a' * 32][:1]
        with self.assertRaises(ValueError):
            self.load()

    def test_wrong_owner_duplicate_copy_unknown_record_or_folder_refused(self):
        original = copy.deepcopy(self.review)
        for copies in ([{'account': 'maildev@hymecymeyseh.fun', 'folder': 'INBOX'}],
                       [original['a' * 32][0]] * 2,
                       [{'account': 'maildev@hymecymeyseh.fun', 'folder': 'Trash'}]):
            self.review['a' * 32] = copies
            with self.assertRaises(ValueError):
                self.plan()
        self.review = original
        self.review['c' * 32] = original['a' * 32]
        with self.assertRaises(ValueError):
            self.plan()

    def test_missing_reply_evidence_excluded_and_unselected_records_accounted(self):
        self.replies = {}
        plan = self.plan()
        self.assertEqual(len(plan['entries']), 2)
        self.assertEqual(plan['excluded_messages'], [{'legacy_id': 'b' * 32, 'reason': 'reply-target-unverified'}])
        self.review = {}
        plan = self.plan()
        self.assertEqual(len(plan['excluded_messages']), 2)
        self.assertEqual(plan['entries'], [])

    def test_source_key_cannot_be_reclassified_as_local(self):
        path = self.store / ('a' * 32) / 'metadata'
        meta = json.loads(path.read_bytes())
        meta['source_key'] = '0' * 64
        path.write_text(json.dumps(meta))
        with self.assertRaises(ValueError):
            self.plan()

    def test_changed_account_mapping_and_symlink_refused(self):
        accounts = dict(ACCOUNTS)
        accounts['maildev@hymecymeyseh.fun'] = 'changed@example.test'
        with self.assertRaises(ValueError):
            verified_exports(self.saved, self.store, self.spool, accounts,
                             self.review, reply_ids=self.replies)
        body = self.store / ('a' * 32) / 'body'
        body.unlink()
        body.symlink_to(self.store / ('b' * 32) / 'body')
        with self.assertRaises((OSError, ValueError)):
            self.plan()

    def test_rehearsal_refuses_forged_plan_before_any_connection(self):
        for mutation in ('digest', 'placement', 'exclusion'):
            base = Path(self.temp.name) / mutation
            base.mkdir(mode=0o700)

            def altered(path, value):
                saved = copy.deepcopy(value)
                if mutation == 'placement':
                    saved['entries'][0]['placement']['folder'] = 'INBOX'
                    saved['entries'][0]['placement']['internaldate'] += 1
                elif mutation == 'exclusion':
                    saved['entries'] = []
                else:
                    saved['entries'][0]['sha256'] = '0' * 64
                saved.pop('manifest_sha256')
                saved['manifest_sha256'] = digest(saved)
                path.write_text(json.dumps(saved))
                path.chmod(0o600)

            def forbidden(*args):
                self.fail('Invalid local plan reached mailbox connection or checkpoint')

            with patch.object(rehearsal, 'write_report', side_effect=altered), self.assertRaises(ValueError):
                rehearsal.exercise(base, imap=forbidden, checkpoint=forbidden)


if __name__ == '__main__':
    unittest.main(verbosity=2)
