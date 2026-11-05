"""Synthetic-wired canonical ingress coordinator and proposed v2 acknowledgment.

No active production configuration. Both importers must participate in the
owner gate. `screening` must enforce trusted gateway policy independently of the
legacy decoded-body importer. Harness callbacks are not production authorization.
"""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3

from fetch_inbound import KEY
from mailbox_delivery import deliver, ReconciliationRequired, MAX_RAW, private_file
from mailbox_ingress_owner import writer
from mailbox_migration_manifest import canonical
from mailbox_reconcile import locate


class Held(RuntimeError):
    pass


def receive(ownership, journal, key, recipient, raw, *, archive, screening, lmtp, imap):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError('Use an exact pending archive key')
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_RAW:
        raise ValueError('Use original MIME bytes')
    journal = Path(journal)
    sha = hashlib.sha256(raw).hexdigest()
    source = 'archive-sha256:' + sha
    with writer(ownership, recipient, 'canonical'):
        if archive.get_value(key) != raw:
            raise ReconciliationRequired('Local and upstream original differ')
        metadata = archive.get_metadata(key)
        if not isinstance(metadata, dict) or metadata.get('envelopeTo') != recipient:
            raise ReconciliationRequired('Archive recipient does not match the owned account')
        metadata_binding = canonical(metadata)
        sender = metadata.get('envelopeFrom')
        if not isinstance(sender, str):
            raise ValueError('Explicit archived envelope sender required')
        decision = screening(raw, metadata)
        if decision != 'eligible':
            raise Held('Gateway screening did not approve canonical delivery')
        prior = archive.get_receipt(key)
        db_path = journal / 'delivery.sqlite'
        if prior is not None and not db_path.exists():
            raise ReconciliationRequired('Upstream receipt without matching journal requires recovery')
        if prior is not None:
            # A receipt is not permission to resend. Locate the original journal
            # row first; any incompatible schema/identity is held before LMTP.
            os.close(private_file(db_path, create=False))
            with closing(sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)) as db:
                existing = db.execute('SELECT delivery_id FROM deliveries WHERE source_id=? AND recipient=?',
                                      (source, recipient)).fetchone()
            if existing is None or prior != receipt(key, sha, recipient, existing[0]):
                raise ReconciliationRequired('Conflicting upstream receipt; no delivery attempted')
        deliver(journal, source, sender, recipient, raw, connect=lmtp)
        with closing(sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)) as db:
            row = db.execute('SELECT sender,digest,raw,state,delivery_id,delivery_method,placement '
                             'FROM deliveries WHERE source_id=? AND recipient=?', (source, recipient)).fetchone()
        if (row is None or row[:4] != (sender, sha, raw, 'delivered')
                or not isinstance(row[4], str) or not re.fullmatch(r'[0-9a-f]{32}', row[4])
                or row[5:] != ('lmtp', None)):
            raise ReconciliationRequired('Durable canonical journal proof differs')
        with imap(recipient) as client:
            evidence = locate(client, row[4], raw)
        # Recheck upstream inputs after mailbox verification. A change must not
        # acknowledge a different message or envelope based on cached evidence.
        if (archive.get_value(key) != raw
                or canonical(archive.get_metadata(key)) != metadata_binding):
            raise ReconciliationRequired('Upstream evidence changed before acknowledgment')
        result = receipt(key, sha, recipient, row[4])
        current = archive.get_receipt(key)
        if current is not None and current != result:
            raise ReconciliationRequired('Conflicting receipt appeared before acknowledgment')
        if current is None:
            archive.put_receipt(key, result)
        if hasattr(archive, 'save_local_receipt'):
            archive.save_local_receipt(key, result)
        return {'receipt': result, 'evidence': evidence}


def receipt(key, sha, recipient, marker):
    return {'version': 2, 'backend': 'dovecot', 'state': 'mailbox-verified',
            'key': key, 'source_key': sha, 'recipient': recipient,
            'source_id': 'archive-sha256:' + sha, 'delivery_id': marker}
