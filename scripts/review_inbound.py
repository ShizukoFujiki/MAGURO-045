#!/usr/bin/env python3
"""Preview or explicitly import one archived message as the Mailbridge operator."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys

from ack_inbound import acknowledge, private_bytes
from fetch_inbound import (CloudflareKV, DEFAULT_SPOOL, KEY, MAX_RAW,
                           atomic_private_write, prepare_spool, read_receipt)
from import_eml import import_message, parse_eml
from poll_inbound import ROOT, load_config, screen, timestamp


def review(client, spool, key, config, token, *, do_import=False, url='http://127.0.0.1:8787'):
    if not KEY.fullmatch(key):
        raise ValueError('Use the full archive UUID, without a filesystem path')
    prepare_spool(spool)
    fd = os.open(spool / '.poll.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Importer is busy; retry when its cycle finishes') from None
        raw = client.get_value(key)
        metadata = client.get_metadata(key)
        if len(raw) > MAX_RAW:
            raise ValueError('Archive exceeds the size limit')
        parsed = parse_eml(raw, metadata.get('envelopeTo', ''))
        result = {'from': parsed['from'], 'to': parsed['to'], 'subject': parsed['subject'],
                  'body': parsed['body'].decode('utf-8'),
                  'attachments': [{'filename': name, 'bytes': len(payload)}
                                  for name, payload in parsed['attachments']],
                  'attachment_bytes': sum(len(payload) for _, payload in parsed['attachments']),
                  'screening': screen(raw, metadata, set(config['allowed_senders']), timestamp(config['not_before']),
                                      config.get('return_path_domains', {}),
                                      config.get('sender_policy', 'allowlist'))}
        if not do_import:
            return result
        path = spool / key.removeprefix('pending/')
        if path.exists() or path.is_symlink():
            if private_bytes(path, MAX_RAW) != raw:
                raise ValueError('Local and remote originals differ; import refused')
        else:
            atomic_private_write(path, raw)
        receipt = read_receipt(client, key)
        if receipt is None and path.with_suffix('.ack.json').exists():
            receipt = json.loads(private_bytes(path.with_suffix('.ack.json'), 4096))
        mid = receipt['message_id'] if receipt else import_message(path, parsed['to'], url, token)
        acknowledge(client, path, mid, url, token)
        return {'state': 'imported-and-verified', 'message_id': mid, 'to': parsed['to'],
                'subject': parsed['subject']}
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', help='Archive UUID shown by inbound_status.py')
    parser.add_argument('--import', dest='do_import', action='store_true',
                        help='Explicitly import this reviewed message, overriding screening holds')
    parser.add_argument('--config', type=Path, default=ROOT / '.runtime/inbound.json')
    parser.add_argument('--spool', type=Path, default=DEFAULT_SPOOL)
    args = parser.parse_args()
    os.umask(0o077)
    config = load_config(args.config)
    cloud_token = private_bytes(Path(config['cloudflare_token_file']), 4096).decode('ascii').strip()
    token = private_bytes(Path(config['mailbridge_token_file']), 257).decode('ascii').strip()
    client = CloudflareKV(cloud_token, config['cloudflare_account_id'], config['kv_namespace_id'])
    result = review(client, args.spool, 'pending/' + args.archive + '.eml', config, token,
                    do_import=args.do_import)
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print('Review failed: ' + str(exc), file=sys.stderr)
        sys.exit(1)
