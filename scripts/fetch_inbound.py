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
from urllib.request import Request, urlopen

KEY = re.compile(r'pending/([0-9a-f-]{36})\.eml\Z')
MAX_RAW = 25 * 1024 * 1024
DEFAULT_SPOOL = Path(__file__).resolve().parents[1] / '.runtime' / 'inbound-review'
API = 'https://api.cloudflare.com/client/v4'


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


def fetch_pending(client, spool, limit=100):
    prepare_spool(spool)
    if limit < 1 or limit > 1000:
        raise ValueError('Limit must be between 1 and 1000')
    copied = []
    cursor = None
    while len(copied) < limit:
        page = client.list_keys(prefix='pending/', cursor=cursor, limit=min(1000, limit - len(copied)))
        for item in page.get('keys', []):
            match = KEY.fullmatch(item.get('name', ''))
            if not match:
                continue
            ident = match.group(1)
            key = item['name']
            raw_path = spool / f'{ident}.eml'
            meta_path = spool / f'{ident}.json'
            if raw_path.is_symlink() or meta_path.is_symlink():
                raise ValueError(f'Review spool contains an unexpected symbolic link: {ident}')
            raw_exists = raw_path.exists()
            if raw_exists and meta_path.exists():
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

    def request(self, url, *, expected_json=True):
        req = Request(url, headers={'Authorization': f'Bearer {self.token}', 'Accept': 'application/json'})
        try:
            with urlopen(req, timeout=30) as response:
                body = response.read(MAX_RAW + 1)
        except HTTPError as exc:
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
        if not result.get('success') or not isinstance(result.get('result'), list):
            raise RuntimeError('Cloudflare KV key listing failed')
        info = result.get('result_info', {})
        return {'keys': result['result'], 'cursor': info.get('cursor')}

    def get_value(self, key):
        url = f'{self.base}/values/{quote(key, safe="")}'
        return self.request(url, expected_json=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spool', type=Path, default=DEFAULT_SPOOL)
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args()
    token = os.environ.get('CLOUDFLARE_API_TOKEN', '')
    account = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '')
    namespace = os.environ.get('MAILBRIDGE_KV_NAMESPACE_ID', '')
    if not all((token, account, namespace)):
        parser.error('Set CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID, and MAILBRIDGE_KV_NAMESPACE_ID')
    try:
        client = CloudflareKV(token, account, namespace)
        for path, metadata in fetch_pending(client, args.spool, args.limit):
            sender = metadata['kv_metadata'].get('envelopeFrom', 'unknown')
            print(f'Saved pending review: {path} ({metadata["size"]} bytes; sender {sender})')
        print('Cloudflare KV messages were left unchanged. Review messages before importing.')
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
