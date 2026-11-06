"""Read-only IMAP evidence for an uncertain isolated delivery; never resend mail."""
from email import policy
from email.parser import BytesParser
import fcntl
import hashlib
import imaplib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from mailbox_delivery import (DELIVERY_HEADER, MAX_RAW, ReconciliationRequired,
                              private_file, sync_directory, wire_message)
from mailbox_placement import internaldate_epoch, placement_json

MAX_FOLDERS = 100
MAX_CANDIDATES = 20


class MessageNotFound(ReconciliationRequired):
    """No copy is visible; this is not proof that sending is safe."""


LIST_ROW = re.compile(rb'\(([^)]*)\) (?:NIL|"(?:[^"\\\r\n]|\\.)*") '
                      rb'("(?:[^"\\\r\n]|\\.)*"|[^\x00-\x20(){}%*"\\]+)\Z')


def checked(status, data):
    if status != 'OK':
        raise ReconciliationRequired('Mailbox evidence query failed; no delivery state changed')
    return data


def locate(client, delivery_id, raw, *, include_message=False, internaldate=None):
    """Search selectable folders using read-only commands and exact MIME checks."""
    rows = checked(*client.list())
    if not isinstance(rows, list) or not rows or len(rows) > MAX_FOLDERS:
        raise ReconciliationRequired('Unsupported or oversized folder listing')
    matches = []
    candidates = 0
    for row in rows:
        match = (LIST_ROW.fullmatch(row) if isinstance(row, bytes)
                 and b'\r' not in row and b'\n' not in row else None)
        if match is None:
            raise ReconciliationRequired('Unsupported folder listing; manual review required')
        flags, folder = match.groups()
        if b'\\noselect' in flags.lower().split():
            continue
        checked(*client.select(folder, readonly=True))
        _, validity = client.response('UIDVALIDITY')
        if (not validity or len(validity) != 1 or not isinstance(validity[0], bytes)
                or not validity[0].isdigit() or not 0 < int(validity[0]) <= 0xffffffff):
            raise ReconciliationRequired('Missing or invalid mailbox UIDVALIDITY')
        result = checked(*client.uid('SEARCH', None, 'HEADER', DELIVERY_HEADER, delivery_id))
        if len(result) != 1 or not isinstance(result[0], bytes):
            raise ReconciliationRequired('Invalid mailbox search response')
        uids = result[0].split()
        candidates += len(uids)
        if candidates > MAX_CANDIDATES:
            raise ReconciliationRequired('Too many delivery candidates; manual review required')
        for uid in uids:
            if not uid.isdigit() or not 0 < int(uid) <= 0xffffffff:
                raise ReconciliationRequired('Invalid message UID')
            # Limit the requested body even when a forged marker matches a
            # large message. Oversized/truncated evidence cannot be confirmed.
            bound = len(raw) + 65537
            date_field = 'INTERNALDATE ' if internaldate is not None else ''
            data = checked(*client.uid('FETCH', uid, f'(UID {date_field}BODY.PEEK[]<0.{bound}>)'))
            parts = [entry for entry in data if isinstance(entry, tuple) and len(entry) == 2]
            if len(parts) != 1 or not all(isinstance(part, bytes) for part in parts[0]):
                raise ReconciliationRequired('Incomplete mailbox message evidence')
            description, message = parts[0]
            returned_uids = re.findall(rb'\bUID\s+(\d+)\b', description)
            if returned_uids != [uid] or len(message) > MAX_RAW + 65536:
                raise ReconciliationRequired('Unexpected UID or oversized mailbox evidence')
            header = BytesParser(policy=policy.default).parsebytes(message, headersonly=True)
            values = [str(value).strip() for value in header.get_all(DELIVERY_HEADER, [])]
            if values != [delivery_id] or not message.endswith(wire_message(raw, delivery_id)):
                raise ReconciliationRequired('Delivery marker or original MIME does not match')
            evidence = {'mailbox': folder.decode('ascii'),
                        'uidvalidity': int(validity[0]), 'uid': int(uid)}
            if internaldate is not None:
                try:
                    actual = internaldate_epoch(description)
                except (ValueError, OverflowError):
                    raise ReconciliationRequired('Missing/invalid historical date evidence') from None
                if actual != internaldate:
                    raise ReconciliationRequired('Historical date does not match; no resend permitted')
                evidence['internaldate'] = actual
            if include_message:
                evidence['raw'] = message
            matches.append(evidence)
            if len(matches) > 1:
                raise ReconciliationRequired('Multiple copies match; manual review required')
    if len(matches) != 1:
        raise MessageNotFound('No confirmed copy found; automatic resend remains blocked')
    return matches[0]


def reconcile(directory, source_id, recipient, *, account, connect):
    """Confirm an attempted delivery using a trusted account-bound IMAP factory.

    `connect` must return an already authenticated, certificate-verified session
    for `account`. This parameter is a caller assertion, not IMAP authorization.
    No SMTP/LMTP method is called. Missing/deleted/ambiguous mail is left uncertain.
    """
    if account != recipient:
        raise ValueError('Reconciliation account must match the journal recipient')
    directory = Path(directory)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Journal directory must be private and owned by this user')
    lock = private_file(directory / 'delivery.lock', create=False)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        fd = private_file(directory / 'delivery.sqlite', create=False)
        os.close(fd)
        db = sqlite3.connect(directory / 'delivery.sqlite')
        try:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA synchronous=EXTRA')
            columns = {row[1] for row in db.execute('PRAGMA table_info(deliveries)')}
            if 'delivery_id' not in columns:
                raise ReconciliationRequired('Legacy journal has no delivery marker; manual review required')
            row = db.execute('SELECT digest,raw,state,delivery_id FROM deliveries '
                             'WHERE source_id=? AND recipient=?', (source_id, recipient)).fetchone()
            if not row or row[2] != 'attempted' or not row[3]:
                raise ReconciliationRequired('A marked attempted delivery is required')
            digest, raw, _, delivery_id = row
            placement = None
            if {'delivery_method', 'placement'} <= columns:
                method, saved = db.execute('SELECT delivery_method,placement FROM deliveries '
                                           'WHERE source_id=? AND recipient=?', (source_id, recipient)).fetchone()
                if method == 'imap-append':
                    placement = json.loads(saved)
                    if placement_json(placement) != saved:
                        raise ValueError('Invalid historical placement evidence')
                elif method != 'lmtp' or saved is not None:
                    raise ValueError('Invalid delivery method evidence')
            elif {'delivery_method', 'placement'} & columns:
                raise ValueError('Incomplete delivery method evidence')
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('Journal original does not match its saved digest')
            wire_message(raw, delivery_id)  # Validate saved token before IMAP query.
            sync_directory(directory.parent)
            sync_directory(directory)
            client = connect()
            try:
                evidence = locate(client, delivery_id, raw,
                                  internaldate=None if placement is None else placement['internaldate'])
            finally:
                try:
                    client.logout()
                except (OSError, imaplib.IMAP4.error):
                    try:
                        client.shutdown()
                    except (OSError, imaplib.IMAP4.error):
                        pass
            db.execute('''CREATE TABLE IF NOT EXISTS delivery_evidence (
                source_id TEXT NOT NULL, recipient TEXT NOT NULL,
                delivery_id TEXT NOT NULL, mailbox TEXT NOT NULL,
                uidvalidity INTEGER NOT NULL, uid INTEGER NOT NULL,
                PRIMARY KEY (source_id,recipient))''')
            db.execute('INSERT INTO delivery_evidence VALUES (?,?,?,?,?,?)',
                       (source_id, recipient, delivery_id, evidence['mailbox'],
                        evidence['uidvalidity'], evidence['uid']))
            db.execute("UPDATE deliveries SET state='delivered' WHERE source_id=? AND recipient=?",
                       (source_id, recipient))
            db.commit()
            result = {'source_id': source_id, 'recipient': recipient, 'sha256': digest,
                      'state': 'delivered', 'evidence': evidence}
            if placement is not None:
                result['placement'] = placement
            return result
        finally:
            db.close()
    finally:
        os.close(lock)
