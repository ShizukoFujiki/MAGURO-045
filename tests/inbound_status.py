import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from inbound_status import inspect_message, report


class StatusTests(unittest.TestCase):
    def test_receipt_precedence_and_source_change(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / '01234567-89ab-cdef-0123-456789abcdef.eml'
            raw = b'From: sender@example.com\nTo: maildev@hymecymeyseh.fun\nSubject: Test\n\nHello'
            p.write_bytes(raw)
            p.chmod(0o600)
            record = {'source_key': hashlib.sha256(raw).hexdigest(), 'reason': 'sender-not-allowed'}
            for suffix in ('.screen.json', '.ack.json'):
                q = p.with_suffix(suffix)
                q.write_text(json.dumps(record))
                q.chmod(0o600)
            self.assertEqual(inspect_message(p)['status'], 'imported')
            p.write_bytes(raw + b' changed')
            self.assertEqual(inspect_message(p)['reason'], 'status-source-mismatch')

    def test_recovery_status_preserves_hold_and_normal_receipt_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / '01234567-89ab-cdef-0123-456789abcdef.eml'
            raw = b'To: maildev@hymecymeyseh.fun\n\nHello'
            p.write_bytes(raw)
            p.chmod(0o600)
            digest = hashlib.sha256(raw).hexdigest()

            def sidecar(suffix, value):
                q = p.with_suffix(suffix)
                q.write_text(json.dumps(value))
                q.chmod(0o600)

            sidecar('.screen.json', {'source_key': digest, 'reason': 'no-readable-message-body'})
            self.assertEqual(inspect_message(p)['hold_category'], 'importer-limitation')
            recovery = {'version': 1, 'source_key': digest, 'recipient': 'maildev@hymecymeyseh.fun',
                        'state': 'forwarded-original', 'message_id': 'a' * 32}
            sidecar('.recovery.json', recovery)
            row = inspect_message(p)
            self.assertEqual(row['status'], 'recovery-forward-recorded')
            self.assertEqual(row['original_status'], 'held')
            self.assertEqual(row['reason'], 'no-readable-message-body')
            self.assertIsNone(row['message_id'])
            for field, value in (('source_key', '0' * 64), ('recipient', 'other@example.test'),
                                 ('message_id', 'bad'), ('state', 'imported')):
                sidecar('.recovery.json', {**recovery, field: value})
                self.assertEqual(inspect_message(p)['status'], 'review')
            sidecar('.ack.json', {'source_key': digest, 'message_id': 'b' * 32})
            self.assertEqual(inspect_message(p)['status'], 'imported')

    def test_private_file_and_mailbox_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / '01234567-89ab-cdef-0123-456789abcdef.eml'
            p.write_bytes(b'To: maildev@hymecymeyseh.fun\n\nHello')
            p.chmod(0o600)
            self.assertEqual(report(Path(directory), 'other@example.com'), [])
            p.chmod(0o644)
            self.assertEqual(report(Path(directory))[0]['status'], 'error')


if __name__ == '__main__':
    unittest.main()
