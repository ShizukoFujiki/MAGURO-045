#!/usr/bin/env python3
"""Offline inventory of private, consistent legacy-store and inbound-spool backups.

No mail/network operations, input writes, MIME exports or delivery authorization.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from email.errors import MessageError
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from import_eml import ADDRESS, ALLOWED_RECIPIENTS, LIMIT, encoded, parse_eml

ID = re.compile(r'[0-9a-f]{32}\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')
UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
ARCHIVE = re.compile('(' + UUID + r')\.(eml|json|ack\.json|canonical-ack\.json|screen\.json|canonical-screen\.json|poll-cache\.json|canonical-poll-cache\.json|recovery\.json)\Z')
MAX_ENTRIES = 10000
MAX_INPUT = 512 * 1024 * 1024


def checked(info, directory=False):
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Inputs must be private, owned regular files/directories')


@contextmanager
def directory(path, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        checked(os.fstat(fd), directory=True)
        yield fd
    finally:
        os.close(fd)


class Reader:
    def __init__(self):
        self.remaining = MAX_INPUT

    def read(self, fd, name, limit, optional=False):
        try:
            source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            if optional:
                return None
            raise
        with os.fdopen(source, 'rb') as stream:
            info = os.fstat(stream.fileno())
            checked(info)
            if info.st_size > limit:
                raise ValueError('Input file exceeds limit')
            # Read budget exhaustion aborts the entire inventory, not one row.
            if self.remaining < info.st_size + 1:
                raise BudgetExceeded('Inventory input budget exceeded')
            data = stream.read(min(limit + 1, self.remaining + 1))
            if len(data) >= self.remaining:
                raise BudgetExceeded('Inventory input budget exceeded')
            self.remaining -= len(data) + 1
            if len(data) > limit:
                raise ValueError('Input file exceeds limit')
            return data

    def obj(self, fd, name, optional=False):
        raw = self.read(fd, name, 65536, optional)
        if raw is None:
            return None
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('Duplicate JSON key')
                result[key] = value
            return result
        result = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(result, dict):
            raise ValueError('Expected JSON object')
        return result


class BudgetExceeded(RuntimeError):
    pass


def names(fd):
    result = []
    with os.scandir(fd) as entries:
        for entry in entries:
            if len(result) >= MAX_ENTRIES:
                raise BudgetExceeded('Inventory entry budget exceeded')
            result.append(entry.name)
    return sorted(result)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(store, spool, *, reader=None):
    reader = reader if reader is not None else Reader()
    messages, archives, issues = [], [], []
    with directory(store) as source, directory(spool) as archive_dir:
        for name in names(source):
            if name == '.lock':
                reader.read(source, name, 4096)
                continue
            if not ID.fullmatch(name):
                issues.append('unexpected-store-entry')
                continue
            item = {'legacy_id': name, 'classification': 'unresolved', 'reasons': []}
            messages.append(item)
            try:
                with directory(name, source) as message:
                    fields = names(message)
                    if set(fields) - {'metadata', 'body', 'attachment', 'delivery-status'}:
                        raise ValueError('Unexpected message file')
                    meta = reader.obj(message, 'metadata')
                    if (not isinstance(meta.get('from'), str) or not ADDRESS.fullmatch(meta['from'])
                            or not isinstance(meta.get('to'), str) or not ADDRESS.fullmatch(meta['to'])
                            or not ({meta['from'], meta['to']} & ALLOWED_RECIPIENTS)
                            or any(not isinstance(meta.get(k), str) for k in ('subject', 'filename', 'reply_to'))
                            or (meta['reply_to'] and not ID.fullmatch(meta['reply_to']))
                            or ('source_key' in meta and (not isinstance(meta['source_key'], str)
                                                         or not SHA.fullmatch(meta['source_key'])))):
                        raise ValueError('Invalid legacy metadata')
                    body = reader.read(message, 'body', LIMIT)
                    attachment = reader.read(message, 'attachment', LIMIT, optional=True)
                    if bool(meta['filename']) != (attachment is not None):
                        raise ValueError('Attachment metadata mismatch')
                    reader.read(message, 'delivery-status', 4096, optional=True)
                    # Store only digests, not message content, in the working set.
                    item['_meta'] = meta
                    item['_body'] = digest(body)
                    item['_attachment'] = None if attachment is None else digest(attachment)
                    if 'source_key' in meta:
                        item['source_sha256'] = meta['source_key']
            except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
                item['reasons'].append('invalid-or-incomplete-store-record')

        stems = set()
        for name in names(archive_dir):
            if name == '.poll.lock':
                reader.read(archive_dir, name, 4096)
                continue
            match = ARCHIVE.fullmatch(name)
            if match is None:
                issues.append('unexpected-spool-entry')
                continue
            stems.add(match.group(1))
        for stem in sorted(stems):
            item = {'archive_id': stem, 'classification': 'unresolved', 'reasons': []}
            archives.append(item)
            try:
                raw = reader.read(archive_dir, stem + '.eml', 25 * 1024 * 1024)
                item['source_sha256'] = digest(raw)
                meta = reader.obj(archive_dir, stem + '.json')
                key = 'pending/' + stem + '.eml'
                envelope = meta.get('kv_metadata', {})
                if (meta.get('key') != key or meta.get('size') != len(raw)
                        or not isinstance(envelope, dict)
                        or envelope.get('envelopeTo') not in ALLOWED_RECIPIENTS):
                    raise ValueError('Invalid archive metadata')
                item['_recipient'] = envelope['envelopeTo']
                # Sidecars are evidence only; never grant delivery permission.
                reader.obj(archive_dir, stem + '.screen.json', optional=True)
                reader.obj(archive_dir, stem + '.poll-cache.json', optional=True)
                reader.obj(archive_dir, stem + '.canonical-screen.json', optional=True)
                reader.obj(archive_dir, stem + '.canonical-poll-cache.json', optional=True)
                # A recovery forward is not proof of a normal original import.
                reader.obj(archive_dir, stem + '.recovery.json', optional=True)
                canonical_receipt = reader.obj(archive_dir, stem + '.canonical-ack.json', optional=True)
                if canonical_receipt is not None:
                    # This inventory verifies legacy C-store imports only. A
                    # canonical receipt cannot substitute for that evidence.
                    item['reasons'].append('canonical-receipt-requires-backend-review')
                    continue
                receipt = reader.obj(archive_dir, stem + '.ack.json', optional=True)
                if receipt is None:
                    item['classification'] = 'held-or-unacknowledged'
                    continue
                if (receipt.get('version') != 1 or receipt.get('state') != 'imported'
                        or receipt.get('key') != key or receipt.get('source_key') != digest(raw)
                        or receipt.get('recipient') != item['_recipient']
                        or not isinstance(receipt.get('message_id'), str)
                        or not ID.fullmatch(receipt['message_id'])):
                    raise ValueError('Invalid receipt')
                item['_message_id'] = receipt['message_id']
                remainder = raw.replace(b'\r\n', b'')
                if (not raw.endswith(b'\r\n') or b'\r' in remainder or b'\n' in remainder
                        or re.search(rb'(?im)^x-mailbridge-delivery-id[ \t]*:', raw.split(b'\r\n\r\n', 1)[0])):
                    raise ValueError('Original is incompatible with the delivery pilot')
                parsed = parse_eml(raw, item['_recipient'])
                item['_expected'] = {k: parsed[k] for k in ('from', 'to')}
                item['_expected'].update({k: encoded(parsed[k]) for k in ('subject', 'filename')})
                item['_body'] = digest(parsed['body'])
                item['_attachment'] = None if parsed['attachment'] is None else digest(parsed['attachment'])
            except (OSError, ValueError, TypeError, KeyError, UnicodeError, IndexError,
                    MessageError, RecursionError):
                item['reasons'].append('invalid-or-incomplete-archive-evidence')

    by_id = {item['legacy_id']: item for item in messages}
    receipts, originals = defaultdict(list), defaultdict(list)
    for item in archives:
        if '_message_id' in item:
            receipts[item['_message_id']].append(item)
        if '_recipient' in item:
            originals[(item['source_sha256'], item['_recipient'])].append(item)
    source_records = defaultdict(list)
    for item in messages:
        if '_meta' in item and item.get('source_sha256'):
            source_records[(item['source_sha256'], item['_meta']['to'])].append(item)
    for mid, group in receipts.items():
        if mid not in by_id:
            for item in group:
                item['reasons'].append('receipt-target-missing')
    for item in messages:
        group = receipts[item['legacy_id']]
        meta = item.get('_meta')
        if meta is None or item['reasons']:
            continue
        if meta['reply_to'] and meta['reply_to'] not in by_id:
            item['reasons'].append('reply-target-missing')
        if not group:
            if 'source_key' in meta:
                item['reasons'].append('archive-receipt-missing')
            elif not item['reasons']:
                item['classification'] = 'local-or-unlinked-legacy'
            continue
        if len(group) != 1:
            item['reasons'].append('multiple-archive-receipts')
            for archive in group:
                archive['reasons'].append('multiple-archive-receipts')
            continue
        archive = group[0]
        identity = (archive.get('source_sha256'), archive.get('_recipient'))
        if len(originals[identity]) != 1 or len(source_records[identity]) > 1:
            item['reasons'].append('duplicate-source-recipient')
        if (archive['reasons'] or any(meta.get(k) != v for k, v in archive.get('_expected', {}).items())
                or '_expected' not in archive or item['_body'] != archive.get('_body')
                or item['_attachment'] != archive.get('_attachment')
                or meta.get('source_key', archive.get('source_sha256')) != archive.get('source_sha256')):
            item['reasons'].append('archive-store-mismatch')
        if item['reasons']:
            archive['reasons'].append('legacy-record-unresolved')
        else:
            item['classification'] = 'archive-verified'
            item['source_sha256'] = archive['source_sha256']
            archive['classification'] = 'linked-verified'
            archive['legacy_id'] = item['legacy_id']
    for item in messages + archives:
        for key in list(item):
            if key.startswith('_'):
                del item[key]
        if item['reasons']:
            item['classification'] = 'unresolved'
    return {'version': 1, 'delivery_authorized': False, 'issues': issues,
            'counts': {'messages': dict(Counter(i['classification'] for i in messages)),
                       'archives': dict(Counter(i['classification'] for i in archives))},
            'messages': messages, 'archives': archives}


def write_report(path, report):
    path = Path(path)
    with directory(path.parent) as parent:
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(fd, 'w') as output:
            json.dump(report, output, sort_keys=True, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.fsync(parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', type=Path, required=True, help='Consistent private legacy-store backup')
    parser.add_argument('--spool', type=Path, required=True, help='Matching private archive-spool backup')
    parser.add_argument('--output', type=Path, required=True, help='New private JSON report; never overwritten')
    args = parser.parse_args()
    try:
        roots = [args.store.resolve(), args.spool.resolve()]
        output = args.output.resolve()
        if (any(output == root or root in output.parents for root in roots)
                or roots[0] == roots[1] or any(roots[i] in roots[1-i].parents for i in (0, 1))):
            raise ValueError('Use disjoint backup inputs and an output outside both')
        report = inventory(args.store, args.spool)
        write_report(args.output, report)
        print(json.dumps({'counts': report['counts'], 'issues': len(report['issues']),
                          'delivery_authorized': False}, sort_keys=True))
        return 2 if report['issues'] or any(i['classification'] == 'unresolved'
                                          for i in report['messages'] + report['archives']) else 0
    except (OSError, ValueError, TypeError, KeyError, BudgetExceeded):
        print('Inventory failed; verify private backup inputs, size limits and a new output path.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
