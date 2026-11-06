#!/usr/bin/env python3
"""Offline archive-backed migration candidates; never deliver or authorize mail."""
import argparse
import hashlib
import json
from pathlib import Path
import os
import stat
import sys

from import_eml import ADDRESS, ALLOWED_RECIPIENTS
from mailbox_delivery import ADDRESS as ENVELOPE_ADDRESS, MAX_RAW
from mailbox_inventory import (BudgetExceeded, Reader, directory, inventory,
                               names, write_report)

MAX_SNAPSHOT_ENTRIES = 50000
MAX_MANIFEST = 32 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def account_mapping(value):
    if not isinstance(value, dict) or set(value) != {'accounts'}:
        raise ValueError('Expected an explicit accounts mapping')
    accounts = value['accounts']
    if (not isinstance(accounts, dict) or not accounts
            or any(source not in ALLOWED_RECIPIENTS or not isinstance(target, str)
                   or not ADDRESS.fullmatch(target) for source, target in accounts.items())
            or len(set(accounts.values())) != len(accounts)):
        raise ValueError('Use supported source accounts and distinct exact target addresses')
    return dict(sorted(accounts.items()))


def private_object(path, reader, limit=65536):
    path = Path(path)
    with directory(path.parent) as parent:
        if limit == 65536:
            return reader.obj(parent, path.name)
        raw = reader.read(parent, path.name, limit)
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError('Duplicate JSON property')
            obj[key] = value
        return obj
    value = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def fingerprint(store, spool, reader):
    """Bounded, descriptor-relative read of all private backup input files."""
    result = hashlib.sha256()
    count = 0

    def walk(fd, label, depth):
        nonlocal count
        for name in names(fd):
            count += 1
            if count > MAX_SNAPSHOT_ENTRIES:
                raise BudgetExceeded('Snapshot entry budget exceeded')
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            kind = 'directory' if stat.S_ISDIR(info.st_mode) else 'file'
            result.update(canonical([label, name, kind, info.st_mode & 0o777]))
            if kind == 'directory':
                if depth == 0:
                    raise ValueError('Unexpected nested backup directory')
                with directory(name, fd) as child:
                    walk(child, label + '/' + name, depth - 1)
            else:
                raw = reader.read(fd, name, MAX_RAW)
                result.update(canonical([len(raw), hashlib.sha256(raw).hexdigest()]))
    for label, root, depth in (('store', store, 1), ('spool', spool, 0)):
        with directory(root) as fd:
            walk(fd, label, depth)
    return result.hexdigest()


def disjoint_inputs(store, spool, other_paths=()):
    roots = [Path(store).resolve(), Path(spool).resolve()]
    if (roots[0] == roots[1] or any(roots[i] in roots[1-i].parents for i in (0, 1))
            or any(Path(p).resolve() == root or root in Path(p).resolve().parents
                   for root in roots for p in other_paths)):
        raise ValueError('Use disjoint backups and separate mapping/report files')


def candidate(store, spool, accounts, *, reader=None):
    """Recompute provenance from backups; a saved inventory grants no permission."""
    accounts = account_mapping({'accounts': accounts})
    disjoint_inputs(store, spool)
    reader = reader if reader is not None else Reader()
    before = fingerprint(store, spool, reader)
    report = inventory(store, spool, reader=reader)
    if report['issues']:
        raise ValueError('Unexpected backup entries require review before planning')
    entries, excluded_messages = [], []
    linked = {a['legacy_id']: a for a in report['archives']
              if a['classification'] == 'linked-verified'}
    with directory(store) as store_fd, directory(spool) as spool_fd:
        for item in report['messages']:
            reason = None
            if item['classification'] != 'archive-verified':
                reason = item['classification']
            else:
                archive = linked[item['legacy_id']]
                meta = reader.obj(spool_fd, archive['archive_id'] + '.json')
                envelope = meta['kv_metadata']
                recipient = envelope['envelopeTo']
                sender = envelope.get('envelopeFrom')
                with directory(item['legacy_id'], store_fd) as message_fd:
                    legacy = reader.obj(message_fd, 'metadata')
                created = legacy.get('created')
                if recipient not in accounts:
                    reason = 'account-not-selected'
                elif (not isinstance(sender, str) or len(sender) > 254
                      or (sender and not ENVELOPE_ADDRESS.fullmatch(sender))):
                    reason = 'envelope-sender-unavailable-or-invalid'
                elif type(created) is not int or not 0 <= created <= 2**63 - 1:
                    reason = 'legacy-created-time-unavailable-or-invalid'
                else:
                    raw = reader.read(spool_fd, archive['archive_id'] + '.eml', MAX_RAW)
                    sha = hashlib.sha256(raw).hexdigest()
                    if sha != archive['source_sha256'] or sha != item['source_sha256']:
                        raise ValueError('Original changed during manifest creation')
                    entries.append({'legacy_id': item['legacy_id'],
                                    'archive_id': archive['archive_id'],
                                    'source_id': 'archive-sha256:' + sha,
                                    'source_sha256': sha,
                                    'envelope_sender': sender,
                                    'legacy_recipient': recipient,
                                    'recipient': accounts[recipient],
                                    'legacy_created': created})
            if reason:
                excluded_messages.append({**item, 'reasons': sorted(set(item['reasons'] + [reason]))})
    selected = {entry['archive_id'] for entry in entries}
    excluded_archives = []
    for item in report['archives']:
        if item['archive_id'] not in selected:
            reason = ('legacy-record-excluded' if item['classification'] == 'linked-verified'
                      else item['classification'])
            excluded_archives.append({**item, 'reasons': sorted(set(item['reasons'] + [reason]))})
    if (len({(e['source_id'], e['recipient']) for e in entries}) != len(entries)
            or len(entries) + len(excluded_messages) != len(report['messages'])
            or len(entries) + len(excluded_archives) != len(report['archives'])):
        raise ValueError('Manifest identity or input accounting differs')
    after = fingerprint(store, spool, reader)
    if before != after:
        raise ValueError('Backup inputs changed during manifest creation')
    result = {'version': 1, 'kind': 'archive-backed-migration-candidate',
              'delivery_authorized': False, 'snapshot_sha256': before,
              'account_mapping_sha256': digest(accounts),
              'placement_policy': {'folder': 'requires-review', 'internaldate': 'requires-review'},
              'inventory_counts': report['counts'], 'entries': entries,
              'excluded_messages': excluded_messages, 'excluded_archives': excluded_archives}
    return {**result, 'manifest_sha256': digest(result)}


def verify(saved, expected):
    # Compare the complete recomputed candidate, not just a user-editable digest.
    if canonical(saved) != canonical(expected):
        raise ValueError('Manifest differs from its backups or explicit mapping')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', type=Path, required=True, help='Consistent private store backup')
    parser.add_argument('--spool', type=Path, required=True, help='Matching private archive backup')
    parser.add_argument('--mapping', type=Path, required=True, help='Private explicit accounts mapping')
    outputs = parser.add_mutually_exclusive_group(required=True)
    outputs.add_argument('--output', type=Path, help='New private candidate file; never overwritten')
    outputs.add_argument('--verify', type=Path, help='Recompute and compare a saved candidate; no writes')
    args = parser.parse_args()
    try:
        output = args.output if args.output is not None else args.verify
        disjoint_inputs(args.store, args.spool, (args.mapping, output))
        if args.mapping.resolve() == output.resolve():
            raise ValueError('Mapping and manifest files must be separate')
        reader = Reader()
        mapping = account_mapping(private_object(args.mapping, reader))
        expected = candidate(args.store, args.spool, mapping, reader=reader)
        if args.verify is not None:
            verify(private_object(args.verify, reader, MAX_MANIFEST), expected)
        else:
            if len((json.dumps(expected, sort_keys=True, indent=2) + '\n').encode()) > MAX_MANIFEST:
                raise ValueError('Manifest exceeds the report limit')
            write_report(args.output, expected)
        print(json.dumps({'manifest_sha256': expected['manifest_sha256'],
                          'candidates': len(expected['entries']),
                          'excluded_messages': len(expected['excluded_messages']),
                          'excluded_archives': len(expected['excluded_archives']),
                          'verified': args.verify is not None, 'delivery_authorized': False}, sort_keys=True))
        return 2 if expected['excluded_messages'] or expected['excluded_archives'] else 0
    except (OSError, ValueError, TypeError, KeyError, RecursionError, BudgetExceeded):
        print('Manifest failed; check private consistent backups, explicit mapping, budgets and a new output path.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
