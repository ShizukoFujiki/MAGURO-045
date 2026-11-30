"""Private cooperating-writer gate for a future ingress cutover. Not live wiring."""
from contextlib import contextmanager
import fcntl
import json
import os
import re
import uuid

from import_eml import ADDRESS
from mailbox_inventory import Reader, directory


class OwnershipRequired(RuntimeError):
    pass


@contextmanager
def locked(root):
    with directory(root) as fd:
        lock = os.open('ownership.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                       0o600, dir_fd=fd)
        try:
            from mailbox_inventory import checked
            checked(os.fstat(lock))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise OwnershipRequired('Ingress writer or ownership transition is busy') from None
            yield fd
        finally:
            os.close(lock)


def read(fd):
    return validate(Reader().obj(fd, 'ownership.json'))


def validate(value):
    if not isinstance(value, dict):
        raise OwnershipRequired('Invalid ownership checkpoint')
    if (set(value) != {'version', 'generation', 'accounts'} or type(value['version']) is not int
            or value['version'] != 1 or type(value['generation']) is not int
            or value['generation'] < 0 or not isinstance(value['accounts'], dict)
            or not value['accounts'] or len(value['accounts']) > 100):
        raise OwnershipRequired('Invalid ownership checkpoint')
    for account, state in value['accounts'].items():
        if (not ADDRESS.fullmatch(account) or not isinstance(state, dict)
                or set(state) != {'owner', 'checkpoint_sha256'}
                or state['owner'] not in ('legacy', 'paused', 'canonical')
                or (state['checkpoint_sha256'] is not None and
                    (not isinstance(state['checkpoint_sha256'], str)
                     or not re.fullmatch(r'[0-9a-f]{64}', state['checkpoint_sha256'])))
                or (state['owner'] == 'canonical' and state['checkpoint_sha256'] is None)):
            raise OwnershipRequired('Invalid account ownership state')
    return value


def save(fd, value):
    name = '.ownership-' + uuid.uuid4().hex
    target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(target, 'w') as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, 'ownership.json', src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass


def initialize(root, accounts):
    if (not isinstance(accounts, list) or not accounts or len(accounts) > 100
            or any(not isinstance(a, str) or len(a) > 254 or not ADDRESS.fullmatch(a) for a in accounts)
            or len(set(accounts)) != len(accounts)):
        raise ValueError('Use explicit distinct supported account addresses')
    with locked(root) as fd:
        if 'ownership.json' in os.listdir(fd):
            raise OwnershipRequired('Ownership already initialized; do not overwrite')
        value = {'version': 1, 'generation': 0,
                 'accounts': {a: {'owner': 'legacy', 'checkpoint_sha256': None} for a in sorted(accounts)}}
        save(fd, value)
        return value


def transition(root, account, expected_generation, expected_owner, new_owner, *, checkpoint_sha256=None):
    """Administrator assertion of a reviewed checkpoint, not backup verification."""
    if (expected_owner, new_owner) not in (('legacy', 'paused'), ('canonical', 'paused'),
                                         ('paused', 'legacy'), ('paused', 'canonical')):
        raise OwnershipRequired('Pause and review before changing writer')
    if new_owner == 'paused' and checkpoint_sha256 is not None:
        raise OwnershipRequired('Pause before assigning a reviewed resume checkpoint')
    if new_owner != 'paused' and (not isinstance(checkpoint_sha256, str)
                                or not re.fullmatch(r'[0-9a-f]{64}', checkpoint_sha256)):
        raise OwnershipRequired('Resuming requires an explicit reviewed checkpoint digest')
    with locked(root) as fd:
        value = read(fd)
        if (type(expected_generation) is not int or value['generation'] != expected_generation
                or account not in value['accounts'] or value['accounts'][account]['owner'] != expected_owner):
            raise OwnershipRequired('Stale or mismatched ownership transition')
        value['generation'] += 1
        value['accounts'][account] = {'owner': new_owner, 'checkpoint_sha256': checkpoint_sha256}
        save(fd, value)
        return value


@contextmanager
def writer(root, account, owner):
    """Hold the gate across delivery AND acknowledgment; no lease expiration."""
    if owner not in ('legacy', 'canonical'):
        raise OwnershipRequired('Paused is not a writer')
    with locked(root) as fd:
        value = read(fd)
        if account not in value['accounts'] or value['accounts'][account]['owner'] != owner:
            raise OwnershipRequired('This importer does not own the account')
        yield value


@contextmanager
def legacy_writer(root, account):
    """Optional until reviewed deployment; no configured root preserves legacy behavior."""
    if root is None:
        yield None
    else:
        with writer(root, account, 'legacy') as checkpoint:
            yield checkpoint


@contextmanager
def legacy_writers(root, addresses):
    """Gate one C API operation for every configured mailbox it touches.

    At least one address must identify a configured account. Unknown external
    sender/recipient addresses are ignored, but every configured account in the
    pair must still be owned by the legacy writer.
    """
    if not isinstance(root, str) or not os.path.isabs(root):
        raise OwnershipRequired('An explicit ownership checkpoint is required')
    if (not isinstance(addresses, (tuple, list, set, frozenset)) or not addresses
            or any(not isinstance(address, str) or len(address) > 254
                   or not ADDRESS.fullmatch(address) for address in addresses)):
        raise OwnershipRequired('Valid message addresses are required')
    with locked(root) as fd:
        checkpoint = read(fd)
        selected = set(addresses).intersection(checkpoint['accounts'])
        if not selected or any(checkpoint['accounts'][address]['owner'] != 'legacy'
                               for address in selected):
            raise OwnershipRequired('This mailbox is not owned by the legacy writer')
        yield checkpoint


def restore_paused(root, snapshot, expected_generation, restore_data):
    """Restore cooperating state while paused, preserving lock inode/generation.

    restore_data must restore/verify the paired data under the held gate. This
    function cannot establish backup completeness or authorize a writer resume.
    """
    snapshot = validate(snapshot)
    if not callable(restore_data) or any(s['owner'] != 'paused' for s in snapshot['accounts'].values()):
        raise OwnershipRequired('Restoring ownership requires a fully paused checkpoint')
    with locked(root) as fd:
        current = read(fd)
        if (type(expected_generation) is not int or current['generation'] != expected_generation
                or set(current['accounts']) != set(snapshot['accounts'])
                or any(s['owner'] != 'paused' for s in current['accounts'].values())):
            raise OwnershipRequired('Pause all participants before paired restore')
        restore_data()
        value = {'version': 1, 'generation': current['generation'] + 1,
                 'accounts': {a: {'owner': 'paused', 'checkpoint_sha256': None}
                              for a in sorted(current['accounts'])}}
        save(fd, value)
        return value
