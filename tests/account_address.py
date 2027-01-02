#!/usr/bin/env python3
"""Synthetic tests for the account address prototype; no server access."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from account_management.address import validate_address


class AddressValidationTests(unittest.TestCase):
    def test_valid_and_normalized(self):
        self.assertEqual(validate_address('Alice.Example+work@Example.test', {'example.test'}),
                         'alice.example+work@example.test')

    def test_rejects_malformed(self):
        for address in (' alice@example.test', 'a..b@example.test', '.a@example.test',
                        'a@-example.test', 'a@example..test', 'a@localhost',
                        'a@example.test\n', 'a@exämple.test', 'a@b@example.test',
                        'x' * 65 + '@example.test', 'a' * 250 + '@example.test'):
            with self.subTest(address=address), self.assertRaises(ValueError):
                validate_address(address, {'example.test'})

    def test_domain_allowlist_is_exact(self):
        for address in ('a@other.test', 'a@sub.example.test', 'a@example.test.evil.test'):
            with self.subTest(address=address), self.assertRaises(ValueError):
                validate_address(address, {'example.test'})

    def test_duplicate_is_case_insensitive(self):
        with self.assertRaises(ValueError):
            validate_address('Alice@example.test', {'example.test'}, ['ALICE@example.test'])

    def test_empty_allowlist_rejects(self):
        with self.assertRaises(ValueError):
            validate_address('alice@example.test', [])


if __name__ == '__main__':
    unittest.main()
