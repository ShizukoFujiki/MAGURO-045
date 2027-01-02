#!/usr/bin/env python3
"""Account lifecycle tests using synthetic data and a disposable store."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from account_management.sandbox import SandboxAccounts


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.accounts = SandboxAccounts(['example.test'])

    def test_create_records_provisioning_without_claiming_mailbox_exists(self):
        account = self.accounts.create('Alice@EXAMPLE.test', 'request-1')
        self.assertEqual(account.address, 'alice@example.test')
        self.assertEqual(account.state, 'provisioning')
        self.assertEqual(self.accounts.get(account.id), account)

    def test_retry_returns_same_account_and_conflicting_retry_fails(self):
        first = self.accounts.create('alice@example.test', 'request-1')
        self.assertEqual(self.accounts.create('ALICE@example.test', 'request-1').id, first.id)
        with self.assertRaises(ValueError):
            self.accounts.create('bob@example.test', 'request-1')

    def test_duplicate_and_disallowed_domain_rejected(self):
        self.accounts.create('alice@example.test', 'first')
        with self.assertRaises(ValueError):
            self.accounts.create('Alice@example.test', 'second')
        with self.assertRaises(ValueError):
            self.accounts.create('bob@other.test', 'third')

    def test_disable_is_idempotent_and_preserves_identity(self):
        account = self.accounts.create('alice@example.test', 'first')
        disabled = self.accounts.disable(account.id)
        self.assertEqual(disabled.state, 'disabled')
        self.assertEqual(disabled.address, account.address)
        self.assertEqual(self.accounts.disable(account.id), disabled)
        self.assertEqual(self.accounts.create('alice@example.test', 'first'), disabled)

    def test_missing_account_and_request_rejected(self):
        with self.assertRaises(KeyError):
            self.accounts.disable('missing')
        for request_id in ('', '  ', None):
            with self.subTest(request_id=request_id), self.assertRaises(ValueError):
                self.accounts.create('alice@example.test', request_id)

    def test_separate_sandboxes_do_not_share_data(self):
        account = self.accounts.create('alice@example.test', 'first')
        with self.assertRaises(KeyError):
            SandboxAccounts(['example.test']).get(account.id)


if __name__ == '__main__':
    unittest.main()
