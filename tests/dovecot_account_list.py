#!/usr/bin/env python3
"""Verify the account listing hides credentials and fails closed on bad input."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/dovecot_account_list.py'


class AccountListTests(unittest.TestCase):
    def invoke(self, text):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'users'
            path.write_text(text)
            return subprocess.run([sys.executable, '-B', str(SCRIPT), '--file', str(path)],
                                  text=True, capture_output=True)

    def test_list_without_hash(self):
        run = self.invoke('alice@example.test:{SHA512-CRYPT}secret-hash:101:102::/mail/alice::\n')
        self.assertEqual(run.returncode, 0)
        self.assertNotIn('secret-hash', run.stdout + run.stderr)
        self.assertEqual(json.loads(run.stdout)['accounts'][0]['address'], 'alice@example.test')

    def test_invalid_record_is_not_partially_printed(self):
        run = self.invoke('alice@example.test:hash:1:1::/mail/alice::\nbroken\n')
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(run.stdout, '')
        self.assertNotIn('hash', run.stderr)

    def test_duplicate_names_are_rejected(self):
        run = self.invoke('a@example.test:x:1:1::/m/a::\nA@example.test:y:1:1::/m/a::\n')
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(run.stdout, '')


if __name__ == '__main__':
    unittest.main()
