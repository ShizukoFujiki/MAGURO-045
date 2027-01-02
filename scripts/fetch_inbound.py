#!/usr/bin/env python3
"""Copy pending raw email from Cloudflare KV to a private review spool.

Messages remain in KV and are never imported automatically. Review and screening
must happen before running scripts/import_eml.py.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from import_eml import ADDRESS, ADDITIONAL_RECIPIENTS, ALLOWED_RECIPIENTS

KEY = re.compile(r'pending/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.eml\Z')
MAX_RAW = 25 * 1024 * 1024
DEFAULT_SPOOL = Path(__file__).resolve().parents[1] / '.runtime' / 'inbound-review'
API = 'https://api.cloudflare.com/client/v4'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def receipt_key(key):
    match = KEY.fullmatch(key)
    if not match:
        raise ValueError('Invalid inbound archive key')
    return f'processed/{match.group(1)}.json'


def decode_receipt(raw, key, *, backend='legacy', accounts=None):
    """Validate versioned evidence without treating one backend as the other."""
    receipt_key(key)
    if backend not in ('legacy', 'canonical', 'either'):
        raise ValueError('Unsupported receipt backend')
    try:
        if not isinstance(raw, bytes) or len(raw) > 4096:
            raise ValueError('Receipt exceeds limit')
        def unique(pairs):
            value = {}
            for k, v in pairs:
                if k in value:
                    raise ValueError('Duplicate receipt property')
                value[k] = v
            return value
        receipt = json.loads(raw, object_pairs_hook=unique)
        valid = (isinstance(receipt, dict) and type(receipt.get('version')) is int
                 and receipt.get('key') == key and isinstance(receipt.get('source_key'), str)
                 and re.fullmatch(r'[0-9a-f]{64}', receipt['source_key']))
        if valid and receipt['version'] == 1:
            valid = (backend in ('legacy', 'either') and receipt.get('state') == 'imported'
                     and isinstance(receipt.get('message_id'), str)
                     and re.fullmatch(r'[0-9a-f]{32}', receipt['message_id'])
                     and receipt.get('recipient') in ALLOWED_RECIPIENTS
                     and receipt.get('recipient') not in ADDITIONAL_RECIPIENTS)
        elif valid and receipt['version'] == 2:
            valid = (backend in ('canonical', 'either')
                     and isinstance(accounts, (set, frozenset)) and 0 < len(accounts) <= 100
                     and all(isinstance(a, str) and len(a) <= 254 and ADDRESS.fullmatch(a) for a in accounts)
                     and set(receipt) == {'version', 'backend', 'state', 'key', 'source_key',
                                          'recipient', 'source_id', 'delivery_id'}
                     and receipt['backend'] == 'dovecot' and receipt['state'] == 'mailbox-verified'
                     and receipt['recipient'] in accounts
                     and receipt['source_id'] == 'archive-sha256:' + receipt['source_key']
                     and isinstance(receipt['delivery_id'], str)
                     and re.fullmatch(r'[0-9a-f]{32}', receipt['delivery_id']))
        else:
            valid = False
    except (ValueError, TypeError, UnicodeError, RecursionError):
        valid = False
    if not valid:
        raise ValueError('Invalid acknowledgment receipt; archive left for review')
    return receipt


def read_receipt(client, key, *, backend='legacy', accounts=None):
    if backend not in ('legacy', 'canonical', 'either'):
        raise ValueError('Unsupported receipt backend')
    raw = client.get_value(receipt_key(key), missing_ok=True)
    return None if raw is None else decode_receipt(raw, key, backend=backend, accounts=accounts)


def prepare_spool(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Review spool must be a real directory owned by this user with mode 0700')


def exclusive_write(path, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, 'wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def fetch_pending(client, spool, limit=100, *, listed=None, recipients=None,
                  receipt_backend='legacy', receipt_accounts=None):
    prepare_spool(spool)
    if limit < 1 or limit > 1000:
        raise ValueError('Limit must be between 1 and 1000')
    copied = []
    cursor = None
    while len(copied) < limit:
        # The limit bounds downloads, not the listing page. Small pages repeatedly
        # enumerate already archived keys and consume the separate list quota.
        page = client.list_keys(prefix='pending/', cursor=cursor, limit=1000)
        for item in page.get('keys', []):
            match = KEY.fullmatch(item.get('name', ''))
            if not match:
                continue
            ident = match.group(1)
            key = item['name']
            if recipients is not None and item.get('metadata', {}).get('envelopeTo') not in recipients:
                continue
            if listed is not None:
                listed[key] = item.get('metadata', {})
            raw_path = spool / f'{ident}.eml'
            meta_path = spool / f'{ident}.json'
            if raw_path.is_symlink() or meta_path.is_symlink():
                raise ValueError(f'Review spool contains an unexpected symbolic link: {ident}')
            raw_exists = raw_path.exists()
            if raw_exists and meta_path.exists():
                continue
            receipt = read_receipt(client, key, backend=receipt_backend, accounts=receipt_accounts)
            if receipt is not None and receipt.get('version') == 1:
                continue
            if receipt is not None and receipt_backend == 'legacy':
                continue
            if raw_exists:
                info = raw_path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise ValueError(f'Existing review file is not private and regular: {raw_path}')
                raw_size = info.st_size
                if raw_size > MAX_RAW:
                    continue
            else:
                raw = client.get_value(key)
                if len(raw) > MAX_RAW:
                    continue
                raw_size = len(raw)
            metadata = {
                'key': key,
                'etag': item.get('metadata', {}).get('etag', ''),
                'size': raw_size,
                'kv_metadata': item.get('metadata', {}),
                'state': 'pending-review',
            }
            # The KV value is deliberately retained after copying.
            if not raw_exists:
                exclusive_write(raw_path, raw)
            try:
                exclusive_write(meta_path, (json.dumps(metadata, indent=2) + '\n').encode())
            except Exception:
                raise RuntimeError(f'Raw message {raw_path} copied, but metadata sidecar could not be written') from None
            copied.append((raw_path, metadata))
            if len(copied) >= limit:
                break
        cursor = page.get('cursor')
        if not cursor or len(copied) >= limit:
            break
    return copied


class CloudflareKV:
    def __init__(self, token, account, namespace):
        self.token = token
        self.base = f'{API}/accounts/{quote(account, safe="")}/storage/kv/namespaces/{quote(namespace, safe="")}'
        self.http = build_opener(NoRedirect())

    def request(self, url, *, expected_json=True, data=None, missing_ok=False):
        headers = {'Authorization': f'Bearer {self.token}', 'Accept': 'application/json'}
        if data is not None:
            headers['Content-Type'] = 'application/octet-stream'
        req = Request(url, data=data, method='GET' if data is None else 'PUT', headers=headers)
        try:
            with self.http.open(req, timeout=30) as response:
                body = response.read(MAX_RAW + 1)
        except HTTPError as exc:
            if exc.code == 404 and missing_ok:
                return None
            # Avoid printing response bodies that could contain account details.
            raise RuntimeError(f'Cloudflare KV API returned HTTP {exc.code}') from None
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f'Cloudflare KV API request failed: {exc.reason if isinstance(exc, URLError) else "timeout"}') from None
        if len(body) > MAX_RAW:
            raise RuntimeError('Cloudflare KV response exceeded the 25 MiB safety limit')
        return json.loads(body) if expected_json else body

    def list_keys(self, *, prefix, cursor, limit):
        args = {'prefix': prefix, 'limit': limit}
        if cursor:
            args['cursor'] = cursor
        result = self.request(f'{self.base}/keys?{urlencode(args)}')
        if not isinstance(result, dict) or not result.get('success') or not isinstance(result.get('result'), list):
            raise RuntimeError('Cloudflare KV key listing failed')
        info = result.get('result_info', {})
        return {'keys': result['result'], 'cursor': info.get('cursor')}

    def get_value(self, key, *, missing_ok=False):
        url = f'{self.base}/values/{quote(key, safe="")}'
        return self.request(url, expected_json=False, missing_ok=missing_ok)

    def get_metadata(self, key):
        result = self.request(f'{self.base}/metadata/{quote(key, safe="")}')
        if not isinstance(result, dict) or not result.get('success') or not isinstance(result.get('result'), dict):
            raise RuntimeError('Cloudflare KV metadata read failed')
        return result['result']

    def put_receipt(self, key, receipt):
        # Acknowledgment can only write a separate receipt, never the raw email.
        result = self.request(f'{self.base}/values/{quote(receipt_key(key), safe="")}',
                              data=(json.dumps(receipt, sort_keys=True) + '\n').encode())
        if not isinstance(result, dict) or not result.get('success'):
            raise RuntimeError('Cloudflare KV acknowledgment was not confirmed; retry safely')


def configured_client():
    names = ('CLOUDFLARE_API_TOKEN', 'CLOUDFLARE_ACCOUNT_ID', 'MAILBRIDGE_KV_NAMESPACE_ID')
    values = [os.environ.get(name, '') for name in names]
    if not all(values):
        raise ValueError('Set ' + ', '.join(names))
    return CloudflareKV(*values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spool', type=Path, default=DEFAULT_SPOOL)
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args()
    try:
        client = configured_client()
        for path, metadata in fetch_pending(client, args.spool, args.limit):
            sender = metadata['kv_metadata'].get('envelopeFrom', 'unknown')
            print(f'Saved pending review: {path} ({metadata["size"]} bytes; sender {sender})')
        print('Cloudflare KV messages were left unchanged. Review messages before importing.')
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
