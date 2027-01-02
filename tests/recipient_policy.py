#!/usr/bin/env python3
"""Tests for operator-managed extra recipients and fail-closed configuration."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from recipient_policy import load_extra_recipients


class RecipientPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'recipients.json'

    def write(self, value):
        self.path.write_text(json.dumps(value))
        self.path.chmod(0o600)

    def test_valid_and_explicit(self):
        self.write(['new@example.test'])
        self.assertEqual(load_extra_recipients(str(self.path)), {'new@example.test'})
        env = dict(os.environ, MAILBRIDGE_EXTRA_RECIPIENTS_FILE=str(self.path), PYTHONPATH=str(ROOT / 'scripts'))
        code = "import import_eml, fetch_inbound; assert import_eml.mailbox_for_recipient('new@example.test') == 'new@example.test'; assert 'new@example.test' in fetch_inbound.ALLOWED_RECIPIENTS"
        subprocess.run([sys.executable, '-B', '-c', code], env=env, check=True)

    def test_invalid_values_fail(self):
        for value in ({'email': 'a@example.test'}, ['A@example.test'], ['a@example.test'] * 2, ['bad'], [3]):
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(ValueError):
                    load_extra_recipients(str(self.path))

    def test_unsafe_file_and_symlink_fail(self):
        self.write(['a@example.test'])
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):
            load_extra_recipients(str(self.path))
        self.path.chmod(0o600)
        link = Path(self.temp.name) / 'link'
        link.symlink_to(self.path)
        with self.assertRaises(OSError):
            load_extra_recipients(str(link))

    def test_relative_and_missing_files_fail(self):
        with self.assertRaises(ValueError):
            load_extra_recipients('relative.json')
        with self.assertRaises(OSError):
            load_extra_recipients(str(self.path))


if __name__ == '__main__':
    unittest.main()
