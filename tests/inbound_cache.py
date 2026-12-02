"""KV request budgets and cache invalidation; no network or private mail."""
from collections import Counter
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import poll_inbound as poll
from fetch_inbound import receipt_key
from ack_inbound import save_receipt
from inbound_poll import RAW, META, SINCE, SENDERS


class KV:
    def __init__(self):
        self.raw = {}
        self.metadata = {}
        self.receipts = {}
        self.calls = Counter()

    def list_keys(self, *, prefix, cursor, limit):
        self.calls['list'] += 1
        keys = sorted(self.raw)
        start = int(cursor or 0)
        stop = start + limit
        return {'keys': [{'name': k, 'metadata': self.metadata[k]} for k in keys[start:stop]],
                'cursor': str(stop) if stop < len(keys) else None}

    def get_value(self, key, *, missing_ok=False):
        if key.startswith('processed/'):
            self.calls['receipt'] += 1
            return self.receipts.get(key)
        self.calls['raw'] += 1
        return self.raw[key]

    def get_metadata(self, key):
        self.calls['metadata'] += 1
        return self.metadata[key]


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.spool = Path(self.temp.name)
        self.kv = KV()
        self.importer = patch.object(poll, 'import_message', side_effect=AssertionError('Unsafe import'))
        self.importer.start()

    def tearDown(self):
        self.importer.stop()
        self.temp.cleanup()

    def seed(self, number=1, processed=False, raw=None):
        name = str(uuid.UUID(int=number)) + '.eml'
        key = 'pending/' + name
        raw = raw if raw is not None else RAW.replace(b'dkim=pass', b'dkim=fail')
        self.kv.raw[key] = raw
        self.kv.metadata[key] = dict(META)
        path = self.spool / name
        path.write_bytes(raw)
        path.chmod(0o600)
        save_receipt(path.with_suffix('.json'), {'kv_metadata': META})
        if processed:
            receipt = {'version': 1, 'state': 'imported', 'key': key,
                       'source_key': hashlib.sha256(raw).hexdigest(),
                       'recipient': META['envelopeTo'], 'message_id': 'a'*32}
            self.kv.receipts[receipt_key(key)] = json.dumps(receipt).encode()
            save_receipt(path.with_suffix('.ack.json'), receipt)
        return path, key

    def run_poll(self, **kwargs):
        return poll.poll_once(self.kv, self.spool, SENDERS, SINCE, '', '', **kwargs)

    def test_bodyless_message_is_eligible_without_delivery_in_dry_run(self):
        path, key = self.seed(raw=RAW.split(b'Hello from')[0])
        counts = self.run_poll(sender_policy='authenticated', dry_run=True)
        self.assertEqual(counts['held'], 0)
        self.assertEqual(counts['eligible'], 1)
        self.assertEqual(counts['imported'], 0)
        record = json.loads(path.with_suffix('.screen.json').read_text())
        self.assertEqual(record['reason'], 'eligible')
        self.assertEqual(self.kv.receipts, {})

    def ownership(self, owner='paused'):
        from mailbox_ingress_owner import initialize, transition
        root = self.spool / 'owner'
        root.mkdir(mode=0o700)
        initialize(root, [META['envelopeTo']])
        if owner == 'paused':
            transition(root, META['envelopeTo'], 0, 'legacy', 'paused')
        return root

    def test_canonical_owner_pause_after_poll_snapshot_blocks_legacy_ack_repair(self):
        from mailbox_ingress_owner import transition

        recipient = META['envelopeTo']
        root = self.ownership()
        transition(root, recipient, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)
        path, _ = self.seed(processed=True, raw=RAW)
        path.with_suffix('.ack.json').unlink()
        fetch = poll.fetch_pending

        def pause_after_snapshot(*args, **kwargs):
            transition(root, recipient, 2, 'canonical', 'paused')
            return fetch(*args, **kwargs)

        with patch.object(poll, 'fetch_pending', side_effect=pause_after_snapshot):
            with patch.object(poll, 'acknowledge') as ack:
                self.assertEqual(self.run_poll(ingress_ownership=root)['errors'], 1)
                ack.assert_not_called()

    def test_paused_owner_blocks_pending_import_and_receipt_recovery(self):
        root = self.ownership()
        path, key = self.seed(raw=RAW)
        with patch.object(poll, 'acknowledge') as ack:
            self.assertEqual(self.run_poll(ingress_ownership=root)['errors'], 1)
            ack.assert_not_called()
        self.seed(processed=True, raw=RAW)
        path.with_suffix('.ack.json').unlink()
        with patch.object(poll, 'acknowledge') as ack:
            self.assertEqual(self.run_poll(ingress_ownership=root, refresh=True)['errors'], 1)
            ack.assert_not_called()

    def test_owner_is_locked_across_both_import_and_acknowledgment(self):
        from mailbox_ingress_owner import transition, OwnershipRequired
        root = self.ownership(owner='legacy')
        self.seed(raw=RAW)
        def check_busy(*args, **kwargs):
            with self.assertRaises(OwnershipRequired):
                transition(root, META['envelopeTo'], 0, 'legacy', 'paused')
            return 'a' * 32
        with patch.object(poll, 'import_message', side_effect=check_busy) as importer, patch.object(poll, 'acknowledge', side_effect=check_busy) as ack:
            self.assertEqual(self.run_poll(ingress_ownership=root)['imported'], 1)
            importer.assert_called_once()
            ack.assert_called_once()

    def test_101_warm_archives_need_one_list_and_no_per_key_reads(self):
        for n in range(1, 102):
            self.seed(n, processed=n <= 57)
        self.assertEqual(self.run_poll()['errors'], 0)
        self.kv.calls.clear()
        counts = self.run_poll()
        self.assertEqual(counts['processed'], 57)
        self.assertEqual(counts['held'], 44)
        self.assertEqual(counts['cached'], 101)
        self.assertEqual(self.kv.calls, {'list': 1})

    def test_missing_local_receipt_recovers_without_import(self):
        path, key = self.seed(processed=True)
        self.run_poll()
        path.with_suffix('.ack.json').unlink()
        def recover(client, source, mid, url, token, **kw):
            save_receipt(source.with_suffix('.ack.json'), json.loads(self.kv.receipts[receipt_key(key)]))
        with patch.object(poll, 'acknowledge', side_effect=recover) as ack:
            counts = self.run_poll()
        ack.assert_called_once()
        self.assertEqual(counts['cached'], 0)
        self.assertTrue(path.with_suffix('.ack.json').exists())

    def test_policy_and_list_metadata_changes_invalidate_holds(self):
        path, key = self.seed()
        self.run_poll()
        self.assertEqual(self.run_poll()['cached'], 1)
        self.assertEqual(self.run_poll(return_path_domains={'sender@example.net': ['relay.example.net']})['cached'], 0)
        self.kv.metadata[key] = {**META, 'receivedAt': '2026-10-06T00:00:00Z'}
        self.assertEqual(self.run_poll()['cached'], 0)

    def test_altered_local_source_never_bypasses_remote_comparison(self):
        path, key = self.seed()
        self.run_poll()
        path.write_bytes(RAW)
        counts = self.run_poll()
        self.assertEqual(counts['cached'], 0)
        self.assertEqual(counts['errors'], 1)

    def test_expired_future_and_malformed_cache_revalidate(self):
        path, key = self.seed()
        for value in ('expired', 'future', 'malformed'):
            self.run_poll(refresh=True)
            cache = path.with_suffix('.poll-cache.json')
            record = json.loads(cache.read_text())
            if value == 'malformed':
                cache.write_text('not json')
            else:
                offset = -3601 if value == 'expired' else 30
                record['checked_at'] = (poll.datetime.now(poll.timezone.utc) + timedelta(seconds=offset)).isoformat()
                save_receipt(cache, record)
            self.kv.calls.clear()
            self.assertEqual(self.run_poll()['cached'], 0)
            self.assertGreater(self.kv.calls['raw'], 0)

    def test_eligible_decision_is_never_a_cache_authorization(self):
        path, key = self.seed(raw=RAW)
        self.assertEqual(self.run_poll(dry_run=True)['eligible'], 1)
        self.kv.calls.clear()
        self.assertEqual(self.run_poll(dry_run=True)['eligible'], 1)
        self.assertEqual(self.kv.calls['raw'], 1)
        self.assertFalse(path.with_suffix('.poll-cache.json').exists())

    def test_force_refresh_detects_remote_change_and_clears_old_cache(self):
        path, key = self.seed()
        self.run_poll()
        self.kv.raw[key] += b'changed'
        self.assertEqual(self.run_poll(refresh=True)['errors'], 1)
        self.assertFalse(path.with_suffix('.poll-cache.json').exists())
        self.assertEqual(self.run_poll()['errors'], 1)

    def test_removed_ack_or_changed_screen_cannot_use_old_cache(self):
        path, key = self.seed()
        self.run_poll()
        record = json.loads(path.with_suffix('.screen.json').read_text())
        record['reason'] = 'operator-review'
        save_receipt(path.with_suffix('.screen.json'), record)
        self.assertEqual(self.run_poll()['cached'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
