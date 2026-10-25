#!/usr/bin/env bash
# Repair only the duplicated RFC 2047 wrapper in the installed legacy client.
set -euo pipefail
if [[ "${1:-}" != "--check" && "$EUID" -ne 0 ]]; then
  echo 'Run with --check for read-only review, or as root to apply the tested one-line fix.' >&2
  exit 1
fi
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != '--check' ) ]]; then
  echo 'Usage: fix-installed-subject.sh [--check]' >&2
  exit 1
fi
python3 - "${1:-apply}" <<'PY'
import ast
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile

target = Path('/usr/local/share/mailbridge/mailbridge.py')
info = target.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022:
    raise SystemExit('Installed client must be a regular file without group/other write access')
original = target.read_bytes()
old = b"'X-Mailbridge-Subject': '=?UTF-8?B?' + encoded_subject + '?='}"
new = b"'X-Mailbridge-Subject': encoded_subject}"
if old not in original and original.count(new) == 1:
    print('Installed subject formatting is already corrected; no files changed.')
    raise SystemExit(0)
if original.count(old) != 1:
    raise SystemExit('Unexpected installed client version; manual review required, no files changed')
candidate = original.replace(old, new, 1)
ast.parse(candidate)
print('Before SHA-256: ' + hashlib.sha256(original).hexdigest())
print('After SHA-256:  ' + hashlib.sha256(candidate).hexdigest())
if sys.argv[1] == '--check':
    print('CHECK ONLY: the installed client needs the one-line subject fix.')
    raise SystemExit(0)
if os.geteuid() != 0 or info.st_uid != 0:
    raise SystemExit('Root execution and root-owned installed client are required')
backup = Path(tempfile.mkdtemp(prefix='mailbridge-subject-', dir='/var/backups'))
fd = os.open(backup / 'mailbridge.py', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'wb') as output:
    output.write(original); output.flush(); os.fsync(output.fileno())
directory = os.open(backup, os.O_RDONLY | os.O_DIRECTORY)
os.fsync(directory); os.close(directory)
parent = os.open(backup.parent, os.O_RDONLY | os.O_DIRECTORY)
os.fsync(parent); os.close(parent)
fd, temporary = tempfile.mkstemp(prefix='.subject-fix-', dir=target.parent)
try:
    with os.fdopen(fd, 'wb') as output:
        output.write(candidate); output.flush(); os.fsync(output.fileno())
    os.chmod(temporary, info.st_mode & 0o777)
    os.chown(temporary, info.st_uid, info.st_gid)
    current = target.lstat()
    if ((current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns,
         current.st_uid, current.st_gid, current.st_mode) !=
        (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
         info.st_uid, info.st_gid, info.st_mode) or target.read_bytes() != original):
        raise SystemExit('Installed client changed during review; no replacement performed')
    os.replace(temporary, target)
    parent = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    os.fsync(parent); os.close(parent)
finally:
    if os.path.exists(temporary): os.unlink(temporary)
print('Corrected installed subject formatting. No token, service, relay or routing settings changed.')
print('Private rollback copy: ' + str(backup / 'mailbridge.py'))
PY
