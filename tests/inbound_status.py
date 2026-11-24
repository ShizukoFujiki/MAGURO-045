import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from inbound_status import inspect_message, report, safe_summary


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

    def test_private_file_and_mailbox_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / '01234567-89ab-cdef-0123-456789abcdef.eml'
            p.write_bytes(b'To: maildev@hymecymeyseh.fun\n\nHello')
            p.chmod(0o600)
            self.assertEqual(report(Path(directory), 'other@example.com'), [])
            p.chmod(0o644)
            self.assertEqual(report(Path(directory))[0]['status'], 'error')

    def test_safe_summary_omits_email_headers_and_lists_waiting_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / '01234567-89ab-cdef-0123-456789abcdef.eml'
            raw = (b'From: private-sender@example.com\n'
                   b'To: maildev@hymecymeyseh.fun\n'
                   b'Subject: private-subject-value\n\nBody must not be reported')
            p.write_bytes(raw)
            p.chmod(0o600)
            record = {'source_key': hashlib.sha256(raw).hexdigest(), 'reason': 'eligible'}
            q = p.with_suffix('.screen.json')
            q.write_text(json.dumps(record))
            q.chmod(0o600)
            summary = safe_summary(Path(directory))
            serialized = json.dumps(summary)
            self.assertEqual(summary['pending'][0]['archive'], p.stem)
            self.assertEqual(summary['pending'][0]['reason'], 'eligible')
            self.assertEqual(summary['counts'], {'waiting': 1})
            self.assertNotIn('private-sender', serialized)
            self.assertNotIn('private-subject-value', serialized)
            self.assertNotIn('Body must not be reported', serialized)


if __name__ == '__main__':
    unittest.main()
