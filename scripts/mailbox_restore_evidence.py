"""Read-only per-receipt canonical restore evidence. Never authorizes replay.

Caller supplies trusted archive bytes/envelope/receipt and account-bound TLS IMAP.
This is not complete-backup certification or a whole-mailbox inventory.
"""
from contextlib import closing
import hashlib
import imaplib
import json
import os
from pathlib import Path
import sqlite3

from fetch_inbound import decode_receipt
from mailbox_delivery import MAX_RAW, ReconciliationRequired
from mailbox_inventory import directory, checked
from mailbox_reconcile import locate, MessageNotFound


def inspect(journal, receipt, raw, envelope, *, accounts, imap=None):
    if not isinstance(receipt, dict) or not isinstance(receipt.get('key'), str):
        raise ValueError('Exact canonical receipt required')
    receipt = decode_receipt(json.dumps(receipt).encode(), receipt['key'],
                             backend='canonical', accounts=accounts)
    if (not isinstance(raw, bytes) or not raw or len(raw) > MAX_RAW
            or hashlib.sha256(raw).hexdigest() != receipt['source_key']
            or not isinstance(envelope, dict) or envelope.get('envelopeTo') != receipt['recipient']
            or not isinstance(envelope.get('envelopeFrom'), str)):
        raise ValueError('Archive bytes or envelope differ from receipt')
    result = {'kind': 'canonical-restore-evidence', 'key': receipt['key'],
              'recipient': receipt['recipient'], 'source_id': receipt['source_id'],
              'journal_evidence': 'missing', 'mailbox_evidence': 'not-checked',
              'verdict': 'review-required', 'delivery_authorized': False}
    journal = Path(journal)
    try:
        with directory(journal) as parent:
            database = journal / 'delivery.sqlite'
            fd = os.open('delivery.sqlite', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                checked(os.fstat(fd))
            finally:
                os.close(fd)
            with closing(sqlite3.connect(database.absolute().as_uri() + '?mode=ro', uri=True)) as db:
                db.execute('BEGIN')
                rows = db.execute('SELECT sender,digest,length(raw),state,delivery_id,delivery_method,placement '
                                  'FROM deliveries WHERE source_id=? AND recipient=? LIMIT 2',
                                  (receipt['source_id'], receipt['recipient'])).fetchall()
                if rows:
                    row = rows[0]
                    expected = (envelope['envelopeFrom'], receipt['source_key'], len(raw))
                    if (len(rows) != 1 or row[:3] != expected or row[4] != receipt['delivery_id']
                            or row[5:] != ('lmtp', None)):
                        result['journal_evidence'] = 'conflict'
                    else:
                        stored = db.execute('SELECT raw FROM deliveries WHERE source_id=? AND recipient=?',
                                            (receipt['source_id'], receipt['recipient'])).fetchone()[0]
                        result['journal_evidence'] = ('conflict' if stored != raw else
                            'matched' if row[3] == 'delivered' else 'uncertain')
    except FileNotFoundError:
        pass
    except (OSError, ValueError, sqlite3.Error):
        result['journal_evidence'] = 'unreadable'
    if imap is not None:
        try:
            with imap(receipt['recipient']) as client:
                locate(client, receipt['delivery_id'], raw)
            result['mailbox_evidence'] = 'matched'
        except MessageNotFound:
            result['mailbox_evidence'] = 'missing'
        except (OSError, ValueError, RuntimeError, ReconciliationRequired, imaplib.IMAP4.error):
            result['mailbox_evidence'] = 'unavailable-or-ambiguous'
    if result['journal_evidence'] == result['mailbox_evidence'] == 'matched':
        result['verdict'] = 'verified'
    return result
