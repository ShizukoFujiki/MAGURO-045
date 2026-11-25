"""Check the adapter reads secret files safely and rejects unsafe file types."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from imap_api_sidecar import read_private_file


class PrivateFileTests(unittest.TestCase):
    def test_reads_owner_private_regular_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'secret'
            path.write_text('synthetic-secret\n', encoding='utf-8')
            path.chmod(0o600)
            self.assertEqual(read_private_file(path, 'test secret'), 'synthetic-secret')

    def test_rejects_group_or_other_access(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'secret'
            path.write_text('synthetic-secret', encoding='utf-8')
            path.chmod(0o644)
            with self.assertRaisesRegex(RuntimeError, 'mode 0400 or 0600'):
                read_private_file(path, 'test secret')

    def test_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'target'
            target.write_text('synthetic-secret', encoding='utf-8')
            target.chmod(0o600)
            link = root / 'secret'
            link.symlink_to(target)
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                read_private_file(link, 'test secret')

    def test_rejects_fifo_without_blocking(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'secret-pipe'
            os.mkfifo(path, 0o600)
            with self.assertRaisesRegex(RuntimeError, 'must be regular'):
                read_private_file(path, 'test secret')


if __name__ == '__main__':
    unittest.main(verbosity=2)
