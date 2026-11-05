import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from review_inbound import review

KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'
RAW = b'From: sender@example.com\nSubject: Test\n\nHello'
CONFIG = {'allowed_senders': [], 'not_before': '2026-10-01T00:00:00Z'}


class ReviewTests(unittest.TestCase):
    def client(self):
        c = Mock()
        c.get_value.return_value = RAW
        c.get_metadata.return_value = {'envelopeTo': 'maildev@hymecymeyseh.fun',
                                     'receivedAt': '2026-10-09T00:00:00Z'}
        return c

    def test_preview_is_read_only(self):
        with tempfile.TemporaryDirectory() as d, patch('review_inbound.import_message') as importer:
            result = review(self.client(), Path(d), KEY, CONFIG, '')
            self.assertEqual(result['body'], 'Hello')
            self.assertEqual(result['screening'], 'sender-not-allowed')
            importer.assert_not_called()
            self.assertFalse(list(Path(d).glob('*.eml')))

    def test_retry_reuses_verified_receipt(self):
        with tempfile.TemporaryDirectory() as d, patch('review_inbound.read_receipt', return_value={'message_id': 'a'*32}), patch('review_inbound.import_message') as importer, patch('review_inbound.acknowledge') as ack:
            result = review(self.client(), Path(d), KEY, CONFIG, 'token', do_import=True)
            importer.assert_not_called()
            self.assertEqual(result['message_id'], 'a'*32)
            ack.assert_called_once()

    def test_manual_review_cannot_override_paused_account_ownership(self):
        from mailbox_ingress_owner import initialize, transition, OwnershipRequired
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / 'owner'
            root.mkdir(mode=0o700)
            initialize(root, ['maildev@hymecymeyseh.fun'])
            transition(root, 'maildev@hymecymeyseh.fun', 0, 'legacy', 'paused')
            with patch('review_inbound.read_receipt', return_value=None), patch('review_inbound.import_message') as importer, patch('review_inbound.acknowledge') as ack:
                with self.assertRaises(OwnershipRequired):
                    review(self.client(), Path(d), KEY, {**CONFIG, 'ingress_ownership': str(root)},
                           'token', do_import=True)
                importer.assert_not_called()
                ack.assert_not_called()

    def test_mismatch_and_path_rejected(self):
        with tempfile.TemporaryDirectory() as d, patch('review_inbound.import_message') as importer:
            p = Path(d) / KEY.removeprefix('pending/')
            p.write_bytes(b'different'); p.chmod(0o600)
            with self.assertRaises(ValueError):
                review(self.client(), Path(d), KEY, CONFIG, 'token', do_import=True)
            with self.assertRaises(ValueError):
                review(self.client(), Path(d), '../secret', CONFIG, 'token')
            importer.assert_not_called()


if __name__ == '__main__':
    unittest.main()
