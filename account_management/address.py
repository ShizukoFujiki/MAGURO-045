"""Conservative address validation for an administrator-only account prototype.

This module does not provision mailboxes or determine domain ownership.
"""
import re

_LOCAL = re.compile(r"[a-z0-9]+(?:[._+-][a-z0-9]+)*\Z", re.ASCII)
_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)


def validate_address(address, allowed_domains, existing_addresses=()):
    """Return a normalized address, or raise ValueError without side effects.

    Domains must come from trusted administrator configuration. This deliberately
    supports only a conservative subset of valid email addresses for the pilot.
    """
    if not isinstance(address, str) or not address.isascii() or address != address.strip():
        raise ValueError('invalid address')
    address = address.lower()
    if len(address) > 254 or address.count('@') != 1:
        raise ValueError('invalid address')
    local, domain = address.split('@')
    labels = domain.split('.')
    if (not 1 <= len(local) <= 64 or not _LOCAL.fullmatch(local)
            or len(domain) > 253 or len(labels) < 2
            or any(not _DOMAIN_LABEL.fullmatch(label) for label in labels)):
        raise ValueError('invalid address')
    if domain not in {item.lower() for item in allowed_domains}:
        raise ValueError('domain not allowed')
    if address in {item.lower() for item in existing_addresses}:
        raise ValueError('address already exists')
    return address
