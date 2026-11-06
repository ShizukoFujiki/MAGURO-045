"""Version-2 archive receipt adapter; no CLI or production configuration."""
import hashlib
import json
from pathlib import Path

from ack_inbound import private_bytes, save_receipt
from fetch_inbound import KEY, MAX_RAW, decode_receipt, read_receipt
from mailbox_delivery import ReconciliationRequired
from mailbox_inventory import directory
from import_eml import ADDRESS


class CanonicalArchive:
    def __init__(self, client, spool, accounts):
        self.client, self.spool = client, Path(spool)
        if (not isinstance(accounts, (set, frozenset)) or not 0 < len(accounts) <= 100
                or any(not isinstance(a, str) or len(a) > 254 or not ADDRESS.fullmatch(a) for a in accounts)):
            raise ValueError('Explicit canonical accounts required')
        self.accounts = frozenset(accounts)
        with directory(self.spool):
            pass

    def path(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError('Invalid archive key')
        return self.spool / key.removeprefix('pending/')

    def get_value(self, key):
        self.path(key)
        return self.client.get_value(key)

    def get_metadata(self, key):
        self.path(key)
        return self.client.get_metadata(key)

    def local(self, key):
        path = self.path(key)
        with directory(self.spool):
            try:
                value = private_bytes(path.with_suffix('.canonical-ack.json'), 4096)
            except FileNotFoundError:
                return None
            result = decode_receipt(value, key, backend='canonical', accounts=self.accounts)
            if hashlib.sha256(private_bytes(path, MAX_RAW)).hexdigest() != result['source_key']:
                raise ReconciliationRequired('Local canonical receipt differs from archived original')
            return result

    def get_receipt(self, key):
        local = self.local(key)
        remote = read_receipt(self.client, key, backend='canonical', accounts=self.accounts)
        if local is not None and remote is not None and local != remote:
            raise ReconciliationRequired('Conflicting local and upstream canonical receipts')
        return remote

    def put_receipt(self, key, value):
        # The coordinator holds ownership and verifies mailbox evidence before
        # calling this method. Receipt validation alone never authorizes delivery.
        value = decode_receipt(json.dumps(value).encode(), key,
                               backend='canonical', accounts=self.accounts)
        local = self.local(key)
        remote = self.get_receipt(key)
        if (local is not None and local != value) or (remote is not None and remote != value):
            raise ReconciliationRequired('Existing canonical receipt cannot be overwritten')
        raw = private_bytes(self.path(key), MAX_RAW)
        if (hashlib.sha256(raw).hexdigest() != value['source_key']
                or self.get_value(key) != raw
                or self.get_metadata(key).get('envelopeTo') != value['recipient']):
            raise ReconciliationRequired('Archive differs from canonical receipt')
        if remote is None:
            self.client.put_receipt(key, value)

    def save_local_receipt(self, key, value):
        # Also called when a previous upstream write succeeded but its response
        # or subsequent local receipt save was lost. Fresh IMAP proof is required
        # by the coordinator on every retry, including this recovery path.
        value = decode_receipt(json.dumps(value).encode(), key,
                               backend='canonical', accounts=self.accounts)
        local = self.local(key)
        if local is not None and local != value:
            raise ReconciliationRequired('Conflicting local canonical receipt')
        if self.get_receipt(key) != value:
            raise ReconciliationRequired('Upstream canonical receipt not yet confirmed')
        save_receipt(self.path(key).with_suffix('.canonical-ack.json'), value)
