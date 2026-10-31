"""Generated-local-mail rehearsal only; no real backup or account inputs."""
from email.parser import BytesParser
from email.policy import default
from contextlib import closing
import sqlite3

from mailbox_delivery import deliver, ReconciliationRequired
from mailbox_inventory import Reader, write_report
from mailbox_local_export import message_id
from mailbox_local_plan import candidate, verified_exports
from mailbox_migration_manifest import MAX_MANIFEST, private_object
from mailbox_migration_rehearsal import write, backup_digest, verify_checkpoint
from mailbox_reconcile import locate, MessageNotFound

ACCOUNTS = {'maildev@hymecymeyseh.fun': 'pilot@hymecymeyseh.fun',
            'auroraixion@hymecymeyseh.fun': 'other@hymecymeyseh.fun'}


def fixture(base):
    base.mkdir(mode=0o700)
    store, spool = base / 'store', base / 'spool'
    store.mkdir(mode=0o700)
    spool.mkdir(mode=0o700)
    a, b = ACCOUNTS
    review = {}
    for digit, sender, recipient, reply in (('a', a, b, ''), ('b', b, a, 'a' * 32)):
        mid = digit * 32
        folder = store / mid
        folder.mkdir(mode=0o700)
        write(folder / 'metadata', {'from': sender, 'to': recipient, 'subject': 'Local%20reply',
              'filename': 'sample.bin', 'created': 1604554200, 'reply_to': reply})
        write(folder / 'body', b'Exact local body\r\nwithout final newline')
        write(folder / 'attachment', bytes(range(256)))
        review[mid] = [{'account': sender, 'folder': 'Sent'},
                       {'account': recipient, 'folder': 'INBOX'}]
    return store, spool, review, {'a' * 32: message_id('a' * 32)}


def exercise(base, *, imap, checkpoint):
    store, spool, review, replies = fixture(base / 'local-fixture')
    before = backup_digest(store, spool)
    saved = candidate(store, spool, ACCOUNTS, review, reply_ids=replies)
    path = base / 'local-candidate.json'
    write_report(path, saved)

    def selected():
        document = private_object(path, Reader(), MAX_MANIFEST)
        entries = verified_exports(document, store, spool, ACCOUNTS, review, reply_ids=replies)
        if (len(entries) != 4 or {e['recipient'] for e in entries} != set(ACCOUNTS.values())
                or {e['legacy_id'] for e in entries} != {'a' * 32, 'b' * 32}):
            raise ValueError('Only exact generated pilot exports are allowed')
        return entries

    entries = selected()
    journal = base / 'migration-journal'
    for account in ACCOUNTS.values():
        with imap(account) as client:
            if client.select('Sent', readonly=True)[0] != 'OK':
                assert client.create('Sent')[0] == 'OK'
            assert client.select('Sent', readonly=True)[0] == 'OK'
    attempts = 0
    receipts = {}

    def session(account):
        nonlocal attempts
        attempts += 1
        return imap(account)

    def send(entry, connect):
        return deliver(journal, entry['source_id'], entry['sender'], entry['recipient'],
                       entry['raw'], placement=entry['placement'], account=entry['recipient'],
                       connect=connect)

    for entry in entries:
        result = send(entry, lambda: session(entry['recipient']))
        assert result['state'] == 'delivered'
    with closing(sqlite3.connect(f'file:{journal / "delivery.sqlite"}?mode=ro', uri=True)) as db:
        receipts = {(source, account): marker for source, account, marker in db.execute(
            'SELECT source_id,recipient,delivery_id FROM deliveries')}

    def verify_all():
        verified = selected()
        verify_checkpoint(journal, verified, imap)
        for entry in verified:
            marker = receipts[(entry['source_id'], entry['recipient'])]
            with imap(entry['recipient']) as client:
                found = locate(client, marker, entry['raw'], internaldate=entry['placement']['internaldate'])
                assert found['mailbox'].strip('"') == entry['placement']['folder']
                assert client.select(found['mailbox'], readonly=True)[0] == 'OK'
                status, flags = client.uid('FETCH', str(found['uid']), '(FLAGS)')
                assert status == 'OK' and all(b'\\Seen' not in row for row in flags)
            other = next(a for a in ACCOUNTS.values() if a != entry['recipient'])
            with imap(other) as client:
                try:
                    locate(client, marker, entry['raw'])
                    raise AssertionError('Local copy crossed account ownership')
                except MessageNotFound:
                    pass
            parsed = BytesParser(policy=default).parsebytes(entry['raw'])
            parts = list(parsed.iter_parts())
            assert parts[0].get_payload(decode=True) == b'Exact local body\r\nwithout final newline'
            assert parts[1].get_payload(decode=True) == bytes(range(256))
            if entry['legacy_id'] == 'b' * 32:
                assert str(parsed['In-Reply-To']) == message_id('a' * 32)

    verify_all()
    restore = checkpoint(journal)
    first = entries[0]
    with imap(first['recipient']) as client:
        found = locate(client, receipts[(first['source_id'], first['recipient'])], first['raw'])
        assert client.select(found['mailbox'])[0] == 'OK'
        assert client.uid('STORE', str(found['uid']), '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
        assert client.expunge()[0] == 'OK'
    try:
        verify_all()
        raise AssertionError('Missing copy escaped restore verification')
    except MessageNotFound:
        pass
    restore()
    verify_all()
    with closing(sqlite3.connect(journal / 'delivery.sqlite')) as db:
        db.execute("UPDATE deliveries SET placement='{}'")
        db.commit()
    try:
        verify_all()
        raise AssertionError('Changed local journal placement escaped restore gate')
    except ReconciliationRequired:
        pass
    restore()
    verify_all()

    def no_send():
        raise AssertionError('Local export replay created duplicate copy')

    for entry in selected():
        assert send(entry, no_send)['state'] == 'delivered'
    assert attempts == 4
    assert backup_digest(store, spool) == before
    print('PASS: saved local candidate, exact bodies/attachments, reply links, explicit Sent/INBOX copies, '
          'historical dates, account isolation, unread state, paired restore and four APPEND attempts only.')
