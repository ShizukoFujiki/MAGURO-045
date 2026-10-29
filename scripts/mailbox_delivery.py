"""Isolated raw-MIME LMTP/IMAP-APPEND delivery with a durable attempt journal.

Not wired into live polling, submission, or the C API. `connect` supplies trusted
local LMTP, or account-bound verified IMAP for explicit historical placement.
Uncertain attempts require operator reconciliation;
they are never automatically resent. Each source/recipient pair binds one original.
"""
import fcntl
import hashlib
import imaplib
import json
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import stat
import uuid

from mailbox_placement import append_date, placement_json

MAX_RAW = 25 * 1024 * 1024
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\Z")
DELIVERY_HEADER = 'X-Mailbridge-Delivery-ID'


class ReconciliationRequired(RuntimeError):
    """The previous attempt may have reached the mailbox; do not resend."""


def private_file(path, *, create=True):
    fd = os.open(path, os.O_RDWR | (os.O_CREAT if create else 0) | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise ValueError('Journal files must be private regular files owned by this user')
    return fd


def deliver(directory, source_id, sender, recipient, raw, *, connect,
            placement=None, account=None):
    """Return a durable delivered receipt, or refuse an uncertain/rejected retry.

    A fresh connection is supplied only after an attempt has been journaled.
    Even connection failures are conservatively considered uncertain. A known
    LMTP 4xx refusal allows retry; a 5xx refusal remains rejected. A delivered retry
    uses its saved receipt without contacting the mail server again.

    With placement, connect must return a certificate-verified, authenticated
    IMAP session for account == recipient. This is a caller assertion, not an
    authentication mechanism. APPEND errors remain uncertain; no automatic retry.
    """
    method = 'imap-append' if placement is not None else 'lmtp'
    saved_placement = None if placement is None else placement_json(placement)
    placement = None if saved_placement is None else json.loads(saved_placement)
    if method == 'imap-append' and account != recipient:
        raise ValueError('Historical append account must match the recipient')
    if not isinstance(source_id, str) or not source_id or len(source_id) > 512 or '\0' in source_id:
        raise ValueError('A nonempty bounded stable source ID is required')
    if not ADDRESS.fullmatch(recipient) or (sender and not ADDRESS.fullmatch(sender)):
        raise ValueError('Use ASCII envelope addresses without control characters')
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_RAW:
        raise ValueError('Original MIME must be nonempty bytes within 25 MiB')
    # smtplib preserves bytes except dot-stuffing and a missing final CRLF.
    # Require canonical SMTP input so the mailbox receives the original MIME.
    remainder = raw.replace(b'\r\n', b'')
    if not raw.endswith(b'\r\n') or b'\n' in remainder or b'\r' in remainder:
        raise ValueError('Original SMTP MIME must use CRLF and end with CRLF')
    if re.search(rb'(?im)^x-mailbridge-delivery-id[ \t]*:', raw.split(b'\r\n\r\n', 1)[0]):
        raise ValueError('Original MIME contains a reserved delivery header')
    digest = hashlib.sha256(raw).hexdigest()
    directory = Path(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Journal directory must be private and owned by this user')
    # Persist the journal directory's own entry. Do this even when it already
    # exists: another attempt may have created it and failed before this fsync.
    sync_directory(directory.parent)
    lock = private_file(directory / 'delivery.lock')
    try:
        # Serialize journal decisions and network attempts across processes.
        fcntl.flock(lock, fcntl.LOCK_EX)
        db_path = directory / 'delivery.sqlite'
        fd = private_file(db_path)
        os.close(fd)
        db = sqlite3.connect(db_path)
        try:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA synchronous=EXTRA')
            db.execute('''CREATE TABLE IF NOT EXISTS deliveries (
                source_id TEXT NOT NULL, recipient TEXT NOT NULL,
                sender TEXT NOT NULL, digest TEXT NOT NULL, raw BLOB NOT NULL,
                state TEXT NOT NULL, PRIMARY KEY (source_id, recipient))''')
            columns = {row[1] for row in db.execute('PRAGMA table_info(deliveries)')}
            for name, definition in (('delivery_id', 'TEXT'),
                                     ('delivery_method', "TEXT NOT NULL DEFAULT 'lmtp'"),
                                     ('placement', 'TEXT')):
                if name not in columns:
                    db.execute(f'ALTER TABLE deliveries ADD COLUMN {name} {definition}')
            db.commit()
            existing = db.execute('SELECT sender,digest,raw,state,delivery_id,delivery_method,placement FROM deliveries '
                                  'WHERE source_id=? AND recipient=?', (source_id, recipient)).fetchone()
            receipt = {'source_id': source_id, 'recipient': recipient, 'sha256': digest, 'state': 'delivered'}
            if placement is not None:
                receipt['placement'] = dict(placement)
            if existing:
                if existing[:3] != (sender, digest, raw) or existing[5:] != (method, saved_placement):
                    raise ValueError('Source ID conflicts with preserved original, envelope or placement')
                if existing[3] == 'delivered':
                    return receipt
                if existing[3] != 'ready':
                    raise ReconciliationRequired('Prior delivery is ' + existing[3] + '; no retry sent')
                delivery_id = existing[4] or uuid.uuid4().hex
                db.execute('UPDATE deliveries SET delivery_id=? WHERE source_id=? AND recipient=?',
                           (delivery_id, source_id, recipient))
                db.commit()
            else:
                delivery_id = uuid.uuid4().hex
                db.execute('INSERT INTO deliveries '
                           '(source_id,recipient,sender,digest,raw,state,delivery_id,delivery_method,placement) '
                           'VALUES (?,?,?,?,?,?,?,?,?)',
                           (source_id, recipient, sender, digest, raw, 'ready', delivery_id, method, saved_placement))
                db.commit()

            # Also cover a ready row left behind by an earlier directory-sync
            # failure; retry must persist the database entry before connecting.
            sync_directory(directory)

            def state(value):
                db.execute('UPDATE deliveries SET state=? WHERE source_id=? AND recipient=?',
                           (value, source_id, recipient))
                db.commit()

            state('attempted')
            client = None
            try:
                client = connect()
                if method == 'lmtp':
                    refused = client.sendmail(sender, [recipient], wire_message(raw, delivery_id))
                    if refused:
                        raise smtplib.SMTPRecipientsRefused(refused)
                else:
                    status, _ = client.append(placement['folder'], None,
                                              append_date(placement['internaldate']), wire_message(raw, delivery_id))
                    if status != 'OK':
                        raise ReconciliationRequired('APPEND did not confirm acceptance; no automatic retry')
                    # The locator shares this module's wire-format helpers, so
                    # import after initialization. APPEND acceptance alone does
                    # not prove the server honored the date or preserved MIME.
                    from mailbox_reconcile import locate
                    locate(client, delivery_id, raw, internaldate=placement['internaldate'])
            except smtplib.SMTPRecipientsRefused as error:
                codes = [entry[0] for entry in error.recipients.values()]
                if method == 'lmtp' and codes and all(400 <= code < 600 for code in codes):
                    state('rejected' if any(code >= 500 for code in codes) else 'ready')
                raise
            except (smtplib.SMTPDataError, smtplib.SMTPSenderRefused) as error:
                if method == 'lmtp' and 400 <= error.smtp_code < 600:
                    state('rejected' if error.smtp_code >= 500 else 'ready')
                raise
            else:
                # Persist success before QUIT: a disconnect on QUIT must not
                # turn successful mailbox delivery into a retry.
                state('delivered')
                return receipt
            finally:
                if client is not None:
                    if method == 'lmtp':
                        client.close()
                    else:
                        try:
                            client.logout()
                        except (OSError, imaplib.IMAP4.error):
                            try:
                                client.shutdown()
                            except (OSError, imaplib.IMAP4.error):
                                pass
        finally:
            db.close()
    finally:
        os.close(lock)


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def wire_message(raw, delivery_id):
    """Add a journal-generated trace header without changing original MIME bytes."""
    if not isinstance(delivery_id, str) or not re.fullmatch(r'[0-9a-f]{32}', delivery_id):
        raise ValueError('Delivery ID must be a journal-generated token')
    return (DELIVERY_HEADER + ': ' + delivery_id + '\r\n').encode('ascii') + raw
