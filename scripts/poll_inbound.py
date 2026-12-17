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
from urllib.parse import urlsplit

from ack_inbound import acknowledge, private_bytes, save_receipt
from fetch_inbound import CloudflareKV, DEFAULT_SPOOL, KEY, MAX_RAW, fetch_pending, prepare_spool, read_receipt
from import_eml import (ALLOWED_RECIPIENTS, ADDRESS, LIMIT, import_message,
                        mailbox_for_recipient, parse_eml)

ROOT = Path(__file__).resolve().parents[1]
CACHE_SECONDS = 3600


def cache_policy(senders, not_before, return_path_domains, sender_policy, import_backend,
                 mailbox_route_config=None):
    """Invalidate decisions when either screening inputs or implementation change."""
    policy = json.dumps([sorted(senders), not_before.isoformat(),
                         return_path_domains or {}, sender_policy, import_backend,
                         mailbox_route_config or {}], sort_keys=True).encode()
    code = b''.join((ROOT / 'scripts' / name).read_bytes() for name in (
        'poll_inbound.py', 'fetch_inbound.py', 'import_eml.py', 'ack_inbound.py'))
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


def validate_mailbox_routes(routes):
    """Validate exact recipient-to-adapter configuration without reading secrets."""
    if not isinstance(routes, dict):
        raise ValueError('mailbox_routes must map exact recipients to adapter settings')
    validated = {}
    for recipient, route in routes.items():
        if (not isinstance(recipient, str) or recipient != recipient.lower()
                or not ADDRESS.fullmatch(recipient) or recipient not in ALLOWED_RECIPIENTS):
            raise ValueError('mailbox_routes contains an unsupported recipient')
        if not isinstance(route, dict) or set(route) != {'url', 'token_file'}:
            raise ValueError('Each mailbox route must have exactly url and token_file')
        url = route['url']
        if not isinstance(url, str):
            raise ValueError('Mailbox adapter URL must be a loopback HTTP URL')
        parsed = urlsplit(url)
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1'
                or parsed.username or parsed.password or parsed.path or parsed.query
                or parsed.fragment or parsed.port is None or not 1024 <= parsed.port <= 65535):
            raise ValueError('Mailbox adapter URL must be http://127.0.0.1:PORT')
        token_file = route['token_file']
        if not isinstance(token_file, str) or not Path(token_file).is_absolute():
            raise ValueError('Mailbox route token_file must be an absolute path')
        validated[recipient] = {'url': url, 'token_file': token_file}
    if not validated:
        raise ValueError('mailbox_routes must include at least one exact recipient')
    return validated


def adapter_for_recipient(recipient, default_url, default_token, mailbox_routes=None):
    """Return the one adapter assigned to a recipient, or fail closed."""
    if mailbox_routes is None:
        return default_url, default_token
    mailbox = mailbox_for_recipient(recipient)
    if mailbox is None or mailbox not in mailbox_routes:
        raise ValueError('No mailbox adapter route is configured for this recipient')
    route = mailbox_routes[mailbox]
    return route['url'], route['token']


def public_pilot_routes(pilot):
    """Return pilot route settings without credential material for cache keys."""
    if pilot is None:
        return {}
    if 'recipient' in pilot:
        return {key: value for key, value in pilot.items() if key != 'token'}
    return {recipient: public_pilot_routes(route) for recipient, route in pilot.items()}


def load_pilot_token(route):
    token = private_bytes(Path(route['token_file']), 257).decode('ascii').strip()
    if not token:
        raise ValueError('Pilot mailbox credential file must not be empty')
    return {**route, 'token': token}


def pilot_route_for_message(path, digest, recipient, pilot, *, received_at=None, assign=False):
    """Select a configured pilot by canonical mailbox and persist the decision."""
    mailbox = mailbox_for_recipient(recipient)
    if pilot is not None and 'recipient' not in pilot:
        pilot = pilot.get(mailbox)
    marker = Path(path).with_suffix('.pilot-route.json')
    try:
        saved = json.loads(private_bytes(marker, 4096))
    except FileNotFoundError:
        saved = None
    if saved is None:
        if (not assign or pilot is None or mailbox != pilot['recipient']
                or timestamp(received_at) < timestamp(pilot['not_before'])):
            return None
        saved = {'version': 1, 'source_key': digest, 'recipient': mailbox, 'url': pilot['url']}
        save_receipt(marker, saved)
    if pilot is None or mailbox != pilot['recipient'] or saved != {
            'version': 1, 'source_key': digest, 'recipient': mailbox, 'url': pilot['url']}:
        raise ValueError('Saved pilot route does not match the current mailbox adapter')
    return pilot['url'], pilot['token']


def screen(raw, metadata, senders, not_before, return_path_domains=None, sender_policy='allowlist'):
    """Only for bytes fetched from our trusted Cloudflare archive, never arbitrary EML.

    Trust the gateway's unique mx.cloudflare.net result, not another hop's result.
    Ambiguous/unsupported authentication syntax fails closed to manual review.
    """
    try:
        if len(raw) > LIMIT:
            return 'message-too-large'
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
        if sender_policy not in ('allowlist', 'authenticated'):
            return 'invalid-sender-policy'
        if not ADDRESS.fullmatch(sender):
            return 'ambiguous-sender'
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
            values = re.findall(rf'(?:^|\s){re.escape(prop)}\s*=\s*([^\s]+)', clause)
            return bool(re.match(rf'{method}\s*=\s*pass(?:\s|$)', clause)) and values == [expected]
        # Cloudflare's trusted DMARC result already requires an aligned SPF or
        # DKIM path. Keep the exact envelope SPF check as an additional guard;
        # requiring a second aligned DKIM pass would reject valid SPF-authenticated
        # messages and diverge from DMARC's either/or alignment model.
        if not (passes('dmarc', 'header.from', domain)
                and passes('spf', 'smtp.mailfrom', envelope)):
            return 'authentication-not-passing-or-aligned'
        for part in message.walk():
            if part.get_filename() is not None or part.get_content_disposition() == 'attachment':
                if sender_policy == 'allowlist':
                    return 'attachment-review'
                continue
            if part.get_content_type() not in ('multipart/alternative', 'multipart/mixed', 'multipart/related', 'text/plain', 'text/html'):
                return 'unsupported-content-review'
        parsed = parse_eml(raw, metadata.get('envelopeTo', ''))
        if not parsed['body'].strip() and not parsed['attachments']:
            return 'no-plain-text-body'
        return 'eligible'
    except UnicodeError:
        return 'malformed-encoded-content'
    except ValueError as exc:
        if str(exc) == 'Message has no readable text body; left unimported':
            return 'no-readable-text-body'
        return 'malformed-message-or-metadata'
    except (TypeError, AttributeError, IndexError):
        return 'malformed-message-or-metadata'


def poll_once(client, spool, senders, not_before, url, token, *, dry_run=False, limit=100,
              return_path_domains=None, sender_policy='allowlist', refresh=False,
              import_backend='c-api', mailbox_routes=None, mailbox_route_config=None,
              pilot=None):
    prepare_spool(spool)
    lock = os.open(spool / '.poll.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    counts = {'imported': 0, 'held': 0, 'eligible': 0, 'processed': 0, 'errors': 0, 'cached': 0}
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another inbound poll is already running') from None
        listed = {}
        fetch_pending(client, spool, limit, listed=listed)
        if import_backend not in ('c-api', 'dovecot-imap-api'):
            raise ValueError('import_backend must be c-api or dovecot-imap-api')
        policy_key = cache_policy(senders, not_before, return_path_domains, sender_policy,
                                  import_backend, {'routes': mailbox_route_config,
                                                   'pilot': public_pilot_routes(pilot)})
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

                receipt = read_receipt(client, key)
                if receipt is not None:
                    if receipt['source_key'] != digest:
                        raise ValueError('Archived raw differs from acknowledgment')
                    # Reconstruct a missing local receipt only after full verification.
                    if not path.with_suffix('.ack.json').exists() and not dry_run:
                        selected = pilot_route_for_message(path, digest, receipt['recipient'], pilot)
                        route_url, route_token = (selected or adapter_for_recipient(
                            receipt['recipient'], url, token, mailbox_routes))
                        acknowledge(client, path, receipt['message_id'], route_url, route_token)
                    remember('processed')
                    counts['processed'] += 1
                    continue
                if path.with_suffix('.ack.json').exists():
                    # KV can briefly return a stale absence after a successful write.
                    local = json.loads(private_bytes(path.with_suffix('.ack.json'), 4096))
                    selected = pilot_route_for_message(path, digest, local['recipient'], pilot)
                    route_url, route_token = (selected or adapter_for_recipient(
                        local['recipient'], url, token, mailbox_routes))
                    acknowledge(client, path, local['message_id'], route_url, route_token,
                                dry_run=dry_run)
                    remember('processed')
                    counts['processed'] += 1
                    continue
                # Sidecars and list metadata are not authorization. Re-read from KV
                # and compare the original before any import, not just before ack.
                metadata = client.get_metadata(key)
                if client.get_value(key) != raw:
                    raise ValueError('Local and cloud originals differ')
                reason = screen(raw, metadata, senders, not_before, return_path_domains, sender_policy)
                route_url = route_token = None
                if reason == 'eligible' and import_backend == 'dovecot-imap-api':
                    try:
                        route_url, route_token = adapter_for_recipient(
                            metadata.get('envelopeTo'), url, token, mailbox_routes)
                    except ValueError:
                        reason = 'no-mailbox-route'
                decision = {'version': 1, 'source_key': digest, 'reason': reason,
                            'checked_at': datetime.now(timezone.utc).isoformat()}
                save_receipt(path.with_suffix('.screen.json'), decision)
                if reason != 'eligible':
                    remember('held')
                    counts['held'] += 1
                    continue
                counts['eligible'] += 1
                if not dry_run:
                    selected = pilot_route_for_message(path, digest, metadata['envelopeTo'], pilot,
                                                       received_at=metadata.get('receivedAt'), assign=True)
                    if selected:
                        route_url, route_token = selected
                    mid = import_message(path, metadata['envelopeTo'], route_url or url,
                                         route_token or token,
                                         raw_import=selected is not None or import_backend == 'dovecot-imap-api')
                    acknowledge(client, path, mid, route_url or url, route_token or token)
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
    if config.get('sender_policy', 'allowlist') not in ('allowlist', 'authenticated'):
        raise ValueError('sender_policy must be allowlist or authenticated')
    if not isinstance(senders, list) or any(not isinstance(s, str) or not ADDRESS.fullmatch(s) for s in senders):
        raise ValueError('allowed_senders must be a list of lowercase email addresses')
    validate_return_path_domains(config.get('return_path_domains', {}), senders)
    timestamp(config.get('not_before'))
    for name in ('cloudflare_account_id', 'kv_namespace_id'):
        if not re.fullmatch(r'[0-9a-f]{32}', config.get(name, '')):
            raise ValueError('Configure ' + name)
    for name in ('cloudflare_token_file',):
        if not Path(config.get(name, '')).is_absolute():
            raise ValueError(name + ' must be an absolute path')
    backend = config.get('import_backend', 'c-api')
    if backend not in ('c-api', 'dovecot-imap-api'):
        raise ValueError('import_backend must be c-api or dovecot-imap-api')
    route_config = config.get('mailbox_routes')
    pilot = config.get('pilot_mailbox_route')
    extra_pilots = config.get('pilot_mailbox_routes')
    if pilot is not None and extra_pilots is not None:
        raise ValueError('Configure either pilot_mailbox_route or pilot_mailbox_routes')
    if extra_pilots is not None and (not isinstance(extra_pilots, list) or not extra_pilots):
        raise ValueError('pilot_mailbox_routes must be a nonempty list')
    pilots = [pilot] if pilot is not None else (extra_pilots or [])
    pilot_recipients = set()
    pilot_urls = set()
    for route in pilots:
        if (backend != 'c-api' or route_config is not None or not isinstance(route, dict)
                or set(route) != {'recipient', 'url', 'token_file', 'not_before'}):
            raise ValueError('Pilot routes require the default C backend and exact recipients')
        recipient = route['recipient']
        if not isinstance(recipient, str):
            raise ValueError('Pilot recipient must be an email address')
        validate_mailbox_routes({recipient: {'url': route['url'],
                                             'token_file': route['token_file']}})
        timestamp(route['not_before'])
        mailbox = mailbox_for_recipient(recipient)
        if mailbox in pilot_recipients or route['url'] in pilot_urls:
            raise ValueError('Each pilot route must have a distinct mailbox and adapter URL')
        pilot_recipients.add(mailbox)
        pilot_urls.add(route['url'])
    if route_config is None:
        if not Path(config.get('mailbridge_token_file', '')).is_absolute():
            raise ValueError('mailbridge_token_file must be an absolute path')
    else:
        if backend != 'dovecot-imap-api':
            raise ValueError('mailbox_routes require import_backend=dovecot-imap-api')
        validate_mailbox_routes(route_config)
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
    route_config = config.get('mailbox_routes')
    runtime_routes = None
    if route_config is None:
        token = private_bytes(Path(config['mailbridge_token_file']), 256 + 1).decode('ascii').strip()
        if not token:
            raise ValueError('Mailbridge credential file must not be empty')
    else:
        token = ''
        runtime_routes = {}
        for recipient, route in validate_mailbox_routes(route_config).items():
            route_token = private_bytes(Path(route['token_file']), 256 + 1).decode('ascii').strip()
            if not route_token:
                raise ValueError('Mailbox route credential file must not be empty')
            runtime_routes[recipient] = {'url': route['url'], 'token': route_token}
    pilot_config = config.get('pilot_mailbox_route')
    if pilot_config is not None:
        route = load_pilot_token(pilot_config)
        mailbox = mailbox_for_recipient(route['recipient'])
        pilot_runtime = {mailbox: {**route, 'recipient': mailbox}}
    elif 'pilot_mailbox_routes' in config:
        pilot_runtime = {}
        for item in config['pilot_mailbox_routes']:
            route = load_pilot_token(item)
            mailbox = mailbox_for_recipient(route['recipient'])
            pilot_runtime[mailbox] = {**route, 'recipient': mailbox}
    else:
        pilot_runtime = None
    if not cloud_token:
        raise ValueError('Cloudflare credential file must not be empty')
    if args.check_config:
        print('Configuration and private credential files are readable; remote access not tested.')
        return
    client = CloudflareKV(cloud_token, config['cloudflare_account_id'], config['kv_namespace_id'])
    result = poll_once(client, args.spool, set(config['allowed_senders']), timestamp(config['not_before']),
                       args.url, token, dry_run=args.dry_run,
                       return_path_domains=config.get('return_path_domains', {}),
                       sender_policy=config.get('sender_policy', 'allowlist'), refresh=args.refresh,
                       import_backend=config.get('import_backend', 'c-api'),
                       mailbox_routes=runtime_routes, mailbox_route_config=route_config,
                       pilot=pilot_runtime)
    print(json.dumps(result, sort_keys=True))
    if result['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Inbound poll failed ({type(exc).__name__}); check config, credentials and service availability.', file=sys.stderr)
        raise SystemExit(1)
