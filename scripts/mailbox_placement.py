"""Proposed archive placement and strict, timezone-independent IMAP dates.

No delivery authorization. Missing gateway time requires operator review; the
sender's Date header and the legacy import time are not substituted silently.
"""
from datetime import datetime, timedelta, timezone
import json
import re

MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MAX_EPOCH = 253402300799


def placement_json(placement):
    if (not isinstance(placement, dict)
            or set(placement) != {'folder', 'internaldate', 'date_source'}
            or (placement['date_source'], placement['folder']) not in (
                ('gateway-receivedAt', 'INBOX'), ('legacy-created', 'INBOX'),
                ('legacy-created', 'Sent'))
            or type(placement['internaldate']) is not int
            or not 0 <= placement['internaldate'] <= MAX_EPOCH):
        raise ValueError('Use explicit INBOX placement and a supported gateway timestamp')
    return json.dumps(placement, sort_keys=True, separators=(',', ':'))


def archived_placement(metadata):
    value = metadata.get('receivedAt') if isinstance(metadata, dict) else None
    if (not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value)):
        raise ValueError('Missing/unsupported gateway receipt time; manual review required')
    try:
        date = datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('Invalid gateway receipt time; manual review required') from None
    delta = date - EPOCH
    # IMAP INTERNALDATE has second precision. Fractional receipt seconds are
    # deliberately truncated, without using a floating-point/local-time clock.
    placement = {'folder': 'INBOX', 'internaldate': delta.days * 86400 + delta.seconds,
                 'date_source': 'gateway-receivedAt'}
    placement_json(placement)
    return placement


def append_date(epoch):
    if type(epoch) is not int or not 0 <= epoch <= MAX_EPOCH:
        raise ValueError('Invalid historical date')
    date = EPOCH + timedelta(seconds=epoch)
    return (f'"{date.day:02d}-{MONTHS[date.month-1]}-{date.year:04d} '
            f'{date.hour:02d}:{date.minute:02d}:{date.second:02d} +0000"')


def internaldate_epoch(description):
    values = re.findall(rb'\bINTERNALDATE\s+"([^"]+)"', description, re.I)
    if len(values) != 1:
        raise ValueError('Missing/ambiguous historical date evidence')
    match = re.fullmatch(rb' ?(\d{1,2})-([A-Za-z]{3})-(\d{4}) '
                         rb'(\d{2}):(\d{2}):(\d{2}) ([+-])(\d{2})(\d{2})', values[0])
    if match is None:
        raise ValueError('Unsupported historical date evidence')
    day, month, year, hour, minute, second, sign, tz_hour, tz_minute = match.groups()
    if int(tz_hour) > 23 or int(tz_minute) > 59:
        raise ValueError('Invalid historical date timezone')
    offset = timedelta(hours=int(tz_hour), minutes=int(tz_minute))
    if sign == b'-':
        offset = -offset
    date = datetime(int(year), MONTHS.index(month.decode().title()) + 1, int(day),
                    int(hour), int(minute), int(second), tzinfo=timezone(offset))
    delta = date.astimezone(timezone.utc) - EPOCH
    return delta.days * 86400 + delta.seconds
