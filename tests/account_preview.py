#!/usr/bin/env python3
"""Tests of the offline account-creation preview."""
import json
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from account_management.preview import creation_preview


class PreviewTests(unittest.TestCase):
    def test_preview_is_explicitly_not_provisioning(self):
        result = creation_preview('Alice@Example.test', ['example.test'])
        self.assertEqual(result['address'], 'alice@example.test')
        self.assertEqual(result['status'], 'preview_only')
        self.assertIn('authoritative account store', ' '.join(result['checks']))

    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            creation_preview('alice@example.test', ['example.test'], ['Alice@example.test'])

    def test_cli_preview(self):
        run = subprocess.run([sys.executable, '-B', '-m', 'account_management.preview',
                              'alice@example.test', '--allow-domain', 'example.test'],
                             cwd=ROOT, text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(run.stdout)['status'], 'preview_only')

    def test_cli_rejects_other_domain(self):
        run = subprocess.run([sys.executable, '-B', '-m', 'account_management.preview',
                              'alice@other.test', '--allow-domain', 'example.test'],
                             cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, '')


if __name__ == '__main__':
    unittest.main()
