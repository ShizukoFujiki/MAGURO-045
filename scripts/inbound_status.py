#!/usr/bin/env python3
"""Read local inbound status without fetching, importing, or opening attachments."""
import argparse
from collections import Counter
from email import policy
from email.parser import BytesParser
import hashlib
import json
import re
from pathlib import Path
import sys

from ack_inbound import private_bytes
from fetch_inbound import DEFAULT_SPOOL, KEY, MAX_RAW, decode_receipt
from import_eml import IMPORT_HOLDS


def inspect_message(path):
    raw = private_bytes(path, MAX_RAW)
    digest = hashlib.sha256(raw).hexdigest()
    message = BytesParser(policy=policy.default).parsebytes(raw)
    metadata_path = path.with_suffix('.json')
    metadata = json.loads(private_bytes(metadata_path, 65536)) if metadata_path.exists() else {}
    envelope = metadata.get('kv_metadata', {})
    row = {'archive': path.stem, 'received_at': envelope.get('receivedAt', ''),
           'from': envelope.get('envelopeFrom', str(message.get('From', ''))),
           'to': envelope.get('envelopeTo', str(message.get('To', ''))),
           'subject': str(message.get('Subject', '')), 'status': 'waiting',
           'reason': 'not-screened', 'message_id': None}
    if path.with_suffix('.ack.json').exists() and path.with_suffix('.canonical-ack.json').exists():
        row.update(status='review', reason='multiple-backend-receipts')
        return row
    for suffix, status in [('.ack.json', 'imported'), ('.canonical-ack.json', 'canonical-receipt-recorded'),
                           ('.manual-import.json', 'manual-import'),
                           ('.canonical-screen.json', 'held'),
                           ('.screen.json', 'held')]:
        sidecar = path.with_suffix(suffix)
        if not sidecar.exists():
            continue
        value = private_bytes(sidecar, 65536)
        if status == 'canonical-receipt-recorded':
            try:
                record = decode_receipt(value, 'pending/' + path.name, backend='canonical', accounts={row['to']})
            except ValueError:
                row.update(status='review', reason='canonical-receipt-invalid-or-mismatched')
                return row
        else:
            record = json.loads(value)
        if record.get('source_key') != digest:
            row.update(status='review', reason='status-source-mismatch')
        elif status == 'canonical-receipt-recorded':
            row.update(status=status, reason='recorded-canonical-delivery', backend='dovecot',
                       delivery_id=record['delivery_id'])
        elif status == 'held':
            reason = record.get('reason', 'unknown')
            row.update(status='waiting' if reason == 'eligible' else 'held', reason=reason)
            if suffix == '.canonical-screen.json':
                row['screening_backend'] = 'dovecot'
        else:
            row.update(status=status, reason='recorded-import', message_id=record.get('message_id'))
        break
    if row['status'] == 'held' and row['reason'] in IMPORT_HOLDS:
        row['reason_detail'] = IMPORT_HOLDS[row['reason']]
        row['hold_category'] = ('importer-validation' if row['reason'] in (
            'recipient-not-configured', 'invalid-message-sender') else 'importer-limitation')
    recovery = path.with_suffix('.recovery.json')
    if recovery.exists() and row['status'] in ('held', 'waiting'):
        record = json.loads(private_bytes(recovery, 65536))
        mid = record.get('message_id')
        if (type(record.get('version')) is not int or record.get('version') != 1
                or record.get('source_key') != digest
                or record.get('recipient') != row['to']
                or record.get('state') != 'forwarded-original'
                or not isinstance(mid, str) or not re.fullmatch(r'[0-9a-f]{32}', mid)):
            row.update(status='review', reason='recovery-record-invalid-or-mismatched')
        else:
            row.update(status='recovery-forward-recorded', original_status=row['status'],
                       recovery_message_id=mid)
    return row


def report(spool, mailbox=None):
    rows = []
    for path in spool.glob('*.eml'):
        if not KEY.fullmatch('pending/' + path.name):
            continue
        try:
            row = inspect_message(path)
        except (OSError, ValueError, TypeError, AttributeError):
            row = {'archive': path.stem, 'status': 'error', 'reason': 'unreadable-status'}
        if mailbox is None or row.get('to', '').lower() == mailbox.lower() or row['status'] == 'error':
            rows.append(row)
    return sorted(rows, key=lambda row: row.get('received_at', ''), reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spool', type=Path, default=DEFAULT_SPOOL)
    parser.add_argument('--mailbox')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    if not args.spool.is_dir():
        parser.error('Review spool does not exist')
    rows = report(args.spool, args.mailbox)
    if args.json:
        print(json.dumps(rows, ensure_ascii=True, indent=2))
    else:
        print('Local archive status (last recorded results; no remote refresh):')
        for row in rows:
            # JSON escaping prevents email headers from controlling the terminal.
            print(json.dumps(row, ensure_ascii=True))
        print('Counts: ' + json.dumps(dict(Counter(row['status'] for row in rows)), sort_keys=True))
    if any(row['status'] == 'error' for row in rows):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
