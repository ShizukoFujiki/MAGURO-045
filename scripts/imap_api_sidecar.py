#!/usr/bin/env python3
"""HTTP adapter exposing isolated Dovecot read and draft operations to Mailbridge clients."""
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import imaplib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import ssl
import sys
import secrets
import subprocess
import threading
from typing import NamedTuple
from urllib.parse import quote, unquote, urlsplit

from import_eml import ALLOWED_RECIPIENTS, HTMLText, mailbox_for_recipient, parse_eml

PROJECT = Path(__file__).resolve().parents[1]
BASE = Path(os.environ.get('MAILBRIDGE_DOVECOT_RUNTIME', PROJECT / '.runtime/dovecot-sidecar'))
API_TOKEN = Path(os.environ.get('MAILBRIDGE_API_TOKEN_FILE', PROJECT / '.runtime/server.token'))
ADDRESS = os.environ.get('MAILBRIDGE_IMAP_ACCOUNT', 'pilot-test@hymecymeyseh.fun').lower()
IMAP_HOST = os.environ.get('MAILBRIDGE_IMAP_HOST', '127.0.0.1')
IMAP_TLS_NAME = os.environ.get('MAILBRIDGE_IMAP_TLS_NAME', 'localhost')
IMAP_PASSWORD_FILE = Path(os.environ.get('MAILBRIDGE_IMAP_PASSWORD_FILE', BASE / 'pilot-password'))
IMAP_CA_FILE = Path(os.environ.get('MAILBRIDGE_IMAP_CA_FILE', BASE / 'certs/server.pem'))
OUTBOUND_ENABLED = False
SENDMAIL_PATH = Path(os.environ.get('MAILBRIDGE_SENDMAIL_PATH', '/usr/sbin/sendmail'))
DELIVERY_LOCK = threading.Lock()


def configured_port(variable, default, minimum=1):
    try:
        value = int(os.environ.get(variable, default))
    except (TypeError, ValueError):
        raise RuntimeError(variable + ' must be an integer TCP port') from None
    if not minimum <= value <= 65535:
        raise RuntimeError(variable + f' must be between {minimum} and 65535')
    return value


IMAPS_PORT = configured_port('MAILBRIDGE_IMAPS_PORT', 19993)
HTTP_PORT = configured_port('MAILBRIDGE_IMAP_API_PORT', 8789, minimum=1024)
ID_RE = re.compile(r'[a-f0-9]{32}\Z')
ADDRESS_RE = re.compile(r'[a-z0-9._+\-]+@[a-z0-9.\-]+\Z')
ALIASES = frozenset()
MAX_ATTACHMENTS = 16
MAX_ATTACHMENT_BYTES = 16 * 1024 * 1024


class MailboxLocation(NamedTuple):
    folder: str
    select_arg: bytes
    validity: str
    uid: str


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection((IMAP_HOST, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=IMAP_TLS_NAME)


def connect_mailbox():
    password = read_private_file(IMAP_PASSWORD_FILE, 'IMAP password')
    if not password:
        raise RuntimeError('IMAP password file is empty')
    context = ssl.create_default_context(cafile=str(IMAP_CA_FILE))
    client = LocalTLS('localhost', IMAPS_PORT, ssl_context=context, timeout=10)
    try:
        client.login(ADDRESS, password)
    except Exception:
        client.logout()
        raise
    return client


def read_private_file(path, label, limit=4096):
    """Read a private secret file without following symlinks or trusting stale metadata."""
    flags = (os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
             | getattr(os, 'O_NONBLOCK', 0))
    try:
        fd = os.open(path, flags)
    except OSError:
        raise RuntimeError(label + ' file is unavailable') from None
    try:
        info = os.fstat(fd)
        mode = stat.S_IMODE(info.st_mode)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or mode not in (0o400, 0o600)):
            raise RuntimeError(label + ' file must be regular, owned by this user, and mode 0400 or 0600')
        if info.st_size > limit:
            raise RuntimeError(label + ' file exceeds the size limit')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            raw = source.read(limit + 1)
        if len(raw) > limit:
            raise RuntimeError(label + ' file exceeds the size limit')
        try:
            return raw.decode('utf-8').strip()
        except UnicodeDecodeError:
            raise RuntimeError(label + ' file is not valid UTF-8') from None
    finally:
        os.close(fd)


def validate_aliases(value, account):
    """Validate comma-separated aliases explicitly assigned to one mailbox."""
    if not isinstance(value, str):
        raise ValueError('MAILBRIDGE_IMAP_ALIASES must be a comma-separated address list')
    aliases = [item.strip() for item in value.split(',') if item.strip()]
    if len(aliases) != len(set(aliases)):
        raise ValueError('MAILBRIDGE_IMAP_ALIASES contains a duplicate address')
    if any(address != address.lower() or not ADDRESS_RE.fullmatch(address)
           or address not in ALLOWED_RECIPIENTS or address == account
           or (mailbox_for_recipient(address) != address
               and mailbox_for_recipient(address) != account)
           for address in aliases):
        raise ValueError('MAILBRIDGE_IMAP_ALIASES contains an unsupported address')
    return frozenset(aliases)


def owns_address(address):
    return address == ADDRESS or address in ALIASES


def uidvalidity(client):
    response = client.response('UIDVALIDITY')[1]
    if not response or not response[0]:
        raise RuntimeError('Dovecot did not provide UIDVALIDITY')
    return response[0].decode('ascii')


def message_id(folder, validity, uid):
    source = f'mailbridge-imap-v1\0{ADDRESS}\0{folder}\0{validity}\0{uid}'.encode()
    return hashlib.sha256(source).hexdigest()[:32]


def mailbox_state_priority(folder):
    # Draft updates append snapshots with the same stable pilot ID. Once a
    # submission advances, the state folder must take precedence over those
    # older Drafts copies regardless of IMAP LIST ordering.
    return {'Drafts': 1, 'Outbox': 2, 'Sent': 3}.get(folder, 0)


def mailbox_index(client):
    rows = {}
    for select_arg in listed_mailboxes(client):
        folder = mailbox_display_name(select_arg)
        status, _ = client.select(select_arg, readonly=True)
        if status != 'OK':
            raise RuntimeError('Dovecot mailbox selection failed during message listing')
        validity = uidvalidity(client)
        status, result = client.uid('SEARCH', None, 'ALL')
        if status != 'OK' or not result:
            continue
        uids = [uid.decode('ascii') for uid in result[0].split()]
        status, headers = client.uid(
            'FETCH', '1:*', '(UID BODY.PEEK[HEADER.FIELDS (X-Mailbridge-Pilot-ID)])')
        if status != 'OK':
            raise RuntimeError('Dovecot pilot ID header lookup failed')
        pilot_ids = {}
        for header_row in headers:
            if (not isinstance(header_row, tuple) or not isinstance(header_row[0], bytes)
                    or not isinstance(header_row[1], bytes)):
                continue
            uid_match = re.search(rb'\bUID\s+([0-9]+)\b', header_row[0])
            if not uid_match:
                continue
            uid_text = uid_match.group(1).decode('ascii')
            match = re.search(rb'(?im)^X-Mailbridge-Pilot-ID:\s*([a-f0-9]{32})\s*$',
                              header_row[1])
            if match:
                pilot_ids[uid_text] = match.group(1).decode('ascii')
            else:
                pilot_ids[uid_text] = None
        for uid_text in uids:
            if uid_text not in pilot_ids:
                # A concurrent delete can make a SEARCH result vanish before FETCH.
                continue
            key = pilot_ids[uid_text] or message_id(folder, validity, uid_text)
            location = MailboxLocation(folder, select_arg, validity, uid_text)
            existing = rows.get(key)
            if existing is None:
                rows[key] = location
            elif existing.folder == folder:
                # Repeated draft snapshots in one folder use the newest UID.
                if int(uid_text) > int(existing.uid):
                    rows[key] = location
            elif (mailbox_state_priority(folder) > 0
                  and mailbox_state_priority(existing.folder) > 0):
                if mailbox_state_priority(folder) > mailbox_state_priority(existing.folder):
                    rows[key] = location
            else:
                raise RuntimeError('Duplicate pilot message identity across mailboxes')
    return rows


def mailbox_display_name(token):
    """Decode an IMAP LIST mailbox astring for display and stable IDs."""
    if token.startswith(b'"'):
        if not token.endswith(b'"'):
            raise RuntimeError('Dovecot returned an invalid quoted mailbox name')
        token = re.sub(rb'\\([\\"])', rb'\1', token[1:-1])
    try:
        encoded = token.decode('ascii')
    except UnicodeDecodeError:
        raise RuntimeError('Dovecot returned a non-ASCII mailbox token') from None

    # IMAP modified UTF-7: ampersand introduces a Base64 encoded UTF-16BE
    # sequence, with comma replacing slash and '-' terminating the sequence.
    def decode_match(match):
        payload = match.group(1)
        if not payload:
            return '&'
        import base64
        try:
            data = base64.b64decode(payload.replace(',', '/') + '=' * ((-len(payload)) % 4))
            return data.decode('utf-16-be')
        except (ValueError, UnicodeDecodeError):
            raise RuntimeError('Dovecot returned invalid modified UTF-7 mailbox data') from None

    return re.sub(r'&([A-Za-z0-9+,]*)-', decode_match, encoded)


def listed_mailboxes(client):
    """Return raw IMAP mailbox astring tokens for every selectable mailbox."""
    status, rows = client.list()
    if status != 'OK' or not rows:
        raise RuntimeError('Dovecot mailbox listing failed')
    response = re.compile(
        rb'^\((?P<flags>[^()]*)\)[ \t]+(?:NIL|"(?:\\.|[^"\\])*")[ \t]+'
        rb'(?P<mailbox>"(?:\\.|[^"\\])*"|[^\s]+)[ \t]*$')
    result = []
    seen = set()
    for row in rows:
        if not isinstance(row, bytes):
            raise RuntimeError('Dovecot returned an unsupported mailbox listing')
        match = response.fullmatch(row)
        if not match:
            # Do not silently omit a mailbox: that could turn a retry into a
            # duplicate if the already-imported message was moved there.
            raise RuntimeError('Dovecot returned an unsupported mailbox listing')
        flags = set(match.group('flags').split())
        if b'\\Noselect' in flags or b'\\NonExistent' in flags:
            continue
        mailbox = match.group('mailbox')
        if mailbox not in seen:
            seen.add(mailbox)
            result.append(mailbox)
    if not result:
        raise RuntimeError('Dovecot has no selectable mailboxes')
    return result


def find_imported_source(client, source_key):
    found = []
    for mailbox in listed_mailboxes(client):
        if client.select(mailbox, readonly=True)[0] != 'OK':
            raise RuntimeError('Dovecot mailbox selection failed during source-key search')
        status, rows = client.uid('SEARCH', None, 'HEADER', 'X-Mailbridge-Source-Key', source_key)
        if status != 'OK':
            raise RuntimeError('Dovecot source-key verification failed')
        uids = rows[0].split() if rows and rows[0] else []
        for uid in uids:
            status, headers = client.uid(
                'FETCH', uid.decode('ascii'),
                '(BODY.PEEK[HEADER.FIELDS (X-Mailbridge-Pilot-ID X-Mailbridge-Source-Key)])')
            if status != 'OK':
                raise RuntimeError('Dovecot source-key verification failed')
            for row in headers:
                if not isinstance(row, tuple) or not isinstance(row[1], bytes):
                    continue
                message = BytesParser(policy=policy.default).parsebytes(row[1])
                stored_source = message.get_all('X-Mailbridge-Source-Key', [])
                stored_ids = message.get_all('X-Mailbridge-Pilot-ID', [])
                if stored_source and str(stored_source[0]).strip() == source_key:
                    if not stored_ids or not ID_RE.fullmatch(str(stored_ids[0]).strip()):
                        raise RuntimeError('Dovecot source match has no valid stable message ID')
                    found.append(str(stored_ids[0]).strip())
    if len(found) > 1:
        raise RuntimeError('Multiple Dovecot messages claim the same source key')
    return found[0] if found else None


def append_imported_raw(client, raw, recipient, source_key):
    message_id = hashlib.sha256(
        f'mailbridge-dovecot-import-v1\0{ADDRESS}\0{source_key}'.encode()).hexdigest()[:32]
    prefix = (f'X-Mailbridge-Pilot-ID: {message_id}\r\n'
              f'X-Mailbridge-Source-Key: {source_key}\r\n'
              f'X-Mailbridge-Envelope-To: {recipient}\r\n').encode('ascii')
    status, detail = client.append('INBOX', None, None, prefix + raw)
    if status != 'OK':
        raise RuntimeError('Dovecot refused inbound append: ' + str(detail)[:160])
    return message_id


def fetch_raw(client, folder, uid):
    if client.select(folder, readonly=True)[0] != 'OK':
        raise KeyError('Folder not found')
    # BODY.PEEK avoids setting \\Seen during metadata/listing requests.
    status, rows = client.uid('FETCH', uid, '(BODY.PEEK[] INTERNALDATE)')
    if status != 'OK':
        raise RuntimeError('Dovecot fetch failed')
    for row in rows:
        if isinstance(row, tuple) and isinstance(row[1], bytes):
            return row[1], row[0]
    raise KeyError('Message not found')


def mark_seen(client, folder, uid):
    if client.select(folder)[0] != 'OK':
        raise KeyError('Folder not found')
    status, detail = client.uid('STORE', uid, '+FLAGS.SILENT', r'(\Seen)')
    if status != 'OK':
        raise RuntimeError('Dovecot could not update the read flag: ' + str(detail)[:120])


def is_seen(client, folder, uid):
    if client.select(folder, readonly=True)[0] != 'OK':
        raise KeyError('Folder not found')
    status, rows = client.uid('FETCH', uid, '(FLAGS)')
    if status != 'OK':
        raise RuntimeError('Dovecot could not read message flags')
    for row in rows:
        value = row[0] if isinstance(row, tuple) else row
        if isinstance(value, bytes):
            match = re.search(rb'\bFLAGS\s+\(([^)]*)\)', value)
            if match:
                return b'\\Seen' in match.group(1).split()
    raise RuntimeError('Dovecot returned no message flags')


def move_to_junk(client, mid):
    location = mailbox_index(client).get(mid)
    if not location:
        raise KeyError('Message not found')
    folder, select_arg, _, uid = location
    if folder == 'Junk':
        return
    if folder != 'INBOX':
        raise PermissionError('Only inbox messages can be moved to Junk')
    move_message(client, select_arg, uid, 'Junk')


def move_to_trash(client, mid):
    location = mailbox_index(client).get(mid)
    if not location:
        raise KeyError('Message not found')
    folder, select_arg, _, uid = location
    if folder == 'Trash':
        return
    move_message(client, select_arg, uid, 'Trash')


def ensure_folder(client, folder):
    status, _ = client.select(folder)
    if status == 'OK':
        return
    status, detail = client.create(folder)
    if status != 'OK' and b'already exists' not in b' '.join(detail or []):
        raise RuntimeError('Dovecot could not create mailbox folder ' + folder)
    if client.select(folder)[0] != 'OK':
        raise RuntimeError('Dovecot mailbox folder is unavailable: ' + folder)


def move_message(client, source, uid, destination):
    ensure_folder(client, destination)
    if client.select(source)[0] != 'OK':
        raise RuntimeError('Dovecot source folder is unavailable: ' + source)
    status, detail = client.uid('MOVE', uid, destination)
    if status != 'OK':
        raise RuntimeError('Dovecot could not move the message: ' + str(detail)[:120])


def delivery_state(client, mid):
    location = mailbox_index(client).get(mid)
    if not location:
        raise KeyError('Message not found')
    folder = location.folder
    if folder == 'Sent':
        return 'queued'
    if folder == 'Outbox':
        return 'attempted'
    if folder == 'Drafts':
        return 'not_submitted'
    raise PermissionError('Only a saved draft can be submitted')


def submit_draft(client, mid, sender, recipient, subject, filename):
    if not OUTBOUND_ENABLED:
        raise PermissionError('Internet submission is disabled for this adapter')
    if not owns_address(sender) or not ADDRESS_RE.fullmatch(recipient):
        raise PermissionError('Sender is not owned by this mailbox')
    location = mailbox_index(client).get(mid)
    if not location:
        raise KeyError('Message not found')
    folder, select_arg, _, uid = location
    if folder == 'Sent':
        raise FileExistsError('Delivery already queued; check delivery-status before retrying')
    if folder == 'Outbox':
        raise FileExistsError('Delivery already attempted; check delivery-status before retrying')
    if folder != 'Drafts':
        raise PermissionError('Only a saved draft can be submitted')
    raw, _ = fetch_raw(client, select_arg, uid)
    message = BytesParser(policy=policy.default).parsebytes(raw)
    from_headers = message.get_all('From', [])
    to_headers = message.get_all('To', [])
    if (len(from_headers) != 1 or len(from_headers[0].addresses) != 1
            or from_headers[0].addresses[0].addr_spec.lower() != sender
            or len(to_headers) != 1 or len(to_headers[0].addresses) != 1
            or to_headers[0].addresses[0].addr_spec.lower() != recipient
            or len(message.get_all('X-Mailbridge-Pilot-ID', [])) != 1
            or str(message['X-Mailbridge-Pilot-ID']).strip() != mid):
        raise ValueError('Draft sender, recipient, or identity does not match the submission')
    stored_subject = str(message['Subject']) if message['Subject'] else ''
    expected_subject = str(make_header(decode_header(subject)))
    if stored_subject != expected_subject:
        raise ValueError('Draft subject does not match the submission')
    metadata, _, attachments = parse_message(raw)
    expected_filename = filename
    stored_filename = unquote(metadata.get('filename', ''))
    if (expected_filename != stored_filename
            or (bool(expected_filename) != bool(attachments))):
        raise ValueError('Draft attachments do not match the submission')

    # Keep Mailbridge's identity and inbound-routing metadata on the mailbox
    # copy, but do not disclose pilot headers to an external recipient.
    for header in ('X-Mailbridge-Pilot-ID', 'X-Mailbridge-Source-Key',
                   'X-Mailbridge-Envelope-To'):
        if header in message:
            del message[header]
    outbound_raw = message.as_bytes(policy=policy.SMTP)

    # Moving to Outbox commits the one-shot attempt state before invoking Postfix.
    move_message(client, 'Drafts', uid, 'Outbox')
    outbox = mailbox_index(client).get(mid)
    if not outbox or outbox[0] != 'Outbox':
        raise RuntimeError('Draft was moved but its Outbox state could not be verified')
    status, _, _, outbox_uid = outbox
    try:
        queued = subprocess.run([str(SENDMAIL_PATH), '-i', '-f', sender, recipient],
                                input=outbound_raw, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError('Postfix did not confirm queue acceptance; delivery remains attempted') from None
    if queued.returncode != 0:
        raise RuntimeError('Postfix did not confirm queue acceptance; delivery remains attempted')
    move_message(client, 'Outbox', outbox_uid, 'Sent')
    sent = mailbox_index(client).get(mid)
    if not sent or sent[0] != 'Sent':
        raise RuntimeError('Postfix accepted the message but Sent state could not be verified')
    return 'queued'


def draft_location(client, draft_id):
    if client.select('Drafts')[0] != 'OK':
        raise RuntimeError('Dovecot Drafts folder is unavailable')
    status, rows = client.uid('SEARCH', None, 'HEADER', 'X-Mailbridge-Pilot-ID', draft_id)
    if status != 'OK' or not rows or not rows[0]:
        return None
    return rows[0].split()[-1].decode('ascii')


def append_draft(client, draft_id, sender, recipient, subject, body, filename=None, attachment=None,
                 attachments=None):
    message = EmailMessage(policy=policy.SMTP)
    message['From'] = sender
    message['To'] = recipient
    message['Subject'] = subject
    message['X-Mailbridge-Pilot-ID'] = draft_id
    message.set_content(body)
    if attachments is None:
        attachments = [(filename or 'attachment.bin', attachment)] if attachment is not None else []
    total = 0
    if len(attachments) > MAX_ATTACHMENTS:
        raise ValueError('Draft exceeds the 16 attachment API limit')
    for name, payload in attachments:
        total += len(payload)
        if total > MAX_ATTACHMENT_BYTES:
            raise ValueError('Draft exceeds the 16 MiB combined attachment API limit')
        message.add_attachment(payload, maintype='application', subtype='octet-stream',
                               filename=name or 'attachment.bin')
    # The folder is the draft state; the bundled Dovecot build rejects \Draft as
    # an APPEND system flag, so do not set a flag it does not support.
    status, detail = client.append('Drafts', None, None, message.as_bytes())
    if status != 'OK':
        raise RuntimeError('Dovecot refused draft append: ' + str(detail)[:160])


def replace_draft_attachment(client, draft_id, index, attachment, filename):
    uid = draft_location(client, draft_id)
    if uid is None:
        raise KeyError('Draft not found')
    raw, _ = fetch_raw(client, 'Drafts', uid)
    original = BytesParser(policy=policy.default).parsebytes(raw)
    _, body_bytes, attachments = parse_message(raw)
    body = body_bytes.decode('utf-8', errors='replace')
    if index < len(attachments):
        attachments[index] = (filename or attachments[index][0], attachment)
    elif index == len(attachments) and index < MAX_ATTACHMENTS:
        attachments.append((filename or 'attachment.bin', attachment))
    else:
        raise KeyError('Attachment index is out of sequence')
    append_draft(client, draft_id, str(original['From']), str(original['To']),
                 str(original['Subject']), body, attachments=attachments)
    # This pilot Dovecot build rejects the standard Deleted system flag. Keep
    # the prior version in Drafts; mailbox_index returns the newest UID for the
    # stable pilot ID, so readers see the replacement without destructive IMAP
    # operations. Cleanup can be added after the server's flag policy is fixed.


def parse_message(raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    envelope_to_headers = message.get_all('X-Mailbridge-Envelope-To', [])
    if envelope_to_headers:
        recipient = str(envelope_to_headers[0]).strip().lower()
        source_headers = message.get_all('X-Mailbridge-Source-Key', [])
        if not source_headers or not re.fullmatch(r'[a-f0-9]{64}', str(source_headers[0]).strip()):
            raise ValueError('Imported Dovecot message has invalid source metadata')
        parsed = parse_eml(raw, recipient)
        date = None
        if message['Date']:
            try:
                date = parsedate_to_datetime(str(message['Date']))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                date = None
        if date is None:
            date = datetime.fromtimestamp(0, timezone.utc)
        metadata = {
            'from': parsed['from'],
            'to': parsed['to'],
            'subject': quote(parsed['subject'], safe=''),
            'created': int(date.timestamp()),
            'filename': quote(parsed['filename'], safe=''),
            'reply_to': '',
            'source_key': str(source_headers[0]).strip(),
        }
        return metadata, parsed['body'], parsed['attachments']

    def address(name):
        header = message[name]
        return header.addresses[0].addr_spec.lower() if header and header.addresses else ''
    subject = str(message['Subject']) if message['Subject'] else ''
    date = None
    if message['Date']:
        try:
            date = parsedate_to_datetime(str(message['Date']))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError, OverflowError):
            date = None
    if date is None:
        date = datetime.fromtimestamp(0, timezone.utc)
    body = []
    html = []
    attachments = []
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if filename is not None or part.get_content_disposition() == 'attachment':
            if len(attachments) >= MAX_ATTACHMENTS:
                raise ValueError('Message exceeds the 16 attachment API limit')
            payload = part.get_payload(decode=True) or b''
            if sum(len(data) for _, data in attachments) + len(payload) > MAX_ATTACHMENT_BYTES:
                raise ValueError('Message exceeds the 16 MiB combined attachment API limit')
            attachments.append((str(filename or f'attachment-{len(attachments) + 1}'), payload))
            continue
        if part.get_content_type().lower() not in ('text/plain', 'text/html'):
            continue
        try:
            text = str(part.get_content())
        except (LookupError, UnicodeError):
            text = (part.get_payload(decode=True) or b'').decode('utf-8', errors='replace')
        (body if part.get_content_type().lower() == 'text/plain' else html).append(text)
    html_text = ''
    if html:
        converter = HTMLText()
        converter.feed('\n'.join(html))
        converter.close()
        html_text = converter.text()
    text = '\n'.join(body)
    if not text.strip():
        text = html_text
    elif html_text:
        # Preserve safe HTTP(S) destinations from HTML-only buttons in the
        # terminal view, even when the email also has a plain-text part.
        links = re.findall(r'https?://[^\s<>]+', html_text, flags=re.IGNORECASE)
        missing = [link for link in links if link not in text]
        if missing:
            text += '\n' + '\n'.join(missing)
    metadata = {
        'from': address('From'),
        'to': address('To'),
        'subject': quote(subject, safe=''),
        'created': int(date.timestamp()),
        'filename': quote(attachments[0][0], safe='') if attachments else '',
        'reply_to': '',
    }
    return metadata, text.encode('utf-8'), attachments


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        # Keep message IDs and mailbox activity out of shared service logs.
        return

    def respond(self, status, content_type, data):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Connection', 'close')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, detail):
        self.respond(status, 'text/plain; charset=utf-8', (detail + '\n').encode())

    def authorized(self):
        try:
            token = read_private_file(API_TOKEN, 'API token')
        except (OSError, RuntimeError):
            return False
        if (not 32 <= len(token) <= 256 or not token.isascii()
                or any(char.isspace() for char in token)):
            return False
        supplied = self.headers.get('Authorization', '')
        expected = 'Bearer ' + token
        return (hmac.compare_digest(supplied, expected) and
                owns_address(self.headers.get('X-Mailbridge-Account', '').lower()))

    def do_GET(self):
        if not self.authorized():
            self.error(401, 'Unauthorized')
            return
        path = urlsplit(self.path).path
        if path == '/v1/health':
            health_client = None
            try:
                health_client = connect_mailbox()
                if health_client.select('INBOX', readonly=True)[0] != 'OK':
                    raise RuntimeError('Dovecot INBOX is unavailable')
                folder_names = [mailbox_display_name(mailbox)
                                for mailbox in listed_mailboxes(health_client)]
                if not any(name.casefold() == 'inbox' for name in folder_names):
                    raise RuntimeError('Dovecot mailbox listing did not include INBOX')
                features = ['addressed-mail', 'imap-readonly', 'imap-seen', 'imap-junk',
                            'imap-trash', 'imap-message-index',
                            'imap-folders', 'drafts', 'raw-inbound-import']
                if OUTBOUND_ENABLED:
                    features.append('postfix-outbound')
                if ALIASES:
                    features.append('mailbox-aliases')
                data = json.dumps({'status': 'ok', 'features': features}).encode()
                self.respond(200, 'application/json', data)
            except (imaplib.IMAP4.error, OSError, RuntimeError, ValueError) as exc:
                self.error(503, 'Dovecot pilot unavailable: ' + str(exc))
            finally:
                if health_client is not None:
                    try:
                        health_client.logout()
                    except (imaplib.IMAP4.error, OSError):
                        pass
            return
        client = None
        try:
            client = connect_mailbox()
            if path == '/v1/folders':
                names = [mailbox_display_name(mailbox) for mailbox in listed_mailboxes(client)]
                self.respond(200, 'application/json', json.dumps(names).encode())
                return
            if path == '/v1/messages':
                ids = sorted(mailbox_index(client))
                self.respond(200, 'application/json', json.dumps(ids).encode())
                return
            if path == '/v1/messages/index':
                locations = mailbox_index(client)
                by_folder = {}
                for mid, location in locations.items():
                    by_folder.setdefault(location[1], []).append((mid, location[3]))
                indexed = []
                for select_arg, messages in by_folder.items():
                    if client.select(select_arg, readonly=True)[0] != 'OK':
                        raise RuntimeError('Dovecot mailbox selection failed during metadata listing')
                    for offset in range(0, len(messages), 10):
                        batch = messages[offset:offset + 10]
                        uid_set = ','.join(uid for _, uid in batch)
                        status, fetched = client.uid('FETCH', uid_set, '(UID BODY.PEEK[] FLAGS)')
                        if status != 'OK':
                            raise RuntimeError('Dovecot metadata batch fetch failed')
                        by_uid = {}
                        for row in fetched:
                            if (not isinstance(row, tuple) or not isinstance(row[0], bytes)
                                    or not isinstance(row[1], bytes)):
                                continue
                            uid_match = re.search(rb'\bUID\s+([0-9]+)\b', row[0])
                            flags_match = re.search(rb'\bFLAGS\s+\(([^)]*)\)', row[0], re.I)
                            if uid_match:
                                by_uid[uid_match.group(1).decode('ascii')] = (row[1], bool(
                                    flags_match and b'\\Seen' in flags_match.group(1).split()))
                        for mid, uid in batch:
                            item = by_uid.get(uid)
                            if item is None:
                                # A message may disappear after mailbox_index ran.
                                continue
                            meta, _, attachments = parse_message(item[0])
                            meta.update(folder=mailbox_display_name(select_arg), seen=item[1],
                                        attachments=[quote(name, safe='') for name, _ in attachments])
                            indexed.append({'id': mid, **meta})
                self.respond(200, 'application/json', json.dumps(indexed).encode())
                return
            prefix = '/v1/messages/'
            if not path.startswith(prefix):
                self.error(404, 'Not found')
                return
            tail = path[len(prefix):]
            message, sep, resource = tail.partition('/')
            if (not ID_RE.fullmatch(message) or
                    (sep and resource not in ('metadata', 'attachment', 'attachments', 'delivery-status') and
                     not re.fullmatch(r'attachments/[0-9]{1,6}', resource))):
                self.error(404, 'Not found')
                return
            location = mailbox_index(client).get(message)
            if not location:
                self.error(404, 'Not found')
                return
            folder, select_arg, _, uid = location
            if resource == 'delivery-status' and sep:
                try:
                    state = delivery_state(client, message)
                except PermissionError:
                    self.error(409, 'Message is not an outbound draft')
                    return
                self.respond(200, 'application/json', json.dumps({'status': state}).encode())
                return
            raw, _ = fetch_raw(client, select_arg, uid)
            metadata, body, attachments = parse_message(raw)
            metadata['folder'] = folder
            metadata['seen'] = is_seen(client, select_arg, uid)
            if resource == 'metadata':
                self.respond(200, 'application/json', json.dumps(metadata).encode())
            elif resource == 'attachments':
                if not sep:
                    self.error(404, 'Not found')
                else:
                    names = [quote(name, safe='') for name, _ in attachments]
                    self.respond(200, 'application/json', json.dumps(names).encode())
            elif resource == 'attachment':
                if attachments:
                    self.respond(200, 'application/octet-stream', attachments[0][1])
                else:
                    self.error(404, 'Not found')
            elif resource and resource.startswith('attachments/'):
                index_text = resource[len('attachments/'):]
                if not index_text.isdecimal() or len(index_text) > 6:
                    self.error(404, 'Not found')
                elif int(index_text) >= len(attachments):
                    self.error(404, 'Not found')
                else:
                    self.respond(200, 'application/octet-stream', attachments[int(index_text)][1])
            elif not sep:
                self.respond(200, 'text/plain; charset=utf-8', body)
            else:
                self.error(404, 'Not found')
        except (imaplib.IMAP4.error, OSError, RuntimeError, ValueError) as exc:
            self.error(503, 'Dovecot pilot unavailable: ' + str(exc))
        finally:
            if client is not None:
                try:
                    client.logout()
                except (imaplib.IMAP4.error, OSError):
                    pass

    def do_POST(self):
        if not self.authorized():
            self.error(401, 'Unauthorized')
            return
        path = urlsplit(self.path).path
        if path == '/v1/raw-messages':
            self.import_raw_message()
            return
        seen = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/seen', path)
        if seen:
            client = None
            try:
                client = connect_mailbox()
                location = mailbox_index(client).get(seen.group(1))
                if not location:
                    self.error(404, 'Message not found')
                    return
                _, select_arg, _, uid = location
                mark_seen(client, select_arg, uid)
                self.respond(200, 'application/json', b'{"status":"seen"}')
            except KeyError:
                self.error(404, 'Message or folder not found')
            except (imaplib.IMAP4.error, OSError, RuntimeError, ValueError) as exc:
                self.error(503, 'Dovecot could not update read state: ' + str(exc))
            finally:
                if client is not None:
                    try:
                        client.logout()
                    except (imaplib.IMAP4.error, OSError):
                        pass
            return
        junk = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/junk', path)
        if junk:
            client = None
            try:
                client = connect_mailbox()
                move_to_junk(client, junk.group(1))
                self.respond(200, 'application/json', b'{"status":"junk"}')
            except KeyError:
                self.error(404, 'Message not found')
            except PermissionError as exc:
                self.error(409, str(exc))
            except (imaplib.IMAP4.error, OSError, RuntimeError, ValueError) as exc:
                self.error(503, 'Dovecot could not move message to Junk: ' + str(exc))
            finally:
                if client is not None:
                    try:
                        client.logout()
                    except (imaplib.IMAP4.error, OSError):
                        pass
            return
        trash = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/trash', path)
        if trash:
            client = None
            try:
                client = connect_mailbox()
                move_to_trash(client, trash.group(1))
                self.respond(200, 'application/json', b'{"status":"trashed"}')
            except KeyError:
                self.error(404, 'Message not found')
            except (imaplib.IMAP4.error, OSError, RuntimeError, ValueError) as exc:
                self.error(503, 'Dovecot could not move message to Trash: ' + str(exc))
            finally:
                if client is not None:
                    try:
                        client.logout()
                    except (imaplib.IMAP4.error, OSError):
                        pass
            return
        deliver = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/deliver', path)
        if deliver:
            if not OUTBOUND_ENABLED:
                self.error(409, 'Internet submission is disabled for this adapter')
                return
            if self.headers.get('Content-Length') != '0':
                self.error(400, 'Delivery request body must be empty')
                return
            sender = self.headers.get('X-Mailbridge-From', '').lower()
            recipient = self.headers.get('X-Mailbridge-To', '').lower()
            subject = self.headers.get('X-Mailbridge-Subject', '')
            filename = unquote(self.headers.get('X-Mailbridge-Filename', ''))
            client = None
            try:
                with DELIVERY_LOCK:
                    client = connect_mailbox()
                    state = submit_draft(client, deliver.group(1), sender, recipient,
                                         subject, filename)
                self.respond(202, 'application/json', json.dumps({'status': state}).encode())
            except KeyError:
                self.error(404, 'Draft not found')
            except (PermissionError, FileExistsError, ValueError) as exc:
                self.error(409, str(exc))
            except (imaplib.IMAP4.error, OSError, RuntimeError) as exc:
                self.error(502, 'Delivery attempt did not confirm queue acceptance: ' + str(exc))
            finally:
                if client is not None:
                    try:
                        client.logout()
                    except (imaplib.IMAP4.error, OSError):
                        pass
            return
        if path != '/v1/messages':
            self.error(404, 'Not found')
            return
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            if size < 0 or size > 16 * 1024 * 1024:
                self.error(413, 'Draft body must be at most 16 MiB')
                return
            sender = self.headers.get('X-Mailbridge-From', '').lower()
            recipient = self.headers.get('X-Mailbridge-To', '').lower()
            if not owns_address(sender) or not re.fullmatch(r'[a-z0-9._+\-]+@[a-z0-9.\-]+', recipient):
                self.error(400, 'Invalid pilot draft addresses')
                return
            subject = unquote(self.headers.get('X-Mailbridge-Subject', ''))
            reply = self.headers.get('X-Mailbridge-Reply-To', '')
            if len(subject.encode('utf-8')) > 330 or len(reply) > 128:
                self.error(400, 'Draft metadata exceeds limits')
                return
            body = self.rfile.read(size).decode('utf-8')
            draft_id = secrets.token_hex(16)
            client = connect_mailbox()
            try:
                append_draft(client, draft_id, sender, recipient, subject, body)
            finally:
                client.logout()
            self.respond(200, 'application/json', json.dumps({'id': draft_id}).encode())
        except (UnicodeError, ValueError, OSError, imaplib.IMAP4.error, RuntimeError) as exc:
            self.error(503, 'Could not save pilot draft: ' + str(exc))

    def import_raw_message(self):
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            if size < 0 or size > 16 * 1024 * 1024:
                self.error(413, 'Raw message must be at most 16 MiB')
                return
            recipient = self.headers.get('X-Mailbridge-Envelope-To', '').lower()
            source_key = self.headers.get('X-Mailbridge-Source-Key', '').lower()
            if not owns_address(recipient) or not ADDRESS_RE.fullmatch(recipient):
                self.error(400, 'Envelope recipient must match the configured Dovecot account')
                return
            if not re.fullmatch(r'[a-f0-9]{64}', source_key):
                self.error(400, 'Invalid source key')
                return
            raw = self.rfile.read(size)
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != source_key:
                self.error(400, 'Raw message length or source key does not match')
                return
            parse_eml(raw, recipient)
            client = connect_mailbox()
            try:
                existing = find_imported_source(client, source_key)
                if existing:
                    self.respond(200, 'application/json', json.dumps({'id': existing}).encode())
                    return
                expected = append_imported_raw(client, raw, recipient, source_key)
                stored = find_imported_source(client, source_key)
                if stored != expected:
                    raise RuntimeError('Dovecot accepted the message but readback did not verify')
            finally:
                client.logout()
            self.respond(200, 'application/json', json.dumps({'id': expected}).encode())
        except (UnicodeError, ValueError) as exc:
            self.error(400, 'Raw message rejected: ' + str(exc))
        except (OSError, imaplib.IMAP4.error, RuntimeError) as exc:
            self.error(503, 'Dovecot raw import failed: ' + str(exc))

    def do_PUT(self):
        if not self.authorized():
            self.error(401, 'Unauthorized')
            return
        path = urlsplit(self.path).path
        match = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/attachment', path)
        indexed = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/attachments/([0-9]{1,6})', path)
        if not match and not indexed:
            self.error(404, 'Not found')
            return
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            if size < 0 or size > 16 * 1024 * 1024:
                self.error(413, 'Attachment must be at most 16 MiB')
                return
            attachment = self.rfile.read(size)
            filename = unquote(self.headers.get('X-Mailbridge-Filename', '')) or 'attachment.bin'
            if len(filename) > 255:
                self.error(400, 'Attachment filename exceeds limit')
                return
            draft_id = match.group(1) if match else indexed.group(1)
            index = 0 if match else int(indexed.group(2))
            if index >= MAX_ATTACHMENTS:
                self.error(413, 'Attachment index exceeds the 16 attachment API limit')
                return
            client = connect_mailbox()
            try:
                replace_draft_attachment(client, draft_id, index, attachment, filename)
            finally:
                client.logout()
            self.respond(200, 'application/json', b'{"status":"saved"}')
        except KeyError:
            self.error(404, 'Draft not found')
        except (ValueError, OSError, imaplib.IMAP4.error, RuntimeError) as exc:
            self.error(503, 'Could not update pilot draft: ' + str(exc))


def main():
    global ALIASES, OUTBOUND_ENABLED
    if not ADDRESS_RE.fullmatch(ADDRESS):
        raise RuntimeError('MAILBRIDGE_IMAP_ACCOUNT must be a lowercase email address')
    try:
        ALIASES = validate_aliases(os.environ.get('MAILBRIDGE_IMAP_ALIASES', ''), ADDRESS)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from None
    outbound = os.environ.get('MAILBRIDGE_ENABLE_OUTBOUND', '0')
    if outbound not in ('0', '1'):
        raise RuntimeError('MAILBRIDGE_ENABLE_OUTBOUND must be 0 or 1')
    OUTBOUND_ENABLED = outbound == '1'
    if OUTBOUND_ENABLED:
        try:
            sendmail_info = SENDMAIL_PATH.stat()
        except OSError:
            raise RuntimeError('Configured sendmail executable is unavailable') from None
        if (not SENDMAIL_PATH.is_absolute() or not stat.S_ISREG(sendmail_info.st_mode)
                or not os.access(SENDMAIL_PATH, os.X_OK)):
            raise RuntimeError('Configured sendmail path must be an absolute executable file')
    try:
        if not ipaddress.ip_address(IMAP_HOST).is_loopback:
            raise RuntimeError('MAILBRIDGE_IMAP_HOST must be a loopback address')
    except ValueError:
        raise RuntimeError('MAILBRIDGE_IMAP_HOST must be a loopback IP address') from None
    if not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', IMAP_TLS_NAME):
        raise RuntimeError('MAILBRIDGE_IMAP_TLS_NAME must be a DNS name')
    if IMAPS_PORT == HTTP_PORT:
        raise RuntimeError('IMAP and API ports must be different')
    for path, label in ((API_TOKEN, 'API token'), (IMAP_PASSWORD_FILE, 'IMAP password'),
                        (IMAP_CA_FILE, 'IMAP CA certificate')):
        if label == 'IMAP CA certificate':
            try:
                info = path.lstat()
            except OSError:
                raise RuntimeError(label + ' file is unavailable') from None
            if not stat.S_ISREG(info.st_mode):
                raise RuntimeError(label + ' path must be a regular file')
            continue
        secret = read_private_file(path, label)
        if not secret:
            raise RuntimeError(label + ' file is empty')
        if label == 'API token' and (not 32 <= len(secret) <= 256
                                     or not secret.isascii()
                                     or any(char.isspace() for char in secret)):
            raise RuntimeError('API token must be 32–256 non-whitespace ASCII characters')
    server = ThreadingHTTPServer(('127.0.0.1', HTTP_PORT), Handler)
    print(f'Mailbridge IMAP adapter listening on 127.0.0.1:{HTTP_PORT} '
          f'for configured account {ADDRESS}', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError) as exc:
        print(f'Mailbridge IMAP adapter error: {exc}', file=sys.stderr)
        sys.exit(1)
