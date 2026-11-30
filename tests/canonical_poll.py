"""Canonical dispatcher: fake upstream and mailbox proof, real private receipts/journal."""
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from canonical_poll import poll_once
from fetch_inbound import receipt_key
from mailbox_ingress_owner import initialize, transition
from canonical_screening import fixture, ACCOUNT, META

KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'


class KV:
    def __init__(self):
        self.raw = {KEY: fixture()}
        self.metadata = {KEY: dict(META)}
        self.receipts = {}
        self.calls = Counter()
        self.lose_once = False
    def list_keys(self, *, prefix, cursor, limit):
        self.calls['list'] += 1
        return {'keys': [{'name': k, 'metadata': v} for k, v in self.metadata.items()], 'cursor': None}
    def get_value(self, key, *, missing_ok=False):
        self.calls['read'] += 1
        return self.receipts.get(key) if key.startswith('processed/') else self.raw[key]
    def get_metadata(self, key):
        self.calls['metadata'] += 1
        return dict(self.metadata[key])
    def put_receipt(self, key, value):
        self.calls['write'] += 1
        self.receipts[receipt_key(key)] = json.dumps(value).encode()
        if self.lose_once:
            self.lose_once = False
            raise TimeoutError('Synthetic lost write response')


class PollTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.spool, self.journal, self.owner = [self.root / p for p in ('spool', 'journal', 'owner')]
        self.owner.mkdir(mode=0o700)
        initialize(self.owner, [ACCOUNT])
        transition(self.owner, ACCOUNT, 0, 'legacy', 'paused')
        transition(self.owner, ACCOUNT, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)
        self.kv, self.sends = KV(), 0
        self.proof = patch('mailbox_canonical_ingress.locate', return_value={'mailbox': 'INBOX', 'uid': 1})
        self.proof.start()
    def tearDown(self):
        self.proof.stop()
        self.temp.cleanup()
    def lmtp(self):
        test = self
        class LMTP:
            def sendmail(self, *args):
                test.sends += 1
                return {}
            def close(self):
                pass
        return LMTP()
    @contextmanager
    def imap(self, account):
        self.assertEqual(account, ACCOUNT)
        yield object()
    def run_poll(self, **kwargs):
        return poll_once(self.kv, self.spool, self.owner, self.journal, {ACCOUNT},
                         '2026-11-01T00:00:00Z', lmtp=self.lmtp, imap=self.imap, **kwargs)

    def test_default_dry_run_collects_and_screens_without_delivery_or_ack(self):
        counts = self.run_poll()
        self.assertEqual(counts['eligible'], 1)
        self.assertEqual(counts['delivered'], 0)
        self.assertEqual(self.sends, 0)
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.kv.calls['write'], 0)

    def test_selected_accounts_only_and_paused_owner_refused_before_fetch(self):
        self.kv.metadata[KEY]['envelopeTo'] = 'other@example.test'
        self.assertEqual(self.run_poll()['eligible'], 0)
        self.assertEqual(self.kv.calls['read'], 0)
        transition(self.owner, ACCOUNT, 2, 'canonical', 'paused')
        self.kv.calls.clear()
        with self.assertRaises(ValueError):
            self.run_poll(dry_run=False)
        self.assertEqual(self.kv.calls, {})

    def test_receipt_and_unchanged_pass_do_not_resend_or_read_each_remote_value(self):
        first = self.run_poll(dry_run=False)
        self.assertEqual(first['delivered'], 1)
        self.assertEqual(first['errors'], 0)
        self.kv.calls.clear()
        self.assertEqual(self.run_poll(dry_run=False)['recorded'], 1)
        self.assertEqual(self.kv.calls, {'list': 1})
        self.assertEqual(self.run_poll(dry_run=False, refresh=True)['verified'], 1)
        self.assertEqual(self.sends, 1)

    def test_lost_ack_response_recovers_receipt_with_one_delivery(self):
        self.kv.lose_once = True
        self.assertEqual(self.run_poll(dry_run=False)['errors'], 1)
        decision = self.spool / KEY.removeprefix('pending/').replace('.eml', '.canonical-screen.json')
        self.assertEqual(json.loads(decision.read_bytes())['reason'], 'canonical-delivery-needs-review')
        second = self.run_poll(dry_run=False)
        self.assertEqual(second['verified'], 1)
        self.assertEqual(second['errors'], 0)
        self.assertEqual(self.sends, 1)
        self.assertEqual(self.kv.calls['write'], 1)

    def test_legacy_history_is_not_automatically_delivered_to_new_backend(self):
        self.kv.receipts[receipt_key(KEY)] = json.dumps({'version': 1, 'state': 'imported',
            'key': KEY, 'source_key': hashlib.sha256(self.kv.raw[KEY]).hexdigest(),
            'recipient': ACCOUNT, 'message_id': 'b' * 32}).encode()
        self.assertEqual(self.run_poll(dry_run=False)['legacy_history'], 1)
        self.assertEqual(self.sends, 0)

    def test_held_cache_is_never_delivery_permission(self):
        self.kv.raw[KEY] = fixture().replace(b'dkim=pass header.d=example.test',
                                               b'dkim=fail header.d=example.test')
        self.assertEqual(self.run_poll(dry_run=False)['held'], 1)
        self.assertEqual(self.run_poll(dry_run=False)['cached'], 1)
        self.assertEqual(self.sends, 0)
        self.assertEqual(self.kv.calls['write'], 0)

    def test_remote_original_change_is_not_acknowledged(self):
        self.run_poll()
        self.kv.raw[KEY] += b'changed\r\n'
        self.assertEqual(self.run_poll(dry_run=False, refresh=True)['errors'], 1)
        self.assertEqual(self.sends, 0)

    def test_changed_recorded_local_original_is_not_reported_as_unchanged(self):
        self.run_poll(dry_run=False)
        path = self.spool / KEY.removeprefix('pending/')
        path.write_bytes(path.read_bytes() + b'changed\r\n')
        counts = self.run_poll(dry_run=False)
        self.assertEqual(counts['errors'], 1)
        self.assertEqual(counts['recorded'], 0)
        self.assertEqual(self.sends, 1)

    def test_repeated_listing_cursor_aborts_before_delivery(self):
        normal = self.kv.list_keys
        def repeats(**kwargs):
            result = normal(**kwargs)
            result['cursor'] = 'same-cursor'
            return result
        self.kv.list_keys = repeats
        with self.assertRaises(RuntimeError):
            self.run_poll(dry_run=False)
        self.assertEqual(self.kv.calls['list'], 2)
        self.assertEqual(self.sends, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
