"""Synthetic archive adapter plus actual disposable LMTP/TLS-IMAP acceptance."""
from email.message import EmailMessage
from email.policy import SMTP
import json
import sqlite3
from contextlib import closing

from mailbox_ingress_owner import initialize, transition, writer, OwnershipRequired
from mailbox_reconcile import locate, MessageNotFound
from canonical_archive import CanonicalArchive
from fetch_inbound import receipt_key, exclusive_write
from canonical_launch import load, run as launch
from mailbox_restore_evidence import inspect as restore_evidence


def exercise(base, *, lmtp, imap, password, imap_port, lmtp_port, checkpoint):
    account, other = 'pilot@hymecymeyseh.fun', 'other@hymecymeyseh.fun'
    owner = base / 'ingress-owner'
    owner.mkdir(mode=0o700)
    initialize(owner, [account, other])
    transition(owner, account, 0, 'legacy', 'paused')
    transition(owner, account, 1, 'paused', 'canonical', checkpoint_sha256='a' * 64)
    with writer(owner, other, 'legacy'):
        pass
    try:
        with writer(owner, account, 'legacy'):
            raise AssertionError('Legacy gate permitted canonical account')
    except OwnershipRequired:
        pass
    message = EmailMessage(policy=SMTP)
    message['Received'] = 'from synthetic.example.test by cloudflare-email.net (cloudflare) id fixture'
    message['Authentication-Results'] = ('mx.cloudflare.net; dkim=pass header.d=relay.example.test; '
        'dkim=pass header.d=example.test; dmarc=pass header.from=example.test; '
        'spf=pass smtp.mailfrom=bounce@example.test')
    message['X-CF-SpamH-Score'] = '1'
    message['From'] = 'synthetic@example.test'
    message['To'] = 'unrelated@example.test'
    message['Subject'] = 'Screenshot-only canonical ingress'
    message.make_mixed()
    for index in (1, 2):
        message.add_attachment(bytes(range(256)), maintype='image', subtype='png', filename=f'{index}.png')
    raw = message.as_bytes()
    metadata = {'envelopeTo': account, 'envelopeFrom': 'bounce@example.test',
                'receivedAt': '2026-11-01T12:00:00Z'}
    key = 'pending/01234567-89ab-cdef-0123-456789abcdef.eml'

    class Archive:
        writes = 0
        lost_once = True
        def __init__(self):
            self.originals = {key: raw}
            self.metadata = {key: dict(metadata)}
            self.receipts = {}
        def list_keys(self, *, prefix, cursor, limit):
            return {'keys': [{'name': k, 'metadata': dict(v)} for k, v in self.metadata.items()], 'cursor': None}
        def get_value(self, requested, *, missing_ok=False):
            if requested in self.originals:
                return self.originals[requested]
            return None if requested not in self.receipts else json.dumps(self.receipts[requested]).encode()
        def get_metadata(self, requested):
            return dict(self.metadata[requested])
        def put_receipt(self, requested, value):
            self.writes += 1
            self.receipts[receipt_key(requested)] = value
            if self.lost_once:
                self.lost_once = False
                raise TimeoutError('Synthetic lost final upstream acknowledgment reply')

    upstream = Archive()
    spool = base / 'ingress-spool'
    spool.mkdir(mode=0o700)
    exclusive_write(spool / key.removeprefix('pending/'), raw)
    exclusive_write(spool / key.removeprefix('pending/').replace('.eml', '.json'),
                    json.dumps({'key': key, 'size': len(raw), 'kv_metadata': metadata}).encode())
    archive = CanonicalArchive(upstream, spool, {account, other})
    exclusive_write(base / 'ingress-password', password.encode())
    exclusive_write(base / 'ingress-token', b'generated-token-not-used')
    exclusive_write(base / 'ingress-ca.pem', (base / 'cert.pem').read_bytes())
    config = {'version': 1, 'spool': str(spool), 'journal': str(base / 'canonical-ingress-journal'),
              'ownership': str(owner), 'accounts': [{'address': account, 'password_file': str(base / 'ingress-password')}],
              'cloudflare': {'account_id': '1' * 32, 'namespace_id': '2' * 32, 'token_file': str(base / 'ingress-token')},
              'imap': {'host': '127.0.0.1', 'port': imap_port, 'server_name': 'postoffice.hymecymeyseh.fun',
                       'ca_file': str(base / 'ingress-ca.pem')},
              'lmtp': {'host': '127.0.0.1', 'port': lmtp_port},
              'policy': {'not_before': '2026-11-01T00:00:00Z', 'sender_policy': 'authenticated',
                         'allowed_senders': [], 'return_path_domains': {}}, 'download_limit': 10}
    config_path = base / 'ingress-config.json'
    exclusive_write(config_path, json.dumps(config).encode())
    attempts = 0
    def counted_lmtp():
        nonlocal attempts
        attempts += 1
        return lmtp()
    def run(*, refresh=False):
        loaded = load(config_path)
        return launch(loaded, apply=True, reviewed_sha=loaded['review_sha256'], refresh=refresh,
                      client=upstream, lmtp=counted_lmtp)
    assert run()['errors'] == 1, 'Lost upstream response must be recorded as an error'
    recovered = run()
    assert recovered['verified'] == 1 and recovered['errors'] == 0
    assert run()['recorded'] == 1
    result = {'receipt': archive.local(key)}
    assert attempts == 1 and upstream.writes == 1
    assert archive.local(key) == result['receipt']
    assert result['receipt']['backend'] == 'dovecot' and result['receipt']['version'] == 2
    marker = result['receipt']['delivery_id']
    with imap(account) as client:
        evidence = locate(client, marker, raw, include_message=True)
        assert client.select(evidence['mailbox'], readonly=True)[0] == 'OK'
        status, flags = client.uid('FETCH', str(evidence['uid']), '(FLAGS)')
        assert status == 'OK' and all(b'\\Seen' not in row for row in flags)
    with imap(other) as client:
        try:
            locate(client, marker, raw)
            raise AssertionError('Canonical ingress crossed account ownership')
        except MessageNotFound:
            pass
    # Pause every participant before the paired mailbox/journal/spool snapshot.
    transition(owner, account, 2, 'canonical', 'paused')
    paused = transition(owner, other, 3, 'legacy', 'paused')
    restore = checkpoint(base / 'canonical-ingress-journal', owner, spool)
    transition(owner, account, paused['generation'], 'paused', 'canonical', checkpoint_sha256='b' * 64)
    with imap(account) as client:
        found = locate(client, marker, raw)
        assert client.select(found['mailbox'])[0] == 'OK'
        assert client.uid('STORE', str(found['uid']), '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
        assert client.expunge()[0] == 'OK'
    assert run(refresh=True)['errors'] == 1, 'Missing mailbox evidence must block acknowledgment/replay'
    with closing(sqlite3.connect(base / 'canonical-ingress-journal/delivery.sqlite')) as db:
        db.execute("UPDATE deliveries SET state='attempted'")
        db.commit()
    assert run(refresh=True)['errors'] == 1, 'Uncertain journal must not resend'
    transition(owner, account, 5, 'canonical', 'paused')
    lock_inode = (owner / 'ownership.lock').stat().st_ino
    restored = restore()
    assert restored['generation'] > paused['generation']
    assert (owner / 'ownership.lock').stat().st_ino == lock_inode
    try:
        transition(owner, account, paused['generation'], 'paused', 'canonical', checkpoint_sha256='c' * 64)
        raise AssertionError('Stale pre-restore generation permitted resume')
    except OwnershipRequired:
        pass
    resumed = transition(owner, account, restored['generation'], 'paused', 'canonical', checkpoint_sha256='c' * 64)
    assert run(refresh=True)['verified'] == 1
    # A second accepted message is newer than the first backup checkpoint.
    message.replace_header('Subject', 'Post-checkpoint canonical arrival')
    later_raw = message.as_bytes()
    later_key = 'pending/11234567-89ab-cdef-0123-456789abcdef.eml'
    upstream.originals[later_key] = later_raw
    upstream.metadata[later_key] = {**metadata, 'receivedAt': '2026-11-01T12:01:00Z'}
    later_pass = run()
    assert later_pass['delivered'] == 1 and later_pass['errors'] == 0
    later_receipt = archive.local(later_key)
    assert attempts == 2 and upstream.writes == 2
    transition(owner, account, resumed['generation'], 'canonical', 'paused')
    restore_later = checkpoint(base / 'canonical-ingress-journal', owner, spool)
    early_restored = restore()
    evidence = restore_evidence(base / 'canonical-ingress-journal', later_receipt, later_raw,
                               upstream.metadata[later_key], accounts={account}, imap=imap)
    assert evidence['journal_evidence'] == evidence['mailbox_evidence'] == 'missing'
    assert evidence['verdict'] == 'review-required' and not evidence['delivery_authorized']
    early_resumed = transition(owner, account, early_restored['generation'], 'paused', 'canonical',
                               checkpoint_sha256='e' * 64)
    blocked = run(refresh=True)
    assert blocked['errors'] == 1 and blocked['verified'] == 1
    assert attempts == 2 and upstream.writes == 2, 'Old restore caused post-checkpoint resend'
    transition(owner, account, early_resumed['generation'], 'canonical', 'paused')
    later_restored = restore_later()
    evidence = restore_evidence(base / 'canonical-ingress-journal', later_receipt, later_raw,
                               upstream.metadata[later_key], accounts={account}, imap=imap)
    assert evidence['verdict'] == 'verified' and not evidence['delivery_authorized']
    resumed = transition(owner, account, later_restored['generation'], 'paused', 'canonical',
                         checkpoint_sha256='f' * 64)
    complete = run(refresh=True)
    assert complete['verified'] == 2 and complete['errors'] == 0
    paused_again = transition(owner, account, resumed['generation'], 'canonical', 'paused')
    try:
        run()
        raise AssertionError('Paused canonical poller ran')
    except ValueError:
        pass
    transition(owner, account, paused_again['generation'], 'paused', 'legacy', checkpoint_sha256='d' * 64)
    with writer(owner, account, 'legacy'):
        pass
    try:
        run()
        raise AssertionError('Canonical poller ran after legacy rollback')
    except ValueError:
        pass
    assert attempts == 2 and upstream.writes == 2
    print('PASS: canonical polling dispatcher, cooperating ownership gate, screenshot-only/two-attachment original via actual LMTP, '
          'fresh TLS IMAP proof before proposed v2 acknowledgment, account isolation, unread state '
          'and lost-ack recovery; reviewed launch, paused paired restore, monotonic ownership generations '
          'and legacy rollback exclusion; post-checkpoint missing evidence blocks resend and a newer paired '
          'checkpoint recovers both messages with exactly two deliveries and two receipt writes.')
