"""Private launch configuration, review binding and quiesced ownership restore."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import canonical_launch as launch
from mailbox_ingress_owner import initialize, transition, restore_paused, OwnershipRequired

ACCOUNT = 'maildev@hymecymeyseh.fun'


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for name in ('spool', 'owner'):
            (self.root / name).mkdir(mode=0o700)
        initialize(self.root / 'owner', [ACCOUNT])
        for name in ('password', 'token'):
            (self.root / name).write_text('synthetic-secret\n')
            (self.root / name).chmod(0o600)
        self.config = {'version': 1, 'spool': str(self.root / 'spool'),
            'journal': str(self.root / 'journal'), 'ownership': str(self.root / 'owner'),
            'accounts': [{'address': ACCOUNT, 'password_file': str(self.root / 'password')}],
            'cloudflare': {'account_id': 'a' * 32, 'namespace_id': 'b' * 32,
                           'token_file': str(self.root / 'token')},
            'imap': {'host': '127.0.0.1', 'port': 1993, 'server_name': 'postoffice.example.test', 'ca_file': None},
            'lmtp': {'host': '127.0.0.1', 'port': 1024},
            'policy': {'not_before': '2026-11-01T00:00:00Z', 'sender_policy': 'authenticated',
                       'allowed_senders': [], 'return_path_domains': {}}, 'download_limit': 100}
        self.path = self.root / 'config.json'
    def tearDown(self):
        self.temp.cleanup()
    def load(self):
        self.path.write_text(json.dumps(self.config))
        self.path.chmod(0o600)
        return launch.load(self.path)

    def test_local_validation_does_not_connect_and_secrets_change_review_digest(self):
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            first = self.load()
        (self.root / 'password').write_text('changed-secret\n')
        self.assertNotEqual(first['review_sha256'], self.load()['review_sha256'])
        self.assertNotIn('synthetic-secret', first['review_sha256'])

    def test_public_or_duplicate_credentials_and_nonloopback_endpoints_refused(self):
        original = copy.deepcopy(self.config)
        for change in ('duplicate-account', 'remote-imap', 'remote-lmtp', 'unknown-field'):
            self.config = copy.deepcopy(original)
            if change == 'duplicate-account':
                self.config['accounts'] *= 2
            elif change == 'remote-imap':
                self.config['imap']['host'] = 'untrusted.example.test'
            elif change == 'remote-lmtp':
                self.config['lmtp']['host'] = 'untrusted.example.test'
            else:
                self.config['insecure_tls'] = True
            with self.assertRaises(ValueError):
                self.load()
        self.config = original
        (self.root / 'password').chmod(0o644)
        with self.assertRaises(ValueError):
            self.load()

    def test_apply_requires_exact_review_digest_before_client_creation(self):
        loaded = self.load()
        with patch.object(launch, 'CloudflareKV', side_effect=AssertionError('No client before review')):
            for digest in (None, '0' * 64, 'invalid'):
                with self.assertRaises(ValueError):
                    launch.run(loaded, apply=True, reviewed_sha=digest)

    def test_default_run_dispatches_dry_run_and_apply_binds_expected_ownership(self):
        loaded = self.load()
        with patch.object(launch, 'poll_once', return_value={'errors': 0}) as dispatch:
            launch.run(loaded, client=object(), lmtp=object(), imap=object())
            self.assertTrue(dispatch.call_args.kwargs['dry_run'])
            launch.run(loaded, apply=True, reviewed_sha=loaded['review_sha256'],
                       client=object(), lmtp=object(), imap=object())
            self.assertFalse(dispatch.call_args.kwargs['dry_run'])
            self.assertEqual(dispatch.call_args.kwargs['expected_ownership_sha256'], loaded['ownership_sha256'])

    def test_ownership_change_after_review_blocks_before_upstream_access(self):
        transition(self.root / 'owner', ACCOUNT, 0, 'legacy', 'paused')
        transition(self.root / 'owner', ACCOUNT, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)
        loaded = self.load()
        transition(self.root / 'owner', ACCOUNT, 2, 'canonical', 'paused')
        with patch.object(launch, 'CloudflareKV', return_value=object()), self.assertRaises(ValueError):
            launch.run(loaded, apply=True, reviewed_sha=loaded['review_sha256'])

    def test_paused_restore_keeps_generation_monotonic_and_failure_stays_paused(self):
        owner = self.root / 'owner'
        snapshot = transition(owner, ACCOUNT, 0, 'legacy', 'paused')
        transition(owner, ACCOUNT, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)
        transition(owner, ACCOUNT, 2, 'canonical', 'paused')
        lock_inode = (owner / 'ownership.lock').stat().st_ino
        restored = restore_paused(owner, snapshot, 3, lambda: None)
        self.assertEqual(restored['generation'], 4)
        self.assertEqual((owner / 'ownership.lock').stat().st_ino, lock_inode)
        with self.assertRaises(OwnershipRequired):
            transition(owner, ACCOUNT, 1, 'paused', 'canonical', checkpoint_sha256='b' * 64)
        def fail():
            raise OSError('Synthetic restore failed')
        with self.assertRaises(OSError):
            restore_paused(owner, snapshot, 4, fail)
        self.load()
        self.assertEqual(json.loads((owner / 'ownership.json').read_text())['accounts'][ACCOUNT]['owner'], 'paused')


if __name__ == '__main__':
    unittest.main(verbosity=2)
