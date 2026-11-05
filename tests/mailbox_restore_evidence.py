"""Generated receipt/raw/journal evidence; no real archive, mail or network."""
from contextlib import closing, contextmanager
import hashlib
import imaplib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_delivery import deliver
from mailbox_canonical_ingress import receipt
from mailbox_restore_evidence import inspect
from mailbox_reconcile import MessageNotFound

ACCOUNT = 'maildev@hymecymeyseh.fun'
RAW = b'From: synthetic@example.test\r\n\r\nPost-checkpoint body\r\n'
SHA = hashlib.sha256(RAW).hexdigest()
KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'
META = {'envelopeTo': ACCOUNT, 'envelopeFrom': 'bounce@example.test'}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.journal = Path(self.temp.name) / 'journal'
        class LMTP:
            def sendmail(self, *args):
                return {}
            def close(self):
                pass
        deliver(self.journal, 'archive-sha256:' + SHA, META['envelopeFrom'], ACCOUNT, RAW, connect=LMTP)
        with closing(sqlite3.connect(self.journal / 'delivery.sqlite')) as db:
            marker = db.execute('SELECT delivery_id FROM deliveries').fetchone()[0]
        self.receipt = receipt(KEY, SHA, ACCOUNT, marker)
        self.proof = patch('mailbox_restore_evidence.locate', return_value={'uid': 1})
        self.locator = self.proof.start()
    def tearDown(self):
        self.proof.stop()
        self.temp.cleanup()
    @contextmanager
    def imap(self, account):
        self.assertEqual(account, ACCOUNT)
        yield object()
    def inspect(self):
        return inspect(self.journal, self.receipt, RAW, META, accounts={ACCOUNT}, imap=self.imap)

    def test_matching_evidence_is_read_only_and_never_authorizes_delivery(self):
        before = (self.journal / 'delivery.sqlite').read_bytes()
        result = self.inspect()
        self.assertEqual(result['verdict'], 'verified')
        self.assertFalse(result['delivery_authorized'])
        self.assertEqual((self.journal / 'delivery.sqlite').read_bytes(), before)

    def test_missing_post_checkpoint_row_and_mail_are_explicit(self):
        with closing(sqlite3.connect(self.journal / 'delivery.sqlite')) as db:
            db.execute('DELETE FROM deliveries')
            db.commit()
        self.locator.side_effect = MessageNotFound('Synthetic missing message')
        result = self.inspect()
        self.assertEqual((result['journal_evidence'], result['mailbox_evidence']), ('missing', 'missing'))
        self.assertEqual(result['verdict'], 'review-required')

    def test_mailbox_copy_without_journal_does_not_recreate_a_journal(self):
        missing = Path(self.temp.name) / 'absent'
        result = inspect(missing, self.receipt, RAW, META, accounts={ACCOUNT}, imap=self.imap)
        self.assertEqual(result['mailbox_evidence'], 'matched')
        self.assertEqual(result['journal_evidence'], 'missing')
        self.assertEqual(result['verdict'], 'review-required')
        self.assertFalse(missing.exists())

    def test_uncertain_journal_is_not_silently_promoted(self):
        with closing(sqlite3.connect(self.journal / 'delivery.sqlite')) as db:
            db.execute("UPDATE deliveries SET state='attempted'")
            db.commit()
        result = self.inspect()
        self.assertEqual(result['journal_evidence'], 'uncertain')
        self.assertEqual(result['verdict'], 'review-required')
        with closing(sqlite3.connect(self.journal / 'delivery.sqlite')) as db:
            self.assertEqual(db.execute('SELECT state FROM deliveries').fetchone()[0], 'attempted')

    def test_conflicting_or_public_journal_cannot_certify_restore(self):
        with closing(sqlite3.connect(self.journal / 'delivery.sqlite')) as db:
            db.execute("UPDATE deliveries SET delivery_id=?", ('0' * 32,))
            db.commit()
        self.assertEqual(self.inspect()['journal_evidence'], 'conflict')
        (self.journal / 'delivery.sqlite').chmod(0o644)
        self.assertEqual(self.inspect()['journal_evidence'], 'unreadable')

    def test_different_source_or_account_is_refused_before_mailbox_access(self):
        for raw, metadata in ((RAW + b'changed', META), (RAW, {**META, 'envelopeTo': 'other@example.test'})):
            with self.assertRaises(ValueError):
                inspect(self.journal, self.receipt, raw, metadata, accounts={ACCOUNT}, imap=self.imap)
        self.locator.assert_not_called()

    def test_unavailable_mailbox_does_not_disclose_server_errors_or_claim_verified(self):
        self.locator.side_effect = imaplib.IMAP4.error('synthetic-private-server-error')
        result = self.inspect()
        self.assertEqual(result['mailbox_evidence'], 'unavailable-or-ambiguous')
        self.assertEqual(result['verdict'], 'review-required')
        self.assertNotIn('synthetic-private-server-error', json.dumps(result))


if __name__ == '__main__':
    unittest.main(verbosity=2)
