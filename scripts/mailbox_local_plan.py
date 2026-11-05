"""Offline reviewed-local export candidates. No delivery or authorization."""
from import_eml import LIMIT
from mailbox_inventory import Reader, directory, inventory, ID
from mailbox_local_export import VERSION, export_record
from mailbox_migration_manifest import (account_mapping, canonical, digest,
                                        disjoint_inputs, fingerprint)


def build(store, spool, accounts, review, *, reply_ids=None, reader=None):
    """Bind explicit provenance/copy review to private backup evidence.

    review maps legacy IDs to explicit lists of {account, folder} copies.
    account is the legacy account address, not the mapped destination. Only
    sender/Sent and recipient/INBOX ownership are supported. Missing selection
    excludes records; missing reply evidence excludes selected records too.
    """
    accounts = account_mapping({'accounts': accounts})
    disjoint_inputs(store, spool)
    if (not isinstance(review, dict) or any(not isinstance(k, str) or not ID.fullmatch(k)
                                           for k in review)):
        raise ValueError('Expected explicit reviewed legacy IDs')
    reader = reader if reader is not None else Reader()
    before = fingerprint(store, spool, reader)
    report = inventory(store, spool, reader=reader)
    if report['issues']:
        raise ValueError('Unexpected backup entries require review')
    rows = {r['legacy_id']: r for r in report['messages']}
    if set(review) - set(rows):
        raise ValueError('Review names a missing record')
    entries, excluded, materialized = [], [], []
    with directory(store) as store_fd:
        for legacy_id, row in rows.items():
            if legacy_id not in review:
                excluded.append({'legacy_id': legacy_id, 'reason': 'not-reviewed-local'})
                continue
            if row['classification'] != 'local-or-unlinked-legacy':
                raise ValueError('Only independently reviewed local/unlinked records may be selected')
            copies = review[legacy_id]
            if not isinstance(copies, list) or not copies or len(copies) > 2:
                raise ValueError('Select one or two explicit account/folder copies')
            with directory(legacy_id, store_fd) as fd:
                meta = reader.obj(fd, 'metadata')
                body = reader.read(fd, 'body', LIMIT)
                attachment = reader.read(fd, 'attachment', LIMIT, optional=True)
            export = export_record(legacy_id, meta, body, attachment,
                                   reviewed_local=True, reply_ids=reply_ids)
            seen = set()
            for copy in copies:
                if (not isinstance(copy, dict) or set(copy) != {'account', 'folder'}
                        or not isinstance(copy['account'], str) or copy['account'] not in accounts
                        or not isinstance(copy['folder'], str) or copy['folder'] not in ('INBOX', 'Sent')):
                    raise ValueError('Unsupported account or folder copy')
                owner = meta['from'] if copy['folder'] == 'Sent' else meta['to']
                identity = (copy['account'], copy['folder'])
                if copy['account'] != owner or identity in seen:
                    raise ValueError('Wrong account ownership or duplicate copy')
                seen.add(identity)
            if export['unresolved_reply_id']:
                excluded.append({'legacy_id': legacy_id, 'reason': 'reply-target-unverified'})
                continue
            for copy in sorted(copies, key=lambda c: (c['account'], c['folder'])):
                entry = {'legacy_id': legacy_id, 'representation': VERSION,
                         'source_id': VERSION + ':' + legacy_id + ':' + copy['folder'],
                         'recipient': accounts[copy['account']], 'legacy_account': copy['account'],
                         'sender': meta['from'], 'sha256': export['sha256'],
                         'message_id': export['message_id'],
                         'placement': {'folder': copy['folder'], 'internaldate': meta['created'],
                                       'date_source': 'legacy-created'}}
                entries.append(entry)
                materialized.append({**entry, 'raw': export['raw']})
    if fingerprint(store, spool, reader) != before:
        raise ValueError('Backup changed during local export planning')
    result = {'version': 1, 'kind': 'reviewed-local-export-candidate',
              'delivery_authorized': False, 'original_smtp_mime': False,
              'snapshot_sha256': before, 'account_mapping_sha256': digest(accounts),
              'review_sha256': digest(review), 'reply_mapping_sha256': digest(reply_ids or {}),
              'entries': entries, 'excluded_messages': excluded,
              'excluded_archives': [{'archive_id': a['archive_id'],
                                     'reason': 'outside-local-export-scope'} for a in report['archives']],
              'archive_counts': report['counts']['archives']}
    return {**result, 'manifest_sha256': digest(result)}, materialized


def candidate(store, spool, accounts, review, *, reply_ids=None):
    return build(store, spool, accounts, review, reply_ids=reply_ids)[0]


def verified_exports(saved, store, spool, accounts, review, *, reply_ids=None):
    """Recompute all generated bytes before returning anything for a harness.

    Equality with a saved document does not authorize real mailbox delivery.
    No trusting a supplied digest, omitted exclusions or changed review mapping.
    """
    current, exports = build(store, spool, accounts, review, reply_ids=reply_ids)
    if canonical(saved) != canonical(current):
        raise ValueError('Saved local candidate differs from recomputed evidence')
    return exports
