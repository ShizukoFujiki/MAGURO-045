"""Offline synthetic provenance and no-write/no-network inventory checks."""
from email.message import EmailMessage
from email import policy
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import mailbox_inventory as inventory
from import_eml import encoded, parse_eml

MID = 'a' * 32
UID = '01234567-89ab-cdef-0123-456789abcdef'
OTHER_UID = '11234567-89ab-cdef-0123-456789abcdef'
RECIPIENT = 'maildev@hymecymeyseh.fun'


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mb-inventory-')
        self.base = Path(self.temp.name)
        self.store, self.spool = self.base / 'store', self.base / 'spool'
        self.store.mkdir(mode=0o700)
        self.spool.mkdir(mode=0o700)
        msg = EmailMessage(policy=policy.SMTP)
        msg['From'] = 'sender@example.test'
        msg['To'] = RECIPIENT
        msg['Subject'] = 'PRIVATE SUBJECT DO NOT REPORT'
        msg.set_content('PRIVATE BODY DO NOT REPORT')
        msg.add_attachment(b'PRIVATE ATTACHMENT', maintype='application', subtype='octet-stream', filename='private.bin')
        self.raw = msg.as_bytes()
        self.parsed = parse_eml(self.raw, RECIPIENT)
        self.sha = hashlib.sha256(self.raw).hexdigest()
        self.message()
        self.archive()
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.temp.cleanup()

    def write(self, path, value):
        path.write_bytes(json.dumps(value).encode() if isinstance(value, dict) else value)
        path.chmod(0o600)

    def message(self, mid=MID, source=True):
        directory = self.store / mid
        directory.mkdir(mode=0o700)
        meta = {k: self.parsed[k] for k in ('from', 'to')}
        meta.update({k: encoded(self.parsed[k]) for k in ('subject', 'filename')})
        meta.update({'created': 123, 'reply_to': ''})
        if source:
            meta['source_key'] = self.sha
        self.write(directory / 'metadata', meta)
        self.write(directory / 'body', self.parsed['body'])
        self.write(directory / 'attachment', self.parsed['attachment'])

    def archive(self, uid=UID, mid=MID, receipt=True):
        key = 'pending/' + uid + '.eml'
        self.write(self.spool / (uid + '.eml'), self.raw)
        self.write(self.spool / (uid + '.json'), {'key': key, 'size': len(self.raw),
                   'kv_metadata': {'envelopeTo': RECIPIENT}})
        if receipt:
            self.write(self.spool / (uid + '.ack.json'), {'version': 1, 'state': 'imported',
                       'key': key, 'source_key': self.sha, 'message_id': mid, 'recipient': RECIPIENT})

    def run_inventory(self):
        return inventory.inventory(self.store, self.spool)

    def snapshot(self):
        return {str(p.relative_to(self.base)): (p.stat().st_mode, p.read_bytes())
                for folder in (self.store, self.spool) for p in folder.rglob('*') if p.is_file()}

    def test_recovery_forward_record_does_not_replace_import_receipt(self):
        (self.spool / (UID + '.ack.json')).unlink()
        recovery = self.spool / (UID + '.recovery.json')
        self.write(recovery, {'version': 1, 'source_key': self.sha,
                             'recipient': RECIPIENT, 'state': 'forwarded-original',
                             'message_id': 'b' * 32})
        report = self.run_inventory()
        self.assertEqual(report['issues'], [])
        self.assertEqual(report['archives'][0]['classification'], 'held-or-unacknowledged')
        self.assertNotEqual(report['messages'][0]['classification'], 'archive-verified')
        recovery.chmod(0o644)
        self.assertEqual(self.run_inventory()['archives'][0]['classification'], 'unresolved')

    def test_canonical_receipt_does_not_become_legacy_store_proof(self):
        self.write(self.spool / (UID + '.canonical-ack.json'), {'version': 2})
        report = self.run_inventory()
        self.assertEqual(report['issues'], [])
        archive = report['archives'][0]
        self.assertEqual(archive['classification'], 'unresolved')
        self.assertIn('canonical-receipt-requires-backend-review', archive['reasons'])
        self.assertNotEqual(report['messages'][0]['classification'], 'archive-verified')

    def test_archive_match_is_offline_read_only_and_content_free(self):
        before = self.snapshot()
        report = self.run_inventory()
        self.assertEqual(report['messages'][0]['classification'], 'archive-verified')
        self.assertEqual(report['archives'][0]['classification'], 'linked-verified')
        self.assertFalse(report['delivery_authorized'])
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn('PRIVATE', json.dumps(report))
        output = self.base / 'report.json'
        inventory.write_report(output, report)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            inventory.write_report(output, report)

    def test_legacy_without_source_key_requires_matching_receipt_and_bytes(self):
        path = self.store / MID / 'metadata'
        meta = json.loads(path.read_bytes())
        del meta['source_key']
        self.write(path, meta)
        self.assertEqual(self.run_inventory()['messages'][0]['classification'], 'archive-verified')
        (self.spool / (UID + '.ack.json')).unlink()
        report = self.run_inventory()
        self.assertEqual(report['messages'][0]['classification'], 'local-or-unlinked-legacy')
        self.assertEqual(report['archives'][0]['classification'], 'held-or-unacknowledged')

    def test_missing_original_stale_receipt_and_changed_body_are_unresolved(self):
        raw = self.spool / (UID + '.eml')
        raw.unlink()
        report = self.run_inventory()
        self.assertTrue(all(i['classification'] == 'unresolved' for i in report['messages'] + report['archives']))
        self.write(raw, self.raw)
        self.write(self.store / MID / 'body', b'changed')
        self.assertEqual(self.run_inventory()['messages'][0]['classification'], 'unresolved')
        self.write(self.store / MID / 'body', self.parsed['body'])
        receipt_path = self.spool / (UID + '.ack.json')
        receipt = json.loads(receipt_path.read_bytes())
        receipt['source_key'] = '0' * 64
        self.write(receipt_path, receipt)
        self.assertEqual(self.run_inventory()['archives'][0]['classification'], 'unresolved')

    def test_duplicate_archive_and_source_identity_require_review(self):
        self.archive(uid=OTHER_UID)
        report = self.run_inventory()
        self.assertIn('multiple-archive-receipts', report['messages'][0]['reasons'])
        self.assertTrue(all(i['classification'] == 'unresolved' for i in report['archives']))

    def test_duplicate_source_with_distinct_legacy_ids_is_not_collapsed(self):
        self.message(mid='b' * 32)
        self.archive(uid=OTHER_UID, mid='b' * 32)
        report = self.run_inventory()
        self.assertEqual(len(report['messages']), 2)
        self.assertTrue(all('duplicate-source-recipient' in i['reasons'] for i in report['messages']))

    def test_attachment_loss_dangling_reply_and_missing_receipt_target(self):
        (self.store / MID / 'attachment').unlink()
        self.assertEqual(self.run_inventory()['messages'][0]['classification'], 'unresolved')
        self.write(self.store / MID / 'attachment', self.parsed['attachment'])
        path = self.store / MID / 'metadata'
        meta = json.loads(path.read_bytes())
        meta['reply_to'] = 'c' * 32
        self.write(path, meta)
        self.assertIn('reply-target-missing', self.run_inventory()['messages'][0]['reasons'])
        receipt_path = self.spool / (UID + '.ack.json')
        receipt = json.loads(receipt_path.read_bytes())
        receipt['message_id'] = 'b' * 32
        self.write(receipt_path, receipt)
        self.assertIn('receipt-target-missing', self.run_inventory()['archives'][0]['reasons'])

    def test_local_reply_to_external_account_remains_unlinked_not_recreated(self):
        mid = 'b' * 32
        self.message(mid=mid, source=False)
        path = self.store / mid / 'metadata'
        meta = json.loads(path.read_bytes())
        meta.update({'from': RECIPIENT, 'to': 'outside@example.test', 'reply_to': MID})
        self.write(path, meta)
        report = self.run_inventory()
        local = next(item for item in report['messages'] if item['legacy_id'] == mid)
        self.assertEqual(local['classification'], 'local-or-unlinked-legacy')
        self.assertEqual(local['reasons'], [])
        self.assertNotIn('outside@example.test', json.dumps(report))

    def test_symlinks_permissions_and_special_files_are_not_read(self):
        body = self.store / MID / 'body'
        body.unlink()
        body.symlink_to(self.spool / (UID + '.eml'))
        self.assertEqual(self.run_inventory()['messages'][0]['classification'], 'unresolved')
        body.unlink()
        os.mkfifo(body, 0o600)
        self.assertEqual(self.run_inventory()['messages'][0]['classification'], 'unresolved')
        body.unlink()
        self.write(body, self.parsed['body'])
        body.chmod(0o644)
        self.assertEqual(self.run_inventory()['messages'][0]['classification'], 'unresolved')
        self.store.chmod(0o755)
        with self.assertRaises(ValueError):
            self.run_inventory()

    def test_input_budgets_abort_without_a_partial_report(self):
        with patch.object(inventory, 'MAX_INPUT', 10):
            with self.assertRaises(inventory.BudgetExceeded):
                self.run_inventory()
        with patch.object(inventory, 'MAX_ENTRIES', 1):
            with self.assertRaises(inventory.BudgetExceeded):
                self.run_inventory()

    def test_noncanonical_original_requires_review_not_rewriting(self):
        self.raw = self.raw.replace(b'\r\n', b'\n')
        self.sha = hashlib.sha256(self.raw).hexdigest()
        self.archive()
        meta_path = self.store / MID / 'metadata'
        meta = json.loads(meta_path.read_bytes())
        meta['source_key'] = self.sha
        self.write(meta_path, meta)
        report = self.run_inventory()
        self.assertEqual(report['messages'][0]['classification'], 'unresolved')
        self.assertEqual(report['archives'][0]['classification'], 'unresolved')
    def test_cli_exit_codes_and_sanitized_summary(self):
        def run(name):
            return subprocess.run([sys.executable, str(ROOT / 'scripts/mailbox_inventory.py'),
                '--store', str(self.store), '--spool', str(self.spool), '--output', str(self.base / name)],
                capture_output=True, text=True)
        result = run('report.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('PRIVATE', result.stdout + result.stderr)
        self.assertNotIn(MID, result.stdout)
        self.assertEqual(run('report.json').returncode, 1)
        outside = run('store/report.json')
        self.assertEqual(outside.returncode, 1)
        self.assertFalse((self.store / 'report.json').exists())
        self.write(self.store / MID / 'body', b'changed')
        self.assertEqual(run('unresolved.json').returncode, 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
