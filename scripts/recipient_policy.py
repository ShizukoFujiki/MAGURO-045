"""Load explicitly approved extra inbound recipients, without following links."""
import json
import os
import re
import stat

ADDRESS = re.compile(r'[a-z0-9._+\-]+@[a-z0-9._\-]+\Z', re.ASCII)
MAX_BYTES = 65536


def load_extra_recipients(path):
    """Read a protected JSON array; malformed or unsafe configuration fails closed."""
    if not os.path.isabs(path):
        raise ValueError('recipient configuration path must be absolute')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_mode & 0o022):
            raise ValueError('recipient configuration must be a trusted, non-writable file')
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('recipient configuration is too large')
    values = json.loads(raw)
    if not isinstance(values, list) or len(values) > 1000:
        raise ValueError('recipient configuration must be an array of at most 1000 addresses')
    result = set()
    for value in values:
        if (not isinstance(value, str) or len(value) > 254 or value != value.lower()
                or not ADDRESS.fullmatch(value) or value in result):
            raise ValueError('recipient configuration contains an invalid or duplicate address')
        result.add(value)
    return result
