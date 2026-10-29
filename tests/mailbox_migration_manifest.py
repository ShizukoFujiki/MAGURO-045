"""Synthetic offline manifest provenance, explicit ownership and no-write checks."""
import copy
from email import policy
from email.message import EmailMessage
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from import_eml import encoded, parse_eml
import mailbox_migration_manifest as manifest
from mailbox_inventory import BudgetExceeded, Reader

ACCOUNTS = {'maildev@hymecymeyseh.fun': 'pilot@hymecymeyseh.fun',
            'auroraixion@hymecymeyseh.fun': 'other@hymecymeyseh.fun'}


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mb-manifest-')
        self.base = Path(self.temp.name)
        self.store, self.spool = self.base / 'store', self.base / 'spool'
        self.store.mkdir(mode=0o700)
        self.spool.mkdir(mode=0o700)
        message = EmailMessage(policy=policy.SMTP)
        message['From'] = 'visible@example.test'
        message['To'] = 'not-the-owner@example.test'
        message['Subject'] = 'PRIVATE SUBJECT café 日本語'
        message.set_content('PRIVATE BODY')
        message.add_alternative('<p>PRIVATE HTML</p>', subtype='html')
        message.add_attachment(bytes(range(256)), maintype='application', subtype='octet-stream',
                               filename='PRIVATE-FILENAME.bin')
        self.raw = message.as_bytes()
        self.sha = hashlib.sha256(self.raw).hexdigest()
        for index, recipient in enumerate(ACCOUNTS, 1):
            self.add_import(index, recipient)
        self.local('3')
        self.local('4', source='0' * 64)
        self.add_import(3, next(iter(ACCOUNTS)), acknowledged=False, stored=False)
        self.mapping = self.base / 'accounts.json'
        self.write(self.mapping, {'accounts': ACCOUNTS})
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.temp.cleanup()

    def write(self, path, value):
        path.write_bytes(json.dumps(value).encode() if isinstance(value, dict) else value)
        path.chmod(0o600)

    def add_import(self, index, recipient, *, acknowledged=True, stored=True):
        mid = str(index) * 32
        archive_id = f'{index:08x}-0000-4000-8000-000000000001'
        key = 'pending/' + archive_id + '.eml'
        raw = self.raw if acknowledged else self.raw + b'Unacknowledged archive.\r\n'
        self.write(self.spool / (archive_id + '.eml'), raw)
        self.write(self.spool / (archive_id + '.json'), {'key': key, 'size': len(raw),
                   'kv_metadata': {'envelopeTo': recipient,
                                   'envelopeFrom': 'bounce+id=abc@relay.example.test'}})
        if acknowledged:
            self.write(self.spool / (archive_id + '.ack.json'), {'version': 1, 'state': 'imported',
                       'key': key, 'source_key': self.sha, 'recipient': recipient, 'message_id': mid})
        if stored:
            parsed = parse_eml(self.raw, recipient)
            directory = self.store / mid
            directory.mkdir(mode=0o700)
            meta = {k: parsed[k] for k in ('from', 'to')}
            meta.update({k: encoded(parsed[k]) for k in ('subject', 'filename')})
            meta.update(created=123, reply_to='', source_key=self.sha)
            self.write(directory / 'metadata', meta)
            self.write(directory / 'body', parsed['body'])
            self.write(directory / 'attachment', parsed['attachment'])

    def local(self, digit, source=None):
        directory = self.store / (digit * 32)
        directory.mkdir(mode=0o700)
        meta = {'from': next(iter(ACCOUNTS)), 'to': list(ACCOUNTS)[1],
                'subject': 'PRIVATE%20LOCAL', 'filename': '', 'reply_to': '', 'created': 123}
        if source is not None:
            meta['source_key'] = source
        self.write(directory / 'metadata', meta)
        self.write(directory / 'body', b'PRIVATE LOCAL BODY')

    def plan(self, accounts=None, **kwargs):
        return manifest.candidate(self.store, self.spool, ACCOUNTS if accounts is None else accounts, **kwargs)

    def snapshot(self):
        return {str(p): (p.stat().st_mode, p.read_bytes()) for root in (self.store, self.spool)
                for p in root.rglob('*') if p.is_file()}

    def test_exact_candidates_and_every_exclusion_are_accounted_without_writes(self):
        before = self.snapshot()
        result = self.plan()
        self.assertFalse(result['delivery_authorized'])
        self.assertEqual(len(result['entries']), 2)
        self.assertEqual(len(result['excluded_messages']), 2)
        self.assertEqual(len(result['excluded_archives']), 1)
        self.assertEqual(result['excluded_archives'][0]['classification'], 'held-or-unacknowledged')
        self.assertEqual({e['recipient'] for e in result['entries']}, set(ACCOUNTS.values()))
        self.assertEqual({e['source_id'] for e in result['entries']}, {'archive-sha256:' + self.sha})
        self.assertEqual({e['envelope_sender'] for e in result['entries']}, {'bounce+id=abc@relay.example.test'})
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.assertNotIn('not-the-owner', json.dumps(result))

    def test_identity_is_stable_across_unrelated_snapshot_changes(self):
        before = self.plan()
        self.local('5')
        after = self.plan()
        self.assertEqual(before['entries'], after['entries'])
        self.assertNotEqual(before['snapshot_sha256'], after['snapshot_sha256'])
        self.assertNotEqual(before['manifest_sha256'], after['manifest_sha256'])

    def test_accounts_are_explicit_unselected_accounts_are_excluded(self):
        result = self.plan({next(iter(ACCOUNTS)): next(iter(ACCOUNTS.values()))})
        self.assertEqual(len(result['entries']), 1)
        self.assertTrue(any('account-not-selected' in e['reasons'] for e in result['excluded_messages']))
        for accounts in ({}, {'unknown@example.test': 'target@example.test'},
                         {source: 'one@example.test' for source in ACCOUNTS},
                         {next(iter(ACCOUNTS)): '*@example.test'}):
            with self.subTest(accounts=accounts), self.assertRaises(ValueError):
                self.plan(accounts)

    def test_missing_envelope_and_invalid_date_are_excluded_and_null_sender_is_preserved(self):
        path = self.spool / '00000001-0000-4000-8000-000000000001.json'
        meta = json.loads(path.read_bytes())
        del meta['kv_metadata']['envelopeFrom']
        self.write(path, meta)
        result = self.plan()
        self.assertEqual(len(result['entries']), 1)
        self.assertTrue(any('envelope-sender-unavailable-or-invalid' in e['reasons']
                            for e in result['excluded_messages']))
        meta['kv_metadata']['envelopeFrom'] = ''
        self.write(path, meta)
        self.assertEqual(self.plan()['entries'][0]['envelope_sender'], '')
        path = self.store / ('1' * 32) / 'metadata'
        meta = json.loads(path.read_bytes())
        for value in (True, -1, 2**63, '123'):
            meta['created'] = value
            self.write(path, meta)
            self.assertEqual(len(self.plan()['entries']), 1)

    def test_changed_body_and_duplicate_provenance_never_become_candidates(self):
        self.write(self.store / ('1' * 32) / 'body', b'changed')
        self.assertEqual(len(self.plan()['entries']), 1)
        self.add_import(6, list(ACCOUNTS)[1])
        result = self.plan()
        self.assertEqual(result['entries'], [])
        self.assertEqual(len(result['excluded_messages']), 5)
        self.assertEqual(len(result['excluded_archives']), 4)

    def test_forged_digest_authorization_or_mapping_cannot_verify(self):
        result = self.plan()
        manifest.verify(copy.deepcopy(result), result)
        for field, value in (('delivery_authorized', True), ('entries', []),
                             ('account_mapping_sha256', '0' * 64)):
            saved = copy.deepcopy(result)
            saved[field] = value
            del saved['manifest_sha256']
            saved['manifest_sha256'] = manifest.digest(saved)
            with self.subTest(field=field), self.assertRaises(ValueError):
                manifest.verify(saved, result)
        changed = self.plan({source: 'new-' + target for source, target in ACCOUNTS.items()})
        with self.assertRaises(ValueError):
            manifest.verify(result, changed)
        # JSON booleans/floats must not masquerade as integers through Python's
        # equality rules, even when the supplied digest is left unchanged.
        for field, value in (('version', True), ('version', 1.0)):
            saved = copy.deepcopy(result)
            saved[field] = value
            with self.assertRaises(ValueError):
                manifest.verify(saved, result)

    def test_input_mutation_and_cumulative_budget_abort(self):
        real = manifest.inventory
        def altered(*args, **kwargs):
            result = real(*args, **kwargs)
            self.write(self.store / ('1' * 32) / 'body', b'changed during scan')
            return result
        with patch.object(manifest, 'inventory', side_effect=altered), self.assertRaises(ValueError):
            self.plan()
        reader = Reader()
        reader.remaining = 3
        with self.assertRaises(BudgetExceeded):
            self.plan(reader=reader)

    def test_inventory_and_fingerprints_share_one_cumulative_budget(self):
        reader = Reader()
        initial = reader.remaining
        self.plan(reader=reader)
        total_cost = initial - reader.remaining
        inventory_reader = Reader()
        manifest.inventory(self.store, self.spool, reader=inventory_reader)
        inventory_cost = initial - inventory_reader.remaining
        # Enough for the other passes, but not for inventory as well. Giving
        # inventory an independent fresh budget would wrongly allow this plan.
        reader = Reader()
        reader.remaining = total_cost - inventory_cost + 1
        with self.assertRaises(BudgetExceeded):
            self.plan(reader=reader)
        with patch.object(manifest, 'MAX_SNAPSHOT_ENTRIES', 2), self.assertRaises(BudgetExceeded):
            self.plan()

    def test_unsafe_files_and_unexpected_entries_abort(self):
        path = self.spool / '00000001-0000-4000-8000-000000000001.eml'
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.plan()
        path.unlink()
        path.symlink_to(self.spool / '00000002-0000-4000-8000-000000000001.eml')
        with self.assertRaises(OSError):
            self.plan()
        path.unlink()
        self.write(path, self.raw)
        self.write(self.spool / 'unexpected', b'extra')
        with self.assertRaises(ValueError):
            self.plan()

    def cli(self, *extra):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/mailbox_migration_manifest.py'),
                               '--store', str(self.store), '--spool', str(self.spool),
                               '--mapping', str(self.mapping), *map(str, extra)],
                              capture_output=True, text=True, timeout=30)

    def test_cli_private_output_verification_overwrite_and_stale_candidate(self):
        output = self.base / 'manifest.json'
        before = self.snapshot()
        result = self.cli('--output', output)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn('@', result.stdout)
        self.assertNotIn('PRIVATE', result.stdout + result.stderr)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        saved = output.read_bytes()
        self.assertEqual(self.cli('--verify', output).returncode, 2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.cli('--output', output).returncode, 1)
        self.assertEqual(output.read_bytes(), saved)
        self.write(self.store / ('1' * 32) / 'body', b'changed after planning')
        self.assertEqual(self.cli('--verify', output).returncode, 1)
        self.assertEqual(output.read_bytes(), saved)

    def test_cli_refuses_overlapping_inputs_and_duplicate_mapping_properties(self):
        self.assertEqual(self.cli('--output', self.store / 'manifest.json').returncode, 1)
        self.assertEqual(self.cli('--output', self.mapping).returncode, 1)
        self.mapping.write_text('{"accounts":{},"accounts":{}}')
        self.assertEqual(self.cli('--output', self.base / 'manifest.json').returncode, 1)
        self.assertFalse((self.base / 'manifest.json').exists())

    def test_no_exclusions_returns_zero_but_never_authorizes_delivery(self):
        for digit in ('3', '4'):
            directory = self.store / (digit * 32)
            for file in directory.iterdir():
                file.unlink()
            directory.rmdir()
        for suffix in ('.eml', '.json'):
            (self.spool / ('00000003-0000-4000-8000-000000000001' + suffix)).unlink()
        output = self.base / 'complete.json'
        self.assertEqual(self.cli('--output', output).returncode, 0)
        self.assertEqual(self.cli('--verify', output).returncode, 0)
        saved = json.loads(output.read_bytes())
        self.assertFalse(saved['delivery_authorized'])
        self.assertEqual(len(saved['entries']), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
