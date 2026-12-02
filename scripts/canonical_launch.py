"""Reviewed one-shot canonical dispatcher launcher. No service installation."""
import argparse
import hashlib
import hmac
import imaplib
import json
from pathlib import Path
import re
import smtplib
import socket
import ssl
import sys

from ack_inbound import private_bytes
from canonical_poll import poll_once
from fetch_inbound import CloudflareKV
from import_eml import ADDRESS
from mailbox_ingress_owner import locked, read as read_ownership
from mailbox_inventory import Reader, directory
from mailbox_migration_manifest import canonical, disjoint_inputs, private_object
from poll_inbound import timestamp, validate_return_path_domains


def absolute(value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError('Use explicit absolute paths')
    return Path(value)


def secret(path, maximum):
    path = absolute(path)
    with directory(path.parent):
        raw = private_bytes(path, maximum)
    value = raw.decode('ascii').removesuffix('\n').removesuffix('\r')
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('Credential files must contain one nonempty ASCII line')
    return value, hashlib.sha256(raw).hexdigest()


def endpoint(value, *, imap=False):
    fields = {'host', 'port', 'server_name', 'ca_file'} if imap else {'host', 'port'}
    if (not isinstance(value, dict) or set(value) != fields or value['host'] != '127.0.0.1'
            or type(value['port']) is not int or not 1 <= value['port'] <= 65535):
        raise ValueError('Backend endpoints must be explicit loopback addresses')
    if imap and (not isinstance(value['server_name'], str) or len(value['server_name']) > 253
                 or not re.fullmatch(r'[A-Za-z0-9.-]+', value['server_name'])):
        raise ValueError('Explicit TLS certificate hostname required')


def load(path):
    value = private_object(absolute(str(path)), Reader())
    if (set(value) != {'version', 'spool', 'journal', 'ownership', 'accounts', 'cloudflare',
                       'imap', 'lmtp', 'policy', 'download_limit'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['download_limit']) is not int or not 1 <= value['download_limit'] <= 1000):
        raise ValueError('Unsupported canonical launch configuration')
    spool, journal, owner = [absolute(value[k]) for k in ('spool', 'journal', 'ownership')]
    disjoint_inputs(spool, journal, [owner])
    disjoint_inputs(owner, spool, [journal])
    for root in (spool, owner, journal if journal.exists() else journal.parent):
        with directory(root):
            pass
    cloud = value['cloudflare']
    if (not isinstance(cloud, dict) or set(cloud) != {'account_id', 'namespace_id', 'token_file'}
            or any(not isinstance(cloud[k], str) or not re.fullmatch(r'[0-9a-f]{32}', cloud[k])
                   for k in ('account_id', 'namespace_id'))):
        raise ValueError('Explicit Cloudflare archive identifiers required')
    token, token_hash = secret(cloud['token_file'], 4096)
    accounts, credentials = value['accounts'], {}
    hashes = {'cloudflare': token_hash}
    if not isinstance(accounts, list) or not 1 <= len(accounts) <= 100:
        raise ValueError('Configure one to 100 explicit accounts')
    for account in accounts:
        if (not isinstance(account, dict) or set(account) != {'address', 'password_file'}
                or not isinstance(account['address'], str) or len(account['address']) > 254
                or not ADDRESS.fullmatch(account['address']) or account['address'] in credentials):
            raise ValueError('Invalid or repeated canonical account')
        password, digest = secret(account['password_file'], 1024)
        credentials[account['address']] = password
        hashes[account['address']] = digest
    endpoint(value['imap'], imap=True)
    endpoint(value['lmtp'])
    ca = value['imap']['ca_file']
    if ca is None:
        context = ssl.create_default_context()
        hashes['ca'] = 'system-trust'
    else:
        ca_path = absolute(ca)
        with directory(ca_path.parent):
            ca_raw = private_bytes(ca_path, 1024 * 1024)
        context = ssl.create_default_context(cadata=ca_raw.decode('ascii'))
        hashes['ca'] = hashlib.sha256(ca_raw).hexdigest()
    policy = value['policy']
    if (not isinstance(policy, dict) or set(policy) != {'not_before', 'sender_policy',
                                                      'allowed_senders', 'return_path_domains'}
            or policy['sender_policy'] not in ('allowlist', 'authenticated', 'cloudflare')
            or not isinstance(policy['allowed_senders'], list)
            or any(not isinstance(a, str) or not ADDRESS.fullmatch(a) for a in policy['allowed_senders'])):
        raise ValueError('Invalid gateway screening policy')
    timestamp(policy['not_before'])
    validate_return_path_domains(policy['return_path_domains'], set(policy['allowed_senders']))
    with locked(owner) as fd:
        ownership = read_ownership(fd)
        if set(credentials) - set(ownership['accounts']):
            raise ValueError('Launch accounts are absent from ownership checkpoint')
    ownership_sha = hashlib.sha256(canonical(ownership)).hexdigest()
    code_hash = hashlib.sha256()
    for name in ('canonical_launch.py', 'canonical_poll.py', 'canonical_archive.py',
                 'mailbox_canonical_ingress.py', 'mailbox_ingress_owner.py', 'poll_inbound.py',
                 'fetch_inbound.py', 'import_eml.py', 'mailbox_delivery.py', 'mailbox_reconcile.py'):
        code_hash.update((Path(__file__).parent / name).read_bytes())
    review = hashlib.sha256(canonical([value, hashes, ownership_sha, code_hash.hexdigest()])).hexdigest()
    return {'config': value, 'credentials': credentials, 'cloud_token': token,
            'context': context, 'review_sha256': review, 'ownership_sha256': ownership_sha}


def run(loaded, *, apply=False, reviewed_sha=None, refresh=False, client=None, lmtp=None, imap=None):
    if type(apply) is not bool or (apply and (not isinstance(reviewed_sha, str)
            or not re.fullmatch(r'[0-9a-f]{64}', reviewed_sha)
            or not hmac.compare_digest(reviewed_sha, loaded['review_sha256']))):
        raise ValueError('Apply requires the exact reviewed configuration digest')
    config = loaded['config']
    settings = config['imap']
    if client is None:
        cloud = config['cloudflare']
        client = CloudflareKV(loaded['cloud_token'], cloud['account_id'], cloud['namespace_id'])
    if lmtp is None:
        lmtp = lambda: smtplib.LMTP(config['lmtp']['host'], config['lmtp']['port'], timeout=15)
    if imap is None:
        class LocalTLS(imaplib.IMAP4_SSL):
            def _create_socket(self, timeout):
                sock = socket.create_connection((settings['host'], self.port), timeout)
                try:
                    return self.ssl_context.wrap_socket(sock, server_hostname=settings['server_name'])
                except BaseException:
                    sock.close()
                    raise
        def imap(account):
            if account not in loaded['credentials']:
                raise ValueError('Account not configured for this session')
            connection = LocalTLS(settings['server_name'], settings['port'],
                                  ssl_context=loaded['context'], timeout=15)
            try:
                connection.login(account, loaded['credentials'][account])
            except BaseException:
                connection.shutdown()
                raise
            return connection
    policy = config['policy']
    return poll_once(client, config['spool'], config['ownership'], config['journal'],
                     frozenset(loaded['credentials']), policy['not_before'], lmtp=lmtp, imap=imap,
                     senders=frozenset(policy['allowed_senders']), sender_policy=policy['sender_policy'],
                     return_path_domains=policy['return_path_domains'], dry_run=not apply, refresh=refresh,
                     limit=config['download_limit'], expected_ownership_sha256=loaded['ownership_sha256'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', required=True)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--check-config', action='store_true', help='Validate local files only; no remote connections')
    modes.add_argument('--apply', action='store_true')
    p.add_argument('--review-sha256')
    p.add_argument('--refresh', action='store_true')
    args = p.parse_args()
    try:
        loaded = load(args.config)
        if args.check_config:
            print(json.dumps({'state': 'local-config-checked', 'review_sha256': loaded['review_sha256'],
                              'accounts': len(loaded['credentials']), 'remote_access_tested': False}))
        else:
            result = run(loaded, apply=args.apply, reviewed_sha=args.review_sha256, refresh=args.refresh)
            print(json.dumps(result, sort_keys=True))
            return 1 if result['errors'] else 0
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, EOFError, imaplib.IMAP4.error):
        print('Canonical launch failed; review configuration, private files, ownership and connection status.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
