#!/usr/bin/env python3
"""Read local inbound status without fetching, importing, or opening attachments."""
import argparse
from collections import Counter
from email import policy
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import sys

from ack_inbound import private_bytes
from fetch_inbound import DEFAULT_SPOOL, KEY, MAX_RAW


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
    for suffix, status in [('.ack.json', 'imported'), ('.manual-import.json', 'manual-import'),
                           ('.screen.json', 'held')]:
        sidecar = path.with_suffix(suffix)
        if not sidecar.exists():
            continue
        record = json.loads(private_bytes(sidecar, 65536))
        if record.get('source_key') != digest:
            row.update(status='review', reason='status-source-mismatch')
        elif status == 'held':
            reason = record.get('reason', 'unknown')
            row.update(status='waiting' if reason == 'eligible' else 'held', reason=reason)
        else:
            row.update(status=status, reason='recorded-import', message_id=record.get('message_id'))
        break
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


def safe_summary(spool, mailbox=None):
    """Return statuses/reasons only; omit sender, recipient and subject data."""
    rows = report(spool, mailbox)
    counts = Counter(row['status'] for row in rows)
    reasons = Counter(f"{row['status']}:{row['reason']}" for row in rows)
    pending = [{'archive': row['archive'], 'status': row['status'],
                'reason': row['reason'], 'received_at': row.get('received_at', '')}
               for row in rows if row['status'] in ('waiting', 'error', 'review')]
    return {'counts': dict(sorted(counts.items())),
            'reasons': dict(sorted(reasons.items())),
            'pending': pending}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spool', type=Path, default=DEFAULT_SPOOL)
    parser.add_argument('--mailbox')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--summary', action='store_true',
                        help='Show counts and archive status only, omitting email headers')
    args = parser.parse_args()
    if not args.spool.is_dir():
        parser.error('Review spool does not exist')
    if args.summary:
        print(json.dumps(safe_summary(args.spool, args.mailbox), ensure_ascii=True, indent=2))
        return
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
