"""Synthetic cooperating ownership and canonical acknowledgment tests."""
from contextlib import contextmanager
import copy
from pathlib import Path
import smtplib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_ingress_owner import initialize, transition, writer, OwnershipRequired
from mailbox_canonical_ingress import receive, Held
from mailbox_delivery import ReconciliationRequired

ACCOUNT = 'pilot@hymecymeyseh.fun'
KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'
RAW = b'From: sender@example.test\r\nSubject: Ingress\r\n\r\nOriginal body\r\n'


class Archive:
    def __init__(self):
        self.raw = RAW
        self.metadata = {'envelopeTo': ACCOUNT, 'envelopeFrom': 'sender@example.test'}
        self.receipt = None
        self.writes = 0
        self.lose_reply = False

    def get_value(self, key):
        return self.raw

    def get_metadata(self, key):
        return dict(self.metadata)

    def get_receipt(self, key):
        return copy.deepcopy(self.receipt)

    def put_receipt(self, key, value):
        self.writes += 1
        self.receipt = copy.deepcopy(value)
        if self.lose_reply:
            self.lose_reply = False
            raise TimeoutError('Synthetic lost acknowledgment response')


class IngressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.owner = self.root / 'owner'
        self.owner.mkdir(mode=0o700)
        initialize(self.owner, [ACCOUNT])
        self.journal = self.root / 'journal'
        self.archive = Archive()
        self.sends = 0
        self.lost_delivery_reply = False
        self.locator = patch('mailbox_canonical_ingress.locate', return_value={'mailbox': 'INBOX', 'uid': 1})
        self.locate = self.locator.start()

    def tearDown(self):
        self.locator.stop()
        self.temp.cleanup()

    def activate(self):
        transition(self.owner, ACCOUNT, 0, 'legacy', 'paused')
        transition(self.owner, ACCOUNT, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)

    def lmtp(self):
        test = self
        class Client:
            def sendmail(self, sender, recipients, raw):
                test.sends += 1
                if test.lost_delivery_reply:
                    raise smtplib.SMTPServerDisconnected('Synthetic lost delivery reply')
                return {}
            def close(self):
                pass
        return Client()

    @contextmanager
    def imap(self, account):
        self.assertEqual(account, ACCOUNT)
        yield object()

    def receive(self, screening=lambda raw, metadata: 'eligible'):
        return receive(self.owner, self.journal, KEY, ACCOUNT, RAW, archive=self.archive,
                       screening=screening, lmtp=self.lmtp, imap=self.imap)

    def test_gate_requires_pause_checkpoint_and_excludes_other_writer(self):
        with writer(self.owner, ACCOUNT, 'legacy'):
            with self.assertRaises(OwnershipRequired):
                transition(self.owner, ACCOUNT, 0, 'legacy', 'paused')
            with self.assertRaises(OwnershipRequired):
                self.receive()
        with self.assertRaises(OwnershipRequired):
            transition(self.owner, ACCOUNT, 0, 'legacy', 'canonical', checkpoint_sha256='a' * 64)
        transition(self.owner, ACCOUNT, 0, 'legacy', 'paused')
        with self.assertRaises(OwnershipRequired):
            transition(self.owner, ACCOUNT, 1, 'paused', 'canonical')
        with self.assertRaises(OwnershipRequired):
            with writer(self.owner, ACCOUNT, 'legacy'):
                pass
        transition(self.owner, ACCOUNT, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)
        with self.assertRaises(OwnershipRequired):
            with writer(self.owner, ACCOUNT, 'legacy'):
                pass

    def test_verified_receipt_and_repeat_have_one_delivery_only(self):
        self.activate()
        result = self.receive()
        self.assertEqual(result['receipt']['version'], 2)
        self.assertEqual(result['receipt']['backend'], 'dovecot')
        self.assertNotIn('message_id', result['receipt'])
        self.assertEqual(self.receive()['receipt'], result['receipt'])
        self.assertEqual(self.sends, 1)
        self.assertEqual(self.archive.writes, 1)
        self.assertEqual(self.locate.call_count, 2)

    def test_no_ownership_or_failed_screening_cannot_deliver_or_acknowledge(self):
        with self.assertRaises(OwnershipRequired):
            self.receive()
        self.activate()
        with self.assertRaises(Held):
            self.receive(screening=lambda raw, metadata: 'authentication-not-passing-or-aligned')
        self.assertEqual(self.sends, 0)
        self.assertEqual(self.archive.writes, 0)

    def test_original_or_recipient_mismatch_refused_before_delivery(self):
        self.activate()
        self.archive.raw += b'changed'
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.archive.raw = RAW
        self.archive.metadata['envelopeTo'] = 'other@example.test'
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.assertEqual(self.sends, 0)

    def test_failed_mailbox_proof_never_acknowledges_or_resends(self):
        self.activate()
        self.locate.side_effect = ReconciliationRequired('No exact mailbox evidence')
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.assertEqual(self.archive.writes, 0)
        self.locate.side_effect = None
        self.receive()
        self.assertEqual(self.sends, 1)

    def test_lost_ack_reply_recovers_without_resending_or_overwriting(self):
        self.activate()
        self.archive.lose_reply = True
        with self.assertRaises(TimeoutError):
            self.receive()
        self.receive()
        self.assertEqual(self.sends, 1)
        self.assertEqual(self.archive.writes, 1)

    def test_lost_delivery_reply_is_uncertain_without_ack_or_resend(self):
        self.activate()
        self.lost_delivery_reply = True
        with self.assertRaises(smtplib.SMTPServerDisconnected):
            self.receive()
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.assertEqual(self.sends, 1)
        self.assertEqual(self.archive.writes, 0)

    def test_old_or_conflicting_upstream_receipt_requires_reconciliation(self):
        self.activate()
        self.archive.receipt = {'version': 1, 'message_id': 'b' * 32}
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.assertEqual(self.sends, 0)

    def test_transition_stale_generation_or_unreviewed_rollback_refused(self):
        self.activate()
        with self.assertRaises(OwnershipRequired):
            transition(self.owner, ACCOUNT, 1, 'canonical', 'paused')
        transition(self.owner, ACCOUNT, 2, 'canonical', 'paused')
        with self.assertRaises(OwnershipRequired):
            transition(self.owner, ACCOUNT, 3, 'paused', 'legacy')

    def test_changed_upstream_metadata_after_delivery_cannot_acknowledge(self):
        self.activate()
        original = dict(self.archive.metadata)
        def changed(*args, **kwargs):
            self.archive.metadata['envelopeFrom'] = 'changed@example.test'
            return {'mailbox': 'INBOX', 'uid': 1}
        self.locate.side_effect = changed
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.assertEqual(self.archive.writes, 0)
        self.archive.metadata = original
        self.locate.side_effect = None
        self.receive()
        self.assertEqual(self.sends, 1)

    def test_conflicting_receipt_after_mailbox_proof_is_never_overwritten(self):
        self.activate()
        def changed(*args, **kwargs):
            self.archive.receipt = {'version': 1, 'message_id': 'b' * 32}
            return {'mailbox': 'INBOX', 'uid': 1}
        self.locate.side_effect = changed
        with self.assertRaises(ReconciliationRequired):
            self.receive()
        self.assertEqual(self.archive.writes, 0)
        self.assertEqual(self.archive.receipt['version'], 1)

    def test_initialization_and_public_or_symlinked_checkpoint_fail_closed(self):
        with self.assertRaises(OwnershipRequired):
            initialize(self.owner, [ACCOUNT])
        path = self.owner / 'ownership.json'
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.receive()
        path.chmod(0o600)
        backup = self.owner / 'saved.json'
        path.rename(backup)
        path.symlink_to(backup)
        with self.assertRaises(OSError):
            self.receive()


if __name__ == '__main__':
    unittest.main(verbosity=2)
