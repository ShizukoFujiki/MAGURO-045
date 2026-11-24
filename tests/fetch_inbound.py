"""Fetch-spool crash recovery checks; no Cloudflare or live mail is used."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from fetch_inbound import fetch_pending


RAW = (b'From: sender@example.net\r\n'
       b'To: maildev@hymecymeyseh.fun\r\n'
       b'Subject: synthetic fetch recovery\r\n\r\n'
       b'Fake archive content.\r\n')
KEY = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'


class FakeArchive:
    def __init__(self, raw):
        self.raw = raw
        self.raw_reads = 0

    def list_keys(self, *, prefix, cursor, limit):
        assert prefix == 'pending/' and cursor is None
        return {'keys': [{'name': KEY, 'metadata': {
            'etag': 'synthetic-etag', 'envelopeFrom': 'sender@example.net',
            'envelopeTo': 'maildev@hymecymeyseh.fun',
            'receivedAt': '2026-11-23T00:00:00Z'}}], 'cursor': None}

    def get_value(self, key, *, missing_ok=False):
        if key.startswith('processed/') and missing_ok:
            return None
        if key == KEY:
            self.raw_reads += 1
            return self.raw
        raise AssertionError('Unexpected archive key')


class FetchRecoveryTests(unittest.TestCase):
    def test_zero_byte_spool_pair_is_repaired_from_retained_source(self):
        with tempfile.TemporaryDirectory() as directory:
            spool = Path(directory)
            raw_path = spool / Path(KEY).name
            meta_path = raw_path.with_suffix('.json')
            raw_path.write_bytes(b'')
            meta_path.write_bytes(b'')
            raw_path.chmod(0o600)
            meta_path.chmod(0o600)
            archive = FakeArchive(RAW)

            copied = fetch_pending(archive, spool)

            self.assertEqual(len(copied), 1)
            self.assertEqual(raw_path.read_bytes(), RAW)
            metadata = json.loads(meta_path.read_bytes())
            self.assertEqual(metadata['key'], KEY)
            self.assertEqual(metadata['size'], len(RAW))
            self.assertEqual(raw_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(meta_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(archive.raw_reads, 1)

    def test_empty_upstream_value_is_not_saved_or_acknowledged(self):
        with tempfile.TemporaryDirectory() as directory:
            spool = Path(directory)
            archive = FakeArchive(b'')
            with self.assertRaisesRegex(ValueError, 'Archived raw message is empty'):
                fetch_pending(archive, spool)
            self.assertEqual(list(spool.glob('*.eml')), [])
            self.assertEqual(list(spool.glob('*.json')), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
