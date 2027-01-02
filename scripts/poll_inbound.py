#!/usr/bin/env python3
"""Fetch and screen inbound email; import eligible text mail and verify acknowledgment.

Run once per timer tick. Raw archives are retained. Email content is never executed.
"""
import argparse
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from ack_inbound import acknowledge, private_bytes, save_receipt
from mailbox_ingress_owner import legacy_writer, locked, read as read_ownership, writer
from mailbox_inventory import directory
from fetch_inbound import CloudflareKV, DEFAULT_SPOOL, KEY, MAX_RAW, fetch_pending, prepare_spool, read_receipt
from import_eml import ADDRESS, ADDITIONAL_RECIPIENTS, ALLOWED_RECIPIENTS, LIMIT, ImportRejected, import_message, mailbox_for_recipient, parse_eml

ROOT = Path(__file__).resolve().parents[1]
CACHE_SECONDS = 3600


def cache_policy(senders, not_before, return_path_domains, sender_policy):
    """Invalidate decisions when either screening inputs or implementation change."""
    policy = json.dumps([sorted(senders), not_before.isoformat(),
                         return_path_domains or {}, sender_policy, sorted(ALLOWED_RECIPIENTS)], sort_keys=True).encode()
    code = b''.join((ROOT / 'scripts' / name).read_bytes() for name in (
        'poll_inbound.py', 'fetch_inbound.py', 'import_eml.py', 'ack_inbound.py',
        'mailbox_ingress_owner.py', 'recipient_policy.py'))
    return hashlib.sha256(policy + code).hexdigest()


def cache_tag(path, digest, policy_key, metadata):
    sidecars = []
    for suffix in ('.ack.json', '.screen.json'):
        sidecar = path.with_suffix(suffix)
        try:
            sidecars.append(hashlib.sha256(private_bytes(sidecar, 65536)).hexdigest())
        except FileNotFoundError:
            sidecars.append(None)
    return hashlib.sha256(json.dumps([digest, policy_key, metadata, sidecars],
                                     sort_keys=True).encode()).hexdigest()


def cached_status(path, tag, now):
    try:
        record = json.loads(private_bytes(path, 4096))
        age = (now - timestamp(record['checked_at'])).total_seconds()
        if (record.get('version') == 1 and record.get('tag') == tag
                and record.get('status') in ('processed', 'held')
                and 0 <= age < CACHE_SECONDS):
            return record['status']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Expected an ISO timestamp with timezone')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timestamp must include timezone')
    return result


def screen(raw, metadata, senders, not_before, return_path_domains=None, sender_policy='allowlist',
           *, canonical_accounts=None):
    """Only for bytes fetched from our trusted Cloudflare archive, never arbitrary EML.

    Trust the gateway's unique mx.cloudflare.net result, not another hop's result.
    Ambiguous/unsupported authentication syntax fails closed to manual review.
    An explicit canonical_accounts set opts into complete MIME screening without
    legacy extraction; ordinary polling never supplies it. The recipient must
    match the trusted envelope and the caller's configured canonical account set.
    """
    try:
        canonical_mime = canonical_accounts is not None
        if canonical_mime:
            if (not isinstance(canonical_accounts, (set, frozenset)) or not canonical_accounts
                    or len(canonical_accounts) > 100
                    or any(not isinstance(a, str) or len(a) > 254 or not ADDRESS.fullmatch(a)
                           for a in canonical_accounts)):
                return 'invalid-canonical-recipient-policy'
            if mailbox_for_recipient(metadata.get('envelopeTo')) not in canonical_accounts:
                return 'recipient-not-configured'
        if len(raw) > (MAX_RAW if canonical_mime else LIMIT):
            return 'canonical-message-too-large' if canonical_mime else 'message-too-large'
        if canonical_mime:
            remainder = raw.replace(b'\r\n', b'')
            if (not raw.endswith(b'\r\n') or b'\r' in remainder or b'\n' in remainder
                    or re.search(rb'(?im)^x-mailbridge-delivery-id[ \t]*:', raw.split(b'\r\n\r\n', 1)[0])):
                return 'canonical-source-format-review'
        if timestamp(metadata.get('receivedAt')) < not_before:
            return 'historical-message-review'
        message = BytesParser(policy=policy.default).parsebytes(raw)
        if any(part.defects for part in message.walk()):
            return 'malformed-mime'
        from_headers = message.get_all('From', [])
        if len(from_headers) != 1 or from_headers[0].defects or len(from_headers[0].addresses) != 1:
            return 'ambiguous-sender'
        sender = from_headers[0].addresses[0].addr_spec.lower()
        envelope = metadata.get('envelopeFrom', '').lower()
        if sender_policy not in ('allowlist', 'authenticated', 'cloudflare'):
            return 'invalid-sender-policy'
        if not ADDRESS.fullmatch(sender):
            return 'ambiguous-sender'
        if sender_policy == 'cloudflare':
            # The operator-selected policy trusts the authenticated private
            # Cloudflare KV archive instead of requiring sender-authentication
            # headers, which are not present or uniform for every source.
            if canonical_mime:
                return 'eligible'
            parse_eml(raw, metadata.get('envelopeTo', ''))
            return 'eligible'
        if sender_policy == 'allowlist' and sender not in senders:
            return 'sender-not-allowed'
        if sender_policy == 'authenticated' and not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", envelope):
            return 'invalid-envelope-sender'
        if sender_policy == 'allowlist' and envelope != sender:
            # Only exact, operator-configured return-path subdomains for this
            # approved From address. SPF below must authenticate this full address.
            domains = (return_path_domains or {}).get(sender, [])
            if (not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", envelope)
                    or envelope.rsplit('@', 1)[1] not in domains):
                return 'sender-not-allowed'
        # Cloudflare prepends its Received trace and Authentication-Results. Reject
        # duplicate gateway results, including injected lookalikes, rather than
        # searching for any passing result in a sender-controlled header chain.
        received = str(message.get('Received', ''))
        if not re.search(r'\bby cloudflare-email\.(?:net|com|org)\s+\(cloudflare\)', received):
            return 'missing-gateway-trace'
        results = [str(v) for v in message.get_all('Authentication-Results', [])]
        gateway = [v for v in results if v.split(';', 1)[0].strip().lower() == 'mx.cloudflare.net']
        if len(gateway) != 1:
            return 'missing-or-ambiguous-authentication'
        auth = gateway[0].lower()
        # Strip simple comments before parsing; nested/unfinished comments are held.
        auth = re.sub(r'\([^()]*\)', '', auth)
        if '(' in auth or ')' in auth:
            return 'unsupported-authentication'
        clauses = [x.strip() for x in auth.split(';')[1:]]
        domain = sender.rsplit('@', 1)[1]
        def passes(method, prop, expected):
            relevant = [c for c in clauses if re.match(rf'{method}\s*=', c)]
            if method == 'spf':
                relevant = [c for c in relevant if re.search(r'\bsmtp\.mailfrom\s*=', c)]
            if len(relevant) != 1:
                return False
            clause = relevant[0]
            # Authentication-Results permits quoted property values. Cloudflare
            # may quote the SPF envelope address, e.g. smtp.mailfrom="…".
            values = re.findall(
                rf'(?:^|\s){re.escape(prop)}\s*=\s*("(?:[^"\\]|\\.)*"|[^\s;]+)',
                clause)
            values = [value[1:-1] if value.startswith('"') and value.endswith('"')
                      else value for value in values]
            return bool(re.match(rf'{method}\s*=\s*pass(?:\s|$)', clause)) and values == [expected]
        dkim = [c for c in clauses if re.match(r'dkim\s*=', c)]
        dkim_ok = False
        for clause in dkim:
            ds = re.findall(r'(?:^|\s)header\.d\s*=\s*([^\s]+)', clause)
            identities = re.findall(r'(?:^|\s)header\.i\s*=\s*([^\s]+)', clause)
            # Multiple signatures are normal (RFC 8601 / RFC 6008). Keep each
            # result separate: an unrelated relay signature cannot authenticate
            # the From domain, nor supply identity to another result.
            if (len(ds) > 1 or len(identities) > 1 or not (ds or identities)
                    or (identities and identities[0].count('@') != 1)
                    or (ds and identities and ds[0] != identities[0].rsplit('@', 1)[1])):
                return 'authentication-not-passing-or-aligned'
            if not re.match(r'dkim\s*=\s*pass(?:\s|$)', clause):
                continue
            # RFC 8601 permits header.i; Cloudflare currently reports that form.
            # Reject duplicated or conflicting identities rather than picking one.
            identity_ok = (len(identities) == 1 and identities[0].count('@') == 1
                           and identities[0].rsplit('@', 1)[1] == domain)
            dkim_ok = dkim_ok or ((ds == [domain] and (not identities or identity_ok))
                                  or (not ds and identity_ok))
        if not (dkim_ok and passes('dmarc', 'header.from', domain)
                and passes('spf', 'smtp.mailfrom', envelope)):
            return 'authentication-not-passing-or-aligned'
        for part in message.walk():
            if part.get_filename() is not None or part.get_content_disposition() == 'attachment':
                # A single attachment is supported by the importer. Preserve it
                # as inert bytes; never open or execute it. Sender/authentication
                # policy remains the admission boundary for every recipient.
                continue
            if not canonical_mime and part.get_content_type() not in ('multipart/alternative', 'multipart/mixed', 'text/plain', 'text/html'):
                return 'unsupported-content-review'
        if canonical_mime:
            # Preserve complete MIME, without passing through the decoded legacy
            # body/one-attachment representation. All gateway checks above remain.
            return 'eligible'
        parsed = parse_eml(raw, metadata.get('envelopeTo', ''))
        return 'eligible'
    except ImportRejected as exc:
        return exc.code
    except (ValueError, TypeError, AttributeError, IndexError, UnicodeError):
        return 'malformed-message-or-metadata'


def legacy_ack_writer(root, recipient, canonical_accounts):
    # Verified legacy history may be repaired under canonical ownership. Recheck
    # the expected owner and hold the gate through the acknowledgment write.
    if recipient in canonical_accounts:
        return writer(root, recipient, 'canonical')
    return legacy_writer(root, recipient)


def poll_once(client, spool, senders, not_before, url, token, *, dry_run=False, limit=100,
              return_path_domains=None, sender_policy='allowlist', refresh=False, ingress_ownership=None):
    prepare_spool(spool)
    lock = os.open(spool / '.poll.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    counts = {'imported': 0, 'held': 0, 'eligible': 0, 'processed': 0,
              'delegated': 0, 'errors': 0, 'cached': 0}
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another inbound poll is already running') from None
        canonical_accounts = frozenset()
        if ingress_ownership is not None:
            with locked(ingress_ownership) as fd:
                checkpoint = read_ownership(fd)
            canonical_accounts = frozenset(
                address for address, state in checkpoint['accounts'].items()
                if state['owner'] == 'canonical')
        receipt_backend = 'either' if canonical_accounts else 'legacy'
        listed = {}
        fetch_pending(client, spool, limit, listed=listed, receipt_backend=receipt_backend,
                      receipt_accounts=canonical_accounts or None)
        policy_key = cache_policy(senders, not_before, return_path_domains, sender_policy)
        for path in sorted(spool.glob('*.eml')):
            key = 'pending/' + path.name
            if not KEY.fullmatch(key):
                continue
            try:
                raw = private_bytes(path, MAX_RAW)
                digest = hashlib.sha256(raw).hexdigest()
                cache_path = path.with_suffix('.poll-cache.json')
                now = datetime.now(timezone.utc)
                tag = cache_tag(path, digest, policy_key, listed.get(key))
                status = None if refresh or key not in listed else cached_status(cache_path, tag, now)
                if status:
                    # A cache hit only skips previously completed/held work. It
                    # never grants permission to import a message.
                    counts[status] += 1
                    counts['cached'] += 1
                    continue
                # A failed explicit refresh must not leave a fresh old cache
                # eligible to hide the error on the following normal poll.
                cache_path.unlink(missing_ok=True)

                def remember(status):
                    # Missing local receipts still need recovery; don't cache
                    # their absence (notably during read-only dry runs).
                    if status == 'processed' and not path.with_suffix('.ack.json').exists():
                        return
                    save_receipt(cache_path, {'version': 1, 'status': status,
                        'tag': cache_tag(path, digest, policy_key, listed.get(key)),
                        'checked_at': datetime.now(timezone.utc).isoformat()})

                receipt = read_receipt(client, key, backend=receipt_backend,
                                       accounts=canonical_accounts or None)
                if receipt is not None:
                    if receipt['source_key'] != digest:
                        raise ValueError('Archived raw differs from acknowledgment')
                    if receipt['version'] == 2:
                        metadata = client.get_metadata(key)
                        if (receipt['recipient'] not in canonical_accounts
                                or metadata.get('envelopeTo') != receipt['recipient']
                                or client.get_value(key) != raw):
                            raise ValueError('Canonical receipt differs from the archived source')
                        counts['delegated'] += 1
                        continue
                    # Reconstruct a missing local receipt only after full verification.
                    if not path.with_suffix('.ack.json').exists() and not dry_run:
                        recipient = receipt['recipient']
                        with legacy_ack_writer(ingress_ownership, recipient, canonical_accounts):
                            acknowledge(client, path, receipt['message_id'], url, token)
                    remember('processed')
                    counts['processed'] += 1
                    continue
                if path.with_suffix('.ack.json').exists():
                    # KV can briefly return a stale absence after a successful write.
                    local = json.loads(private_bytes(path.with_suffix('.ack.json'), 4096))
                    with legacy_ack_writer(ingress_ownership, local['recipient'], canonical_accounts):
                        acknowledge(client, path, local['message_id'], url, token, dry_run=dry_run)
                    remember('processed')
                    counts['processed'] += 1
                    continue
                # Sidecars and list metadata are not authorization. Re-read from KV
                # and compare the original before any import, not just before ack.
                metadata = client.get_metadata(key)
                if client.get_value(key) != raw:
                    raise ValueError('Local and cloud originals differ')
                mailbox = mailbox_for_recipient(metadata.get('envelopeTo'))
                if mailbox in canonical_accounts:
                    counts['delegated'] += 1
                    continue
                if mailbox in ADDITIONAL_RECIPIENTS:
                    raise ValueError('Additional recipient lacks canonical mailbox ownership')
                reason = screen(raw, metadata, senders, not_before, return_path_domains, sender_policy)
                decision = {'version': 1, 'source_key': digest, 'reason': reason,
                            'checked_at': datetime.now(timezone.utc).isoformat()}
                save_receipt(path.with_suffix('.screen.json'), decision)
                if reason != 'eligible':
                    remember('held')
                    counts['held'] += 1
                    continue
                counts['eligible'] += 1
                if not dry_run:
                    with legacy_writer(ingress_ownership, mailbox):
                        mid = import_message(path, metadata['envelopeTo'], url, token)
                        acknowledge(client, path, mid, url, token)
                    counts['imported'] += 1
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                # Do not log attacker-controlled subjects, addresses, content or secrets.
                print(f'Error processing {path.name}; retained for retry/review', file=sys.stderr)
                counts['errors'] += 1
        return counts
    finally:
        os.close(lock)


def load_config(path):
    config = json.loads(private_bytes(path, 65536))
    senders = config.get('allowed_senders')
    if config.get('sender_policy', 'allowlist') not in ('allowlist', 'authenticated', 'cloudflare'):
        raise ValueError('sender_policy must be allowlist, authenticated, or cloudflare')
    if not isinstance(senders, list) or any(not isinstance(s, str) or not ADDRESS.fullmatch(s) for s in senders):
        raise ValueError('allowed_senders must be a list of lowercase email addresses')
    if 'ingress_ownership' in config:
        root = config['ingress_ownership']
        if not isinstance(root, str) or not Path(root).is_absolute():
            raise ValueError('ingress_ownership must be an explicit absolute checkpoint directory')
        with directory(root) as fd:
            read_ownership(fd)
    validate_return_path_domains(config.get('return_path_domains', {}), senders)
    timestamp(config.get('not_before'))
    for name in ('cloudflare_account_id', 'kv_namespace_id'):
        if not re.fullmatch(r'[0-9a-f]{32}', config.get(name, '')):
            raise ValueError('Configure ' + name)
    for name in ('cloudflare_token_file', 'mailbridge_token_file'):
        if not Path(config.get(name, '')).is_absolute():
            raise ValueError(name + ' must be an absolute path')
    return config


def validate_return_path_domains(mapping, senders):
    if not isinstance(mapping, dict):
        raise ValueError('return_path_domains must map approved senders to exact subdomains')
    for sender, domains in mapping.items():
        if sender not in senders or not isinstance(domains, list) or not domains:
            raise ValueError('Return paths require an approved sender and nonempty domain list')
        parent = sender.rsplit('@', 1)[1]
        for domain in domains:
            if (not isinstance(domain, str) or len(domain) > 253
                    or not domain.endswith('.' + parent)
                    or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                           for label in domain.split('.'))):
                raise ValueError('Return paths must be exact lowercase subdomains of the sender domain')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / '.runtime/inbound.json')
    parser.add_argument('--spool', type=Path, default=DEFAULT_SPOOL)
    parser.add_argument('--url', default='http://127.0.0.1:8787')
    parser.add_argument('--dry-run', action='store_true', help='Fetch and save screening decisions, without importing or acknowledging')
    parser.add_argument('--check-config', action='store_true')
    parser.add_argument('--refresh', action='store_true',
                        help='Bypass the one-hour completed/held cache and revalidate remotely')
    args = parser.parse_args()
    os.umask(0o077)
    config = load_config(args.config)
    cloud_token = private_bytes(Path(config['cloudflare_token_file']), 4096).decode('ascii').strip()
    token = private_bytes(Path(config['mailbridge_token_file']), 256 + 1).decode('ascii').strip()
    if not cloud_token or not token:
        raise ValueError('Credential files must not be empty')
    if args.check_config:
        print('Configuration and private credential files are readable; remote access not tested.')
        return
    client = CloudflareKV(cloud_token, config['cloudflare_account_id'], config['kv_namespace_id'])
    result = poll_once(client, args.spool, set(config['allowed_senders']), timestamp(config['not_before']),
                       args.url, token, dry_run=args.dry_run,
                       return_path_domains=config.get('return_path_domains', {}),
                       sender_policy=config.get('sender_policy', 'allowlist'), refresh=args.refresh,
                       ingress_ownership=config.get('ingress_ownership'))
    print(json.dumps(result, sort_keys=True))
    if result['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Inbound poll failed ({type(exc).__name__}); check config, credentials and service availability.', file=sys.stderr)
        raise SystemExit(1)
