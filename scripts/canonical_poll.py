"""Injected canonical polling dispatcher; no CLI, timer or production rollout.

Dry run fetches/screens private originals but never delivers or acknowledges.
Recorded local receipts skip work without claiming fresh mailbox visibility.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from ack_inbound import private_bytes, save_receipt
from canonical_archive import CanonicalArchive
from fetch_inbound import fetch_pending, read_receipt, prepare_spool, decode_receipt
from mailbox_canonical_ingress import receive
from mailbox_delivery import private_file
from mailbox_ingress_owner import locked, read as read_ownership
from mailbox_inventory import Reader, directory, BudgetExceeded
from mailbox_migration_manifest import disjoint_inputs, canonical
from poll_inbound import screen, cache_policy, cached_status, timestamp
from poll_inbound import validate_return_path_domains
from import_eml import ADDRESS
import fcntl
import os

ROOT = Path(__file__).resolve().parents[1]


class ListingBudget:
    """Bound enumeration and reject non-progressing cursors before delivery."""
    def __init__(self, client):
        self.client, self.pages, self.entries, self.bytes = client, set(), 0, 0
        self.value_bytes = 0
    def __getattr__(self, name):
        return getattr(self.client, name)
    def get_value(self, *args, **kwargs):
        result = self.client.get_value(*args, **kwargs)
        self.value_bytes += 0 if result is None else len(result)
        if self.value_bytes > 512 * 1024 * 1024:
            raise BudgetExceeded('Archive fetch byte budget exceeded')
        return result
    def list_keys(self, *, prefix, cursor, limit):
        if cursor in self.pages or len(self.pages) >= 20:
            raise BudgetExceeded('Archive enumeration did not finish within budget')
        self.pages.add(cursor)
        page = self.client.list_keys(prefix=prefix, cursor=cursor, limit=limit)
        if not isinstance(page, dict) or not isinstance(page.get('keys'), list) or len(page['keys']) > 1000:
            raise ValueError('Invalid archive listing')
        if any(not isinstance(item, dict) or not isinstance(item.get('name'), str)
               or not isinstance(item.get('metadata', {}), dict) for item in page['keys']):
            raise ValueError('Invalid archive listing entry')
        self.entries += len(page['keys'])
        self.bytes += len(canonical(page))
        next_cursor = page.get('cursor')
        if (self.entries > 10000 or self.bytes > 8 * 1024 * 1024
                or (next_cursor is not None and (not isinstance(next_cursor, str) or len(next_cursor) > 4096))):
            raise BudgetExceeded('Archive listing exceeds budget')
        return page


def poll_once(client, spool, ownership, journal, accounts, not_before, *, lmtp, imap,
              senders=frozenset(), sender_policy='authenticated', return_path_domains=None,
              dry_run=True, refresh=False, limit=100, expected_ownership_sha256=None):
    """Select only explicitly canonical-owned accounts; all receipts remain evidence.

    `client` supplies the existing KV methods; connection factories are trusted
    configured local LMTP/account-bound TLS IMAP, never taken from email content.
    No v1 historical import or backend transition is performed by this dispatcher.
    """
    spool, journal, ownership = Path(spool), Path(journal), Path(ownership)
    if type(dry_run) is not bool or type(refresh) is not bool or type(limit) is not int:
        raise ValueError('Use explicit boolean modes and an integer download limit')
    if (sender_policy not in ('allowlist', 'authenticated', 'cloudflare')
            or not isinstance(senders, (set, frozenset))
            or any(not isinstance(s, str) or not ADDRESS.fullmatch(s) for s in senders)):
        raise ValueError('Invalid canonical sender policy')
    validate_return_path_domains({} if return_path_domains is None else return_path_domains, senders)
    prepare_spool(spool)
    disjoint_inputs(spool, journal, [ownership])
    disjoint_inputs(ownership, spool, [journal])
    archive = CanonicalArchive(client, spool, accounts)
    accounts = archive.accounts
    not_before = timestamp(not_before)
    with locked(ownership) as fd:
        checkpoint = read_ownership(fd)
        if (expected_ownership_sha256 is not None
                and hashlib.sha256(canonical(checkpoint)).hexdigest() != expected_ownership_sha256):
            raise ValueError('Ownership checkpoint changed after configuration review')
        if any(checkpoint['accounts'].get(a, {}).get('owner') != 'canonical' for a in accounts):
            raise ValueError('Every selected account must have canonical ownership')
    lock = private_file(spool / '.poll.lock')
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another poll or review operation is active') from None
        listed = {}
        fetch_pending(ListingBudget(client), spool, limit, listed=listed, recipients=accounts,
                      receipt_backend='either', receipt_accounts=accounts)
        policy = hashlib.sha256(canonical([
            cache_policy(senders, not_before, return_path_domains, sender_policy),
            sorted(accounts), checkpoint['generation'],
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            hashlib.sha256((ROOT / 'scripts/mailbox_canonical_ingress.py').read_bytes()).hexdigest(),
            hashlib.sha256((ROOT / 'scripts/canonical_archive.py').read_bytes()).hexdigest(),
        ])).hexdigest()
        counts = {name: 0 for name in ('recorded', 'legacy_history', 'eligible', 'delivered', 'verified',
                                      'held', 'cached', 'errors')}
        reader = Reader()
        def recorded_last(key):
            path = archive.path(key)
            return (path.with_suffix('.canonical-ack.json').exists() or path.with_suffix('.ack.json').exists(), key)
        for key in sorted(listed, key=recorded_last):
            path = archive.path(key)
            metadata_hint = listed[key]
            local_receipt = path.with_suffix('.canonical-ack.json')
            legacy_receipt = path.with_suffix('.ack.json')
            sha = None
            try:
                if local_receipt.exists() and legacy_receipt.exists():
                    raise ValueError('Both backend receipts require reconciliation')
                if not refresh and local_receipt.exists():
                    saved = decode_receipt(private_bytes(local_receipt, 4096), key,
                                           backend='canonical', accounts=accounts)
                    with directory(spool) as fd:
                        saved_raw = reader.read(fd, path.name, 25 * 1024 * 1024)
                    if (saved['recipient'] != metadata_hint.get('envelopeTo')
                            or saved['source_key'] != hashlib.sha256(saved_raw).hexdigest()):
                        raise ValueError('Receipt and listed account differ')
                    counts['recorded'] += 1
                    continue
                if legacy_receipt.exists():
                    saved = decode_receipt(private_bytes(legacy_receipt, 4096), key, backend='legacy')
                    with directory(spool) as fd:
                        saved_raw = reader.read(fd, path.name, 25 * 1024 * 1024)
                    if (saved['recipient'] != metadata_hint.get('envelopeTo')
                            or saved['source_key'] != hashlib.sha256(saved_raw).hexdigest()):
                        raise ValueError('Legacy receipt differs from archived source/account')
                    counts['legacy_history'] += 1
                    continue
                upstream = read_receipt(client, key, backend='either', accounts=accounts)
                if upstream is not None and upstream['version'] == 1:
                    if upstream['recipient'] != metadata_hint.get('envelopeTo'):
                        raise ValueError('Legacy upstream account differs from listing')
                    counts['legacy_history'] += 1
                    continue
                with directory(spool) as fd:
                    raw = reader.read(fd, path.name, 25 * 1024 * 1024)
                sha = hashlib.sha256(raw).hexdigest()
                tag = hashlib.sha256(canonical([sha, policy, metadata_hint])).hexdigest()
                cache_path = path.with_suffix('.canonical-poll-cache.json')
                if not refresh and cached_status(cache_path, tag, datetime.now(timezone.utc)) == 'held':
                    counts['held'] += 1
                    counts['cached'] += 1
                    continue
                cache_path.unlink(missing_ok=True)
                metadata = client.get_metadata(key)
                if client.get_value(key) != raw:
                    raise ValueError('Local/upstream originals differ')
                def screening(original, envelope):
                    return screen(original, envelope, senders, not_before,
                                  return_path_domains, sender_policy, canonical_accounts=accounts)
                reason = screening(raw, metadata)
                decision = {'version': 1, 'backend': 'dovecot', 'source_key': sha,
                            'reason': reason, 'checked_at': datetime.now(timezone.utc).isoformat()}
                save_receipt(path.with_suffix('.canonical-screen.json'), decision)
                if reason != 'eligible':
                    # Cache only when list metadata matches fresh gateway metadata.
                    if canonical(metadata) == canonical(metadata_hint):
                        save_receipt(cache_path, {'version': 1, 'status': 'held', 'tag': tag,
                                                 'checked_at': decision['checked_at']})
                    counts['held'] += 1
                    continue
                counts['eligible'] += 1
                if not dry_run:
                    receive(ownership, journal, key, metadata['envelopeTo'], raw,
                            archive=archive, screening=screening, lmtp=lmtp, imap=imap)
                    counts['delivered' if upstream is None else 'verified'] += 1
            except BudgetExceeded:
                raise
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                if sha is not None:
                    save_receipt(path.with_suffix('.canonical-screen.json'), {
                        'version': 1, 'backend': 'dovecot', 'source_key': sha,
                        'reason': 'canonical-delivery-needs-review',
                        'checked_at': datetime.now(timezone.utc).isoformat()})
                counts['errors'] += 1
        return counts
    finally:
        os.close(lock)
