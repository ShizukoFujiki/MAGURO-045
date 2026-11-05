"""Strict backend-separated receipts, private local persistence and recovery."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from fetch_inbound import decode_receipt, receipt_key
from canonical_archive import CanonicalArchive
from mailbox_canonical_ingress import receipt
from mailbox_delivery import ReconciliationRequired

KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'
ACCOUNT = 'maildev@hymecymeyseh.fun'
RAW = b'From: sender@example.test\r\n\r\nBody\r\n'
SHA = hashlib.sha256(RAW).hexdigest()
V2 = receipt(KEY, SHA, ACCOUNT, 'a' * 32)
V1 = {'version': 1, 'state': 'imported', 'key': KEY, 'source_key': SHA,
      'recipient': ACCOUNT, 'message_id': 'b' * 32}


class KV:
    def __init__(self):
        self.receipt = None
        self.writes = 0
        self.lose_response = False
    def get_value(self, key, *, missing_ok=False):
        if key == KEY:
            return RAW
        assert key == receipt_key(KEY)
        return None if self.receipt is None else json.dumps(self.receipt).encode()
    def get_metadata(self, key):
        return {'envelopeTo': ACCOUNT, 'envelopeFrom': 'sender@example.test'}
    def put_receipt(self, key, value):
        self.writes += 1
        self.receipt = copy.deepcopy(value)
        if self.lose_response:
            self.lose_response = False
            raise TimeoutError('Synthetic lost receipt response')


class ReceiptTests(unittest.TestCase):
    def decode(self, value, backend='canonical', accounts=frozenset({ACCOUNT})):
        return decode_receipt(json.dumps(value).encode(), KEY, backend=backend, accounts=accounts)

    def test_versions_are_explicit_and_not_interchangeable(self):
        self.assertEqual(self.decode(V1, 'legacy'), V1)
        self.assertEqual(self.decode(V2), V2)
        for value, backend in ((V1, 'canonical'), (V2, 'legacy')):
            with self.assertRaises(ValueError):
                self.decode(value, backend)
        self.assertEqual(self.decode(V1, 'either'), V1)
        self.assertEqual(self.decode(V2, 'either'), V2)

    def test_canonical_schema_account_and_identity_must_match(self):
        for field, value in (('version', True), ('backend', 'legacy'), ('state', 'imported'),
                             ('key', 'other'), ('source_id', 'invented'), ('delivery_id', 'invalid'),
                             ('recipient', 'other@example.test'), ('source_key', 'invalid')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.decode({**V2, field: value})
        with self.assertRaises(ValueError):
            self.decode({**V2, 'message_id': 'b' * 32})
        for accounts in (None, set(), [ACCOUNT]):
            with self.assertRaises(ValueError):
                self.decode(V2, accounts=accounts)

    def test_duplicate_properties_and_oversized_receipts_refused(self):
        value = json.dumps(V2).encode()
        for raw in (b'{"version":2,' + value[1:], b' ' * 4097):
            with self.assertRaises(ValueError):
                decode_receipt(raw, KEY, backend='canonical', accounts={ACCOUNT})


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.spool = Path(self.temp.name)
        self.path = self.spool / KEY.removeprefix('pending/')
        self.path.write_bytes(RAW)
        self.path.chmod(0o600)
        self.kv = KV()
        self.adapter = CanonicalArchive(self.kv, self.spool, {ACCOUNT})
    def tearDown(self):
        self.temp.cleanup()

    def test_remote_success_and_private_local_receipt_are_separate(self):
        self.adapter.put_receipt(KEY, V2)
        local = self.path.with_suffix('.canonical-ack.json')
        self.assertFalse(local.exists())
        self.adapter.save_local_receipt(KEY, V2)
        self.assertEqual(self.adapter.local(KEY), V2)
        self.assertEqual(local.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.path.with_suffix('.ack.json').exists())

    def test_lost_reply_recovers_local_receipt_without_another_remote_write(self):
        self.kv.lose_response = True
        with self.assertRaises(TimeoutError):
            self.adapter.put_receipt(KEY, V2)
        self.assertEqual(self.adapter.get_receipt(KEY), V2)
        self.adapter.save_local_receipt(KEY, V2)
        self.assertEqual(self.kv.writes, 1)

    def test_legacy_or_conflicting_receipts_are_never_overwritten(self):
        self.kv.receipt = V1
        with self.assertRaises(ValueError):
            self.adapter.put_receipt(KEY, V2)
        self.kv.receipt = {**V2, 'delivery_id': 'c' * 32}
        with self.assertRaises(ReconciliationRequired):
            self.adapter.put_receipt(KEY, V2)
        self.assertEqual(self.kv.writes, 0)

    def test_local_receipt_and_original_mismatch_blocks_recovery(self):
        self.adapter.put_receipt(KEY, V2)
        self.adapter.save_local_receipt(KEY, V2)
        self.path.write_bytes(RAW + b'changed')
        with self.assertRaises(ReconciliationRequired):
            self.adapter.get_receipt(KEY)

    def test_unconfirmed_upstream_and_bad_paths_never_create_local_receipt(self):
        with self.assertRaises(ReconciliationRequired):
            self.adapter.save_local_receipt(KEY, V2)
        with self.assertRaises(ValueError):
            self.adapter.path('../other.eml')
        self.assertFalse(self.path.with_suffix('.canonical-ack.json').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
