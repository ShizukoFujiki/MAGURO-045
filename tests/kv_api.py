"""Verify KV acknowledgment HTTP requests and error handling without live credentials."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from fetch_inbound import CloudflareKV, NoRedirect, read_receipt, receipt_key
from import_eml import parse_eml

KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'


class KVTests(unittest.TestCase):
    def test_new_internet_recipients_import_and_recover_receipts(self):
        for user in ('mediaspacedev', 'devops', 'seodev', 'winscpuser'):
            recipient = user + '@hymecymeyseh.fun'
            with self.subTest(recipient=recipient):
                raw = ('From: sender@example.test\r\nTo: ' + recipient +
                       '\r\nSubject: Account test\r\n\r\nInternet email test\r\n').encode()
                self.assertEqual(parse_eml(raw, recipient)['to'], recipient)
                receipt = {'version': 1, 'state': 'imported', 'key': KEY,
                           'source_key': 'a'*64, 'message_id': 'b'*32, 'recipient': recipient}
                with patch.object(self.client, 'get_value', return_value=json.dumps(receipt).encode()):
                    self.assertEqual(read_receipt(self.client, KEY), receipt)

    def setUp(self):
        self.client = CloudflareKV('test-token', 'test-account', 'test-namespace')

    def test_receipt_put_keeps_archive_and_has_no_expiration(self):
        receipt = {'state': 'imported'}
        with patch.object(self.client.http, 'open', return_value=io.BytesIO(b'{"success":true}')) as send:
            self.client.put_receipt(KEY, receipt)
        request = send.call_args.args[0]
        self.assertEqual(request.get_method(), 'PUT')
        self.assertTrue(request.full_url.endswith('/values/processed%2F01234567-89ab-cdef-0123-456789abcdef.json'))
        self.assertNotIn('?', request.full_url)
        self.assertEqual(json.loads(request.data), receipt)
        self.assertEqual(request.get_header('Authorization'), 'Bearer test-token')
        self.assertEqual(request.get_header('Content-type'), 'application/octet-stream')

    def test_missing_receipt_only_tolerates_404(self):
        for status in (404, 403, 429, 500):
            with self.subTest(status=status), patch.object(
                    self.client.http, 'open', side_effect=HTTPError('https://example.test', status, 'error', {}, None)):
                if status == 404:
                    self.assertIsNone(read_receipt(self.client, KEY))
                    with self.assertRaises(RuntimeError):
                        self.client.get_value(KEY)
                else:
                    with self.assertRaises(RuntimeError):
                        read_receipt(self.client, KEY)

    def test_failed_put_and_metadata_errors_propagate(self):
        with patch.object(self.client.http, 'open', side_effect=lambda *a, **k: io.BytesIO(b'{"success":false}')):
            with self.assertRaises(RuntimeError):
                self.client.put_receipt(KEY, {})
            with self.assertRaises(RuntimeError):
                self.client.get_metadata(KEY)

    def test_reads_metadata_result(self):
        body = json.dumps({'success': True, 'result': {'envelopeTo': 'codex@hymecymeyseh.fun'}}).encode()
        with patch.object(self.client.http, 'open', return_value=io.BytesIO(body)) as send:
            metadata = self.client.get_metadata(KEY)
        self.assertEqual(metadata['envelopeTo'], 'codex@hymecymeyseh.fun')
        self.assertIn('/metadata/pending%2F', send.call_args.args[0].full_url)
        self.assertEqual(send.call_args.args[0].get_method(), 'GET')

    def test_invalid_receipts_and_keys_rejected(self):
        for value in (b'null', b'[]', b'{}', b'not json', b'\xff'):
            with self.subTest(value=value), patch.object(self.client, 'get_value', return_value=value):
                with self.assertRaises(ValueError):
                    read_receipt(self.client, KEY)
        with self.assertRaises(ValueError):
            receipt_key('pending/../../secret.eml')
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, '', {}, 'https://example.test'))


if __name__ == '__main__':
    unittest.main()
