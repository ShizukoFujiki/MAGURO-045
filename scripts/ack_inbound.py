#!/usr/bin/env python3
"""Acknowledge one reviewed, fully imported email without changing its archive.

Requires the fetched UUID.eml and the existing Mailbridge message ID. --dry-run
performs all verification with read-only requests and writes no local files.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import Request, ProxyHandler, build_opener

from fetch_inbound import (KEY, MAX_RAW, NoRedirect, configured_client,
                           read_receipt, receipt_key)
from import_eml import LIMIT, encoded, parse_eml


def private_bytes(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Recovery files must be private regular files owned by this user (0600)')
        raw = source.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('Recovery file exceeds size limit')
        return raw


class MailbridgeReader:
    def __init__(self, url, token):
        self.url = url.rstrip('/')
        if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}', self.url):
            raise ValueError('API URL must be loopback HTTP reached through the SSH tunnel')
        if not token:
            raise ValueError('Set MAILBRIDGE_TOKEN in the acknowledgment environment')
        self.token = token
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def get(self, path, missing_ok=False):
        req = Request(self.url + '/v1/messages/' + path,
                      headers={'Authorization': 'Bearer ' + self.token})
        try:
            with self.http.open(req, timeout=15) as response:
                body = response.read(LIMIT + 1)
        except HTTPError as exc:
            if missing_ok and exc.code == 404:
                return None
            raise RuntimeError(f'Mailbridge verification returned HTTP {exc.code}') from None
        except (URLError, TimeoutError):
            raise RuntimeError('Cannot verify Mailbridge; no acknowledgment was written') from None
        if len(body) > LIMIT:
            raise ValueError('Mailbridge verification response exceeds size limit')
        return body


def save_receipt(path, receipt):
    """Atomic, durable local receipt; safe to reconstruct after a remote success."""
    fd, name = tempfile.mkstemp(prefix='.ack-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(receipt, output, sort_keys=True)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def acknowledge(client, path, mid, url, token, dry_run=False):
    path = Path(path)
    key = 'pending/' + path.name
    if not KEY.fullmatch(key) or not re.fullmatch(r'[0-9a-f]{32}', mid):
        raise ValueError('Use a fetched UUID.eml filename and a full Mailbridge message ID')
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Recovery spool must be a private directory owned by this user (0700)')
    raw = private_bytes(path, MAX_RAW)
    source_key = hashlib.sha256(raw).hexdigest()
    remote = client.get_value(key)
    if remote != raw:
        raise ValueError('Local and Cloudflare originals differ; acknowledgment refused')
    metadata = client.get_metadata(key)
    recipient = metadata.get('envelopeTo', '')
    if not isinstance(recipient, str):
        raise ValueError('Cloudflare envelope recipient is invalid')
    parsed = parse_eml(raw, recipient)
    reader = MailbridgeReader(url, token)
    stored = json.loads(reader.get(mid + '/metadata'))
    expected = {'from': parsed['from'], 'to': parsed['to'],
                'subject': encoded(parsed['subject']), 'filename': encoded(parsed['filename'])}
    if not isinstance(stored, dict) or any(stored.get(k) != v for k, v in expected.items()):
        raise ValueError('Stored message metadata does not match the archived email')
    # Pre-source-key imports can be acknowledged by explicit ID after byte checks.
    if stored.get('source_key') not in (None, source_key):
        raise ValueError('Stored message source key does not match the archived email')
    if reader.get(mid) != parsed['body']:
        raise ValueError('Stored message body does not match the archived email')
    # The main-branch importer returns the original single-attachment shape.
    # Newer importers return an indexed attachment list; accept both so this
    # verifier can be integrated without changing the production parser/API.
    parsed_attachments = parsed.get('attachments')
    if parsed_attachments is None:
        attachment = parsed.get('attachment')
        parsed_attachments = [(parsed.get('filename', ''), attachment)] if attachment is not None else []
    expected_names = [encoded(name) for name, _ in parsed_attachments]
    try:
        stored_names = json.loads(reader.get(mid + '/attachments'))
    except (RuntimeError, ValueError):
        raise ValueError('Stored attachment list is missing or invalid') from None
    if isinstance(stored_names, dict) and set(stored_names) == {"attachments"}:
        entries = stored_names["attachments"]
        if isinstance(entries, list) and all(
            isinstance(entry, dict)
            and type(entry.get("index")) is int
            and entry["index"] == index
            and isinstance(entry.get("filename"), str)
            for index, entry in enumerate(entries)
        ):
            stored_names = [entry["filename"] for entry in entries]
    if stored_names != expected_names:
        raise ValueError('Stored attachment list does not match the archived email')
    for index, (_, payload) in enumerate(parsed_attachments):
        try:
            stored_payload = reader.get(f'{mid}/attachments/{index}')
        except RuntimeError:
            raise ValueError('Stored attachment is missing or differs from the archived email') from None
        if stored_payload != payload:
            raise ValueError('Stored attachment is missing or differs from the archived email')
    receipt = {'version': 1, 'state': 'imported', 'key': key,
               'source_key': source_key, 'message_id': mid, 'recipient': parsed['to']}
    existing = read_receipt(client, key)
    if existing is not None and existing != receipt:
        raise ValueError('Conflicting Cloudflare acknowledgment; existing receipt preserved')
    local_path = path.with_suffix('.ack.json')
    if local_path.exists() or local_path.is_symlink():
        if json.loads(private_bytes(local_path, 4096)) != receipt:
            raise ValueError('Conflicting local acknowledgment; existing receipt preserved')
    if dry_run:
        return receipt
    if existing is None:
        # A lost response is safe: retry verifies everything and reuses the same receipt.
        client.put_receipt(key, receipt)
    try:
        save_receipt(local_path, receipt)
    except OSError:
        raise RuntimeError('Cloudflare acknowledged the import, but saving the local receipt failed; '
                           'retry this acknowledgment command to recover it') from None
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('eml', type=Path)
    parser.add_argument('--message', required=True, help='Existing, fully imported Mailbridge message ID')
    parser.add_argument('--url', default='http://127.0.0.1:8787')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    receipt = acknowledge(configured_client(), args.eml, args.message, args.url,
                          os.environ.get('MAILBRIDGE_TOKEN', ''), args.dry_run)
    if args.dry_run:
        print('Verified; would acknowledge ' + receipt_key(receipt['key']) + '. No changes made.')
    else:
        print('Acknowledged Mailbridge message ' + receipt['message_id'] +
              '. Original email retained in Cloudflare and the local spool.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        raise SystemExit(1)
