#!/usr/bin/env python3
"""Check Dovecot account-file writes and failure preservation in an isolated directory."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from dovecot_add_account import append_account


class AccountWriteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.users = self.root / 'users'
        self.original = f'old@example.test:{{SHA512-CRYPT}}$6$salt$hash:{os.getuid()}:{os.getgid()}::/old::\n'
        self.users.write_text(self.original)
        self.users.chmod(0o600)
        self.home = self.root / 'new-home'
        self.home.mkdir(mode=0o700)
        self.hash = '{SHA512-CRYPT}$6$salt$hash'

    def add(self, address='new@example.test', home=None):
        return append_account(self.users, address, self.hash, os.getuid(), os.getgid(),
                              home or self.home, ['example.test'])

    def test_add_preserves_existing_records_and_mode(self):
        self.assertEqual(self.add(), 'new@example.test')
        data = self.users.read_text()
        self.assertTrue(data.startswith(self.original))
        self.assertIn('new@example.test:{SHA512-CRYPT}$6$salt$hash:', data)
        self.assertEqual(self.users.stat().st_mode & 0o777, 0o600)

    def test_duplicate_and_disallowed_domain_leave_file_unchanged(self):
        for address in ('OLD@example.test', 'new@other.test'):
            with self.subTest(address=address), self.assertRaises(ValueError):
                self.add(address)
            self.assertEqual(self.users.read_text(), self.original)

    def test_refuses_nonprivate_or_linked_home(self):
        self.home.chmod(0o755)
        with self.assertRaises(ValueError):
            self.add()
        self.home.chmod(0o700)
        link = self.root / 'link'
        link.symlink_to(self.home)
        with self.assertRaises(ValueError):
            self.add(home=link)
        self.assertEqual(self.users.read_text(), self.original)

    def test_rejects_file_with_missing_newline(self):
        self.users.write_text(self.original.rstrip('\n'))
        before = self.users.read_bytes()
        with self.assertRaises(ValueError):
            self.add()
        self.assertEqual(self.users.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
