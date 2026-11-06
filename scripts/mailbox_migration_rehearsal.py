"""Synthetic-only inventory/replay/paired-restore exercise for the Dovecot pilot.

No real backup inputs or standalone migration command. All records are generated
here and only the pilot's two disposable accounts are eligible destinations.
"""
from contextlib import closing
from email import policy
from email.message import EmailMessage
import imaplib
import hashlib
import json
from pathlib import Path
import re
import smtplib
import sqlite3

from import_eml import encoded, parse_eml
from mailbox_delivery import deliver, ReconciliationRequired
from mailbox_inventory import Reader, directory, write_report
from mailbox_migration_manifest import (MAX_MANIFEST, candidate, fingerprint,
                                        private_object, verify)
from mailbox_placement import archived_placement, placement_json
from mailbox_reconcile import locate, MessageNotFound, reconcile

ALIASES = {'maildev@hymecymeyseh.fun': 'pilot@hymecymeyseh.fun',
           'auroraixion@hymecymeyseh.fun': 'other@hymecymeyseh.fun'}
ENVELOPE_SENDER = 'bounce+test=id@relay.example.test'


def write(path, value):
    path.write_bytes(json.dumps(value).encode() if isinstance(value, dict) else value)
    path.chmod(0o600)


def fixture(base):
    """Build private synthetic backups, including deliberately excluded records."""
    base = Path(base)
    base.mkdir(mode=0o700)
    store, spool = base / 'store', base / 'spool'
    store.mkdir(mode=0o700)
    spool.mkdir(mode=0o700)
    msg = EmailMessage(policy=policy.SMTP)
    msg['From'] = 'synthetic@example.test'
    # Envelope ownership must never be inferred from the visible To header.
    msg['To'] = 'unrelated@example.test'
    msg['Subject'] = 'Synthetic migration café 日本語'
    msg.set_content('Synthetic migration body.\n')
    msg.add_alternative('<html><body><p>Synthetic HTML.</p></body></html>', subtype='html')
    attachment = bytes(range(256))
    msg.add_attachment(attachment, maintype='application', subtype='octet-stream', filename='sample.bin')
    raw = msg.as_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    entries = []
    for index, (legacy_recipient, target) in enumerate(ALIASES.items(), 1):
        mid = str(index) * 32
        archive_id = f'{index:08x}-0000-4000-8000-000000000001'
        parsed = parse_eml(raw, legacy_recipient)
        directory = store / mid
        directory.mkdir(mode=0o700)
        meta = {k: parsed[k] for k in ('from', 'to')}
        meta.update({k: encoded(parsed[k]) for k in ('subject', 'filename')})
        meta.update(created=123, reply_to='', source_key=digest)
        write(directory / 'metadata', meta)
        write(directory / 'body', parsed['body'])
        write(directory / 'attachment', parsed['attachment'])
        key = 'pending/' + archive_id + '.eml'
        write(spool / (archive_id + '.eml'), raw)
        write(spool / (archive_id + '.json'), {'key': key, 'size': len(raw),
              'kv_metadata': {'envelopeTo': legacy_recipient, 'envelopeFrom': ENVELOPE_SENDER,
                              'receivedAt': '2020-11-05T00:30:00.999-05:00'}})
        write(spool / (archive_id + '.ack.json'), {'version': 1, 'state': 'imported',
              'key': key, 'source_key': digest, 'message_id': mid, 'recipient': legacy_recipient})
        entries.append({'source_id': 'archive-sha256:' + digest,
                        'recipient': target, 'sender': ENVELOPE_SENDER, 'raw': raw,
                        'legacy_recipient': legacy_recipient,
                        'legacy_id': mid, 'archive_id': archive_id, 'sha256': digest})

    # A local/unlinked record is accounted for but must not be re-created as an
    # alleged original SMTP message. A broken source record requires review.
    for digit, source in (('3', None), ('4', '0' * 64)):
        directory = store / (digit * 32)
        directory.mkdir(mode=0o700)
        meta = {'from': next(iter(ALIASES)), 'to': list(ALIASES)[1],
                'subject': 'Local%20composition', 'filename': '',
                'reply_to': '', 'created': 123}
        if source:
            meta['source_key'] = source
        write(directory / 'metadata', meta)
        write(directory / 'body', b'Local-only body, never synthesized as original MIME.')
    held = '00000003-0000-4000-8000-000000000001'
    write(spool / (held + '.eml'), raw + b'Unacknowledged synthetic archive.\r\n')
    write(spool / (held + '.json'), {'key': 'pending/' + held + '.eml',
          'size': len(raw) + len(b'Unacknowledged synthetic archive.\r\n'),
          'kv_metadata': {'envelopeTo': next(iter(ALIASES))}})
    return store, spool, entries


def backup_digest(store, spool):
    return {str(p): (p.stat().st_mode, hashlib.sha256(p.read_bytes()).hexdigest())
            for root in (store, spool) for p in root.rglob('*') if p.is_file()}


def verified_entries(store, spool, path, expected):
    """Materialize a verified candidate only for this exact generated fixture.

    The candidate is still non-authorizing. The harness permits only its two
    known synthetic originals and disposable aliases, with no real input CLI.
    All raw bytes are checked and loaded before any delivery connection opens.
    """
    reader = Reader()
    saved = private_object(path, reader, MAX_MANIFEST)
    current = candidate(store, spool, ALIASES, reader=reader)
    verify(saved, current)
    entries = []
    with directory(spool) as fd:
        for entry in current['entries']:
            raw = reader.read(fd, entry['archive_id'] + '.eml', 25 * 1024 * 1024)
            if hashlib.sha256(raw).hexdigest() != entry['source_sha256']:
                raise ValueError('Original changed after candidate verification')
            entries.append({'source_id': entry['source_id'], 'recipient': entry['recipient'],
                            'sender': entry['envelope_sender'], 'raw': raw,
                            'legacy_recipient': entry['legacy_recipient'],
                            'legacy_id': entry['legacy_id'], 'archive_id': entry['archive_id'],
                            'sha256': entry['source_sha256']})
    if (entries != expected or len(entries) != 2
            or {entry['recipient'] for entry in entries} != {
                'pilot@hymecymeyseh.fun', 'other@hymecymeyseh.fun'}):
        raise ValueError('Candidate differs from the exact synthetic fixture')
    if fingerprint(store, spool, reader) != current['snapshot_sha256']:
        raise ValueError('Backups changed while loading verified originals')
    return entries


def historical_entries(store, spool, path, expected):
    """Opt-in proposed policy for exact synthetic inputs, never live authorization."""
    entries = verified_entries(store, spool, path, expected)
    reader = Reader()
    before = fingerprint(store, spool, reader)
    saved = private_object(path, reader, MAX_MANIFEST)
    if before != saved['snapshot_sha256']:
        raise ValueError('Historical inputs changed after manifest verification')
    for entry in entries:
        metadata = private_object(spool / (entry['archive_id'] + '.json'), reader, 65536)
        entry['placement'] = archived_placement(metadata.get('kv_metadata'))
    if fingerprint(store, spool, reader) != before:
        raise ValueError('Historical inputs changed during placement selection')
    return entries


def verify_checkpoint(journal, entries, imap):
    """Read-only paired-state gate; a cached delivered receipt is not enough."""
    with closing(sqlite3.connect(f'file:{journal / "delivery.sqlite"}?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT source_id,recipient,sender,digest,raw,state,delivery_id '
                          ',delivery_method,placement FROM deliveries').fetchall()
    expected = {(e['source_id'], e['recipient']): e for e in entries}
    if (len(expected) != len(entries) or len(rows) != len(expected)
            or {(r[0], r[1]) for r in rows} != set(expected)):
        raise ReconciliationRequired('Checkpoint journal membership differs; no replay permitted')
    evidence = []
    for source, recipient, sender, digest, raw, state, marker, method, placement in rows:
        entry = expected[(source, recipient)]
        if (not isinstance(marker, str) or not re.fullmatch(r'[0-9a-f]{32}', marker)
                or (sender, digest, raw, state) !=
                (entry['sender'], entry['sha256'], entry['raw'], 'delivered')):
            raise ReconciliationRequired('Checkpoint journal evidence differs; no replay permitted')
        planned = entry.get('placement')
        if (method, placement) != (('imap-append', placement_json(planned)) if planned else ('lmtp', None)):
            raise ReconciliationRequired('Checkpoint placement differs; no replay permitted')
        # The factory is supplied by the isolated, account-bound TLS harness.
        with imap(recipient) as client:
            found = locate(client, marker, raw, internaldate=planned['internaldate'] if planned else None)
            assert client.select(found['mailbox'], readonly=True)[0] == 'OK'
            status, flags = client.uid('FETCH', str(found['uid']), '(FLAGS)')
            assert status == 'OK' and flags and all(b'\\Seen' not in row for row in flags)
        evidence.append((entry, marker, found))
    return evidence


def exercise(base, *, lmtp, imap, checkpoint, historical=False):
    """Use only harness-created accounts, listeners, snapshots and synthetic data."""
    select_entries = historical_entries if historical else verified_entries
    store, spool, expected = fixture(base / 'migration-fixture')
    before = backup_digest(store, spool)
    manifest = candidate(store, spool, ALIASES)
    assert manifest['inventory_counts']['messages'] == {
        'archive-verified': 2, 'local-or-unlinked-legacy': 1, 'unresolved': 1}
    assert manifest['inventory_counts']['archives'] == {'linked-verified': 2, 'held-or-unacknowledged': 1}
    assert len(manifest['excluded_messages']) == 2 and len(manifest['excluded_archives']) == 1
    path = base / 'migration-candidate.json'
    write_report(path, manifest)
    entries = select_entries(store, spool, path, expected)
    journal = base / 'migration-journal'
    sends = 0

    def send(entry, connect):
        return deliver(journal, entry['source_id'], entry['sender'],
                       entry['recipient'], entry['raw'], connect=connect,
                       placement=entry.get('placement'),
                       account=entry['recipient'] if historical else None)

    def counted_lmtp():
        nonlocal sends
        sends += 1
        return imap(active_recipient) if historical else lmtp()

    active_recipient = entries[0]['recipient']
    assert send(entries[0], counted_lmtp)['state'] == 'delivered'
    active_recipient = entries[1]['recipient']

    class LostReply:
        def __init__(self):
            self.client = counted_lmtp()

        def sendmail(self, sender, recipients, raw):
            assert self.client.sendmail(sender, recipients, raw) == {}
            raise smtplib.SMTPServerDisconnected('Synthetic lost final reply')

        def append(self, *args):
            assert self.client.append(*args)[0] == 'OK'
            raise imaplib.IMAP4.abort('Synthetic lost final APPEND reply')

        def logout(self):
            return self.client.logout()

        def shutdown(self):
            return self.client.shutdown()

        def close(self):
            self.client.close()

    try:
        send(entries[1], LostReply)
        raise AssertionError('Lost acceptance must remain uncertain')
    except (smtplib.SMTPServerDisconnected, imaplib.IMAP4.abort):
        pass
    second = entries[1]
    result = reconcile(journal, second['source_id'], second['recipient'],
                       account=second['recipient'], connect=lambda: imap(second['recipient']))
    assert result['state'] == 'delivered'

    def no_send():
        raise AssertionError('Rehearsal replay attempted duplicate LMTP delivery')

    entries = select_entries(store, spool, path, expected)
    for entry in entries:
        assert send(entry, no_send)['state'] == 'delivered'
    evidence = verify_checkpoint(journal, entries, imap)
    for entry, marker, _ in evidence:
        other = next(account for account in ALIASES.values() if account != entry['recipient'])
        with imap(other) as client:
            try:
                locate(client, marker, entry['raw'])
                raise AssertionError('Rehearsal crossed account ownership')
            except MessageNotFound:
                pass

    # The harness stops Dovecot and copies mail storage plus this journal to
    # one checkpoint. The restore callback also runs with Dovecot stopped.
    restore = checkpoint(journal)
    first, _, found = evidence[0]
    with imap(first['recipient']) as client:
        assert client.select(found['mailbox'])[0] == 'OK'
        assert client.uid('STORE', str(found['uid']), '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
        assert client.expunge()[0] == 'OK'
    try:
        verify_checkpoint(journal, entries, imap)
        raise AssertionError('Mailbox/journal mismatch must block replay')
    except MessageNotFound:
        pass
    restore()
    entries = select_entries(store, spool, path, expected)
    verify_checkpoint(journal, entries, imap)

    with closing(sqlite3.connect(journal / 'delivery.sqlite')) as db:
        db.execute("UPDATE deliveries SET state='attempted'")
        db.commit()
    try:
        verify_checkpoint(journal, entries, imap)
        raise AssertionError('Uncertain journal restore must block replay')
    except ReconciliationRequired:
        pass
    restore()
    entries = select_entries(store, spool, path, expected)
    verify_checkpoint(journal, entries, imap)
    for entry in entries:
        assert send(entry, no_send)['state'] == 'delivered'
    if historical:
        with closing(sqlite3.connect(journal / 'delivery.sqlite')) as db:
            wrong = dict(entries[0]['placement'])
            wrong['internaldate'] += 1
            db.execute('UPDATE deliveries SET placement=?', (placement_json(wrong),))
            db.commit()
        try:
            verify_checkpoint(journal, entries, imap)
            raise AssertionError('Changed journal date must block replay')
        except ReconciliationRequired:
            pass
        restore()
        verify_checkpoint(journal, entries, imap)
    assert sends == 2, 'Excluded records or retries caused an extra delivery'
    assert backup_digest(store, spool) == before, 'Rehearsal changed its backup inputs'
    print('PASS: saved candidate verification and exclusions, exact original MIME, '
          'per-recipient identity, isolated accounts, uncertain-acceptance recovery, '
          'duplicate-free replay, unread state, paired stopped-service restore, '
          'and mailbox/journal/date mismatch gates; two delivery attempts only. '
          + ('Historical INTERNALDATE verified before and after restore.' if historical else 'LMTP mode.'))
