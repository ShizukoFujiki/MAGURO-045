"""Pure, opt-in legacy composition export. No original-MIME or delivery claim.

Callers must independently review provenance, snapshot consistency, account
ownership and folder/date policy. Absence of source_key is not proof of local
composition. This module opens no files or connections and authorizes no import.
"""
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
import hashlib
import re
from urllib.parse import quote, unquote_to_bytes

from import_eml import ADDRESS, LIMIT
from mailbox_inventory import ID
from mailbox_delivery import MAX_RAW

VERSION = 'mailbridge-local-export-v1'


def decoded(value):
    if not isinstance(value, str):
        raise ValueError('Expected percent-encoded metadata')
    text = unquote_to_bytes(value).decode('utf-8', errors='strict')
    if quote(text, safe='') != value or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError('Noncanonical or unsafe legacy metadata')
    return text


def message_id(legacy_id):
    if not isinstance(legacy_id, str) or not ID.fullmatch(legacy_id):
        raise ValueError('Invalid legacy identity')
    return f'<{legacy_id}@legacy-export.mailbridge.invalid>'


def export_record(legacy_id, metadata, body, attachment=None, *, reviewed_local=False,
                  reply_ids=None):
    """Return deterministic newly generated MIME for an explicitly reviewed record.

    Preserve original legacy addresses; account mapping belongs to a later import
    plan. Link replies only through caller-reviewed legacy-id -> RFC Message-ID
    mappings; missing targets remain explicit unresolved evidence.
    """
    mid = message_id(legacy_id)
    if reviewed_local is not True or not isinstance(metadata, dict) or 'source_key' in metadata:
        raise ValueError('Requires explicit local provenance review and no archive source key')
    for field in ('from', 'to'):
        if not isinstance(metadata.get(field), str) or not ADDRESS.fullmatch(metadata[field]):
            raise ValueError('Invalid legacy address')
    subject, filename = decoded(metadata.get('subject')), decoded(metadata.get('filename'))
    if len(subject.encode('utf-8')) > 4096 or len(filename.encode('utf-8')) > 1024:
        raise ValueError('Metadata exceeds export limits')
    if (not isinstance(body, bytes) or len(body) > LIMIT
            or (attachment is not None and (not isinstance(attachment, bytes) or len(attachment) > LIMIT))
            or bool(filename) != (attachment is not None)):
        raise ValueError('Body or attachment evidence invalid')
    body.decode('utf-8', errors='strict')
    created = metadata.get('created')
    if type(created) is not int or not 0 <= created <= 253402300799:
        raise ValueError('Invalid legacy creation time')
    reply = metadata.get('reply_to')
    if not isinstance(reply, str) or (reply and not ID.fullmatch(reply)):
        raise ValueError('Invalid legacy reply identity')
    if reply_ids is not None and not isinstance(reply_ids, dict):
        raise ValueError('Expected reviewed reply mapping')
    target = (reply_ids or {}).get(reply) if reply else None
    if target is not None and (not isinstance(target, str) or not re.fullmatch(r'<[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+>', target)):
        raise ValueError('Invalid reviewed reply Message-ID')
    m = EmailMessage(policy=SMTP)
    m['From'], m['To'], m['Subject'] = metadata['from'], metadata['to'], subject
    m['Message-ID'] = mid
    m['Date'] = format_datetime(datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=created))
    m['X-Mailbridge-Representation'] = VERSION
    m['X-Mailbridge-Legacy-ID'] = legacy_id
    m['X-Mailbridge-Body-SHA256'] = hashlib.sha256(body).hexdigest()
    if reply:
        m['X-Mailbridge-Legacy-Reply-ID'] = reply
    if target:
        m['In-Reply-To'] = target
    # Encode exact legacy UTF-8 bytes as a text MIME part, without normalizing
    # line endings or adding a newline to the decoded payload.
    m.set_type('text/plain')
    m.set_param('charset', 'utf-8')
    from email.encoders import encode_base64
    m.set_payload(body)
    encode_base64(m)
    if attachment is not None:
        m.add_attachment(attachment, maintype='application', subtype='octet-stream', filename=filename)
        seed = hashlib.sha256((mid + subject + filename).encode() + body + attachment).hexdigest()
        m.set_boundary('mailbridge-local-' + seed)
    raw = m.as_bytes()
    if len(raw) > MAX_RAW:
        raise ValueError('Generated MIME exceeds delivery limit')
    return {'version': VERSION, 'legacy_id': legacy_id, 'message_id': mid,
            'raw': raw, 'sha256': hashlib.sha256(raw).hexdigest(),
            'unresolved_reply_id': reply if reply and target is None else None,
            'delivery_authorized': False, 'original_smtp_mime': False}
