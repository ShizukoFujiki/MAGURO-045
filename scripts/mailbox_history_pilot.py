"""Synthetic historical APPEND acceptance helper for the isolated Dovecot pilot."""
from contextlib import closing
from email import policy
from email.message import EmailMessage
import hashlib
import imaplib
import sqlite3

from mailbox_delivery import deliver
from mailbox_placement import archived_placement
from mailbox_reconcile import locate, MessageNotFound, reconcile


def exercise(base, *, imap):
    account, other = 'pilot@hymecymeyseh.fun', 'other@hymecymeyseh.fun'
    placement = archived_placement({'receivedAt': '2020-11-05T00:30:00.999-05:00'})
    journal = base / 'history-journal'
    attempts = 0
    originals = []
    for number in (1, 2):
        msg = EmailMessage(policy=policy.SMTP)
        msg['From'] = 'synthetic@example.test'
        msg['To'] = 'unrelated@example.test'
        # The gateway receipt time, not this sender-provided value, controls
        # INTERNALDATE. The header remains unchanged as part of original MIME.
        msg['Date'] = 'Sun, 01 Jan 2040 00:00:00 +0000'
        msg['Subject'] = f'Historical date café fixture {number}'
        msg.set_content('Synthetic historical body.')
        msg.add_alternative('<p>Historical HTML.</p>', subtype='html')
        for name in ('one.bin', 'two.bin'):
            msg.add_attachment(bytes(range(256)), maintype='application', subtype='octet-stream', filename=name)
        raw = msg.as_bytes()
        originals.append(('archive-sha256:' + hashlib.sha256(raw).hexdigest(), raw))

    def append_session():
        nonlocal attempts
        attempts += 1
        return imap(account)

    def send(source, raw, connect):
        return deliver(journal, source, 'bounce@example.test', account, raw,
                       placement=placement, account=account, connect=connect)

    first_source, first_raw = originals[0]
    receipt = send(first_source, first_raw, append_session)
    assert receipt['placement'] == placement

    class LostReply:
        def __init__(self):
            self.client = append_session()

        def append(self, *args):
            assert self.client.append(*args)[0] == 'OK'
            raise imaplib.IMAP4.abort('Synthetic lost final APPEND reply')

        def logout(self):
            return self.client.logout()

        def shutdown(self):
            self.client.shutdown()

    second_source, second_raw = originals[1]
    try:
        send(second_source, second_raw, LostReply)
        raise AssertionError('Lost APPEND reply must remain uncertain')
    except imaplib.IMAP4.abort:
        pass

    with closing(sqlite3.connect(f'file:{journal / "delivery.sqlite"}?mode=ro', uri=True)) as db:
        rows = dict(db.execute('SELECT source_id,delivery_id FROM deliveries'))
    with imap(account) as client:
        second = locate(client, rows[second_source], second_raw, internaldate=placement['internaldate'])
        assert client.create('"Historical review"')[0] == 'OK'
        assert client.select(second['mailbox'])[0] == 'OK'
        assert client.uid('COPY', str(second['uid']), '"Historical review"')[0] == 'OK'
        assert client.uid('STORE', str(second['uid']), '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
        assert client.expunge()[0] == 'OK'
    recovered = reconcile(journal, second_source, account, account=account, connect=lambda: imap(account))
    assert recovered['evidence']['internaldate'] == placement['internaldate']
    assert 'Historical review' in recovered['evidence']['mailbox']

    def no_resend():
        raise AssertionError('Historical replay attempted another APPEND')

    for source, raw in originals:
        assert send(source, raw, no_resend)['placement'] == placement
        with imap(account) as client:
            evidence = locate(client, rows[source], raw, internaldate=placement['internaldate'])
            assert client.select(evidence['mailbox'], readonly=True)[0] == 'OK'
            status, flags = client.uid('FETCH', str(evidence['uid']), '(FLAGS)')
            assert status == 'OK' and flags and all(b'\\Seen' not in row for row in flags)
        with imap(other) as client:
            try:
                locate(client, rows[source], raw)
                raise AssertionError('Historical APPEND crossed account boundary')
            except MessageNotFound:
                pass
    assert attempts == 2
    print('PASS: explicit historical gateway date via journaled APPEND, INBOX/unread '
          'placement, original MIME/HTML/two attachments, account isolation, '
          'moved-folder recovery with date verification, and two APPEND attempts only.')
