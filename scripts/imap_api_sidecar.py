#!/usr/bin/env python3
"""HTTP adapter exposing isolated Dovecot read and draft operations to Mailbridge clients."""
from datetime import datetime, timezone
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
from urllib.parse import quote, unquote, urlsplit

from import_eml import HTMLText

PROJECT = Path(__file__).resolve().parents[1]
BASE = Path(os.environ.get('MAILBRIDGE_DOVECOT_RUNTIME', PROJECT / '.runtime/dovecot-sidecar'))
API_TOKEN = Path(os.environ.get('MAILBRIDGE_API_TOKEN_FILE', PROJECT / '.runtime/server.token'))
ADDRESS = os.environ.get('MAILBRIDGE_IMAP_ACCOUNT', 'pilot-test@hymecymeyseh.fun').lower()
IMAP_HOST = os.environ.get('MAILBRIDGE_IMAP_HOST', '127.0.0.1')
IMAP_TLS_NAME = os.environ.get('MAILBRIDGE_IMAP_TLS_NAME', 'localhost')
IMAP_PASSWORD_FILE = Path(os.environ.get('MAILBRIDGE_IMAP_PASSWORD_FILE', BASE / 'pilot-password'))
IMAP_CA_FILE = Path(os.environ.get('MAILBRIDGE_IMAP_CA_FILE', BASE / 'certs/server.pem'))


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
FOLDERS = ('INBOX', 'Sent', 'Drafts', 'Projects')
ID_RE = re.compile(r'[a-f0-9]{32}\Z')
ADDRESS_RE = re.compile(r'[a-z0-9._+\-]+@[a-z0-9.\-]+\Z')
MAX_ATTACHMENTS = 16
MAX_ATTACHMENT_BYTES = 16 * 1024 * 1024


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection((IMAP_HOST, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=IMAP_TLS_NAME)


def connect_mailbox():
    password = IMAP_PASSWORD_FILE.read_text().strip()
    context = ssl.create_default_context(cafile=str(IMAP_CA_FILE))
    client = LocalTLS('localhost', IMAPS_PORT, ssl_context=context, timeout=10)
    try:
        client.login(ADDRESS, password)
    except Exception:
        client.logout()
        raise
    return client


def uidvalidity(client):
    response = client.response('UIDVALIDITY')[1]
    if not response or not response[0]:
        raise RuntimeError('Dovecot did not provide UIDVALIDITY')
    return response[0].decode('ascii')


def message_id(folder, validity, uid):
    source = f'mailbridge-imap-v1\0{ADDRESS}\0{folder}\0{validity}\0{uid}'.encode()
    return hashlib.sha256(source).hexdigest()[:32]


def mailbox_index(client):
    rows = {}
    for folder in FOLDERS:
        status, _ = client.select(folder, readonly=True)
        if status != 'OK':
            continue
        validity = uidvalidity(client)
        status, result = client.uid('SEARCH', None, 'ALL')
        if status != 'OK' or not result:
            continue
        for uid in result[0].split():
            uid_text = uid.decode('ascii')
            key = message_id(folder, validity, uid_text)
            status, headers = client.uid('FETCH', uid_text,
                                         '(BODY.PEEK[HEADER.FIELDS (X-Mailbridge-Pilot-ID)])')
            if status == 'OK':
                for header_row in headers:
                    if isinstance(header_row, tuple) and isinstance(header_row[1], bytes):
                        match = re.search(rb'(?im)^X-Mailbridge-Pilot-ID:\s*([a-f0-9]{32})\s*$',
                                          header_row[1])
                        if match:
                            key = match.group(1).decode('ascii')
                        break
            rows[key] = (folder, validity, uid.decode('ascii'))
    return rows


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
            token = API_TOKEN.read_text().strip()
        except OSError:
            return False
        supplied = self.headers.get('Authorization', '')
        expected = 'Bearer ' + token
        return (hmac.compare_digest(supplied, expected) and
                self.headers.get('X-Mailbridge-Account', '').lower() == ADDRESS)

    def do_GET(self):
        if not self.authorized():
            self.error(401, 'Unauthorized')
            return
        path = urlsplit(self.path).path
        if path == '/v1/health':
            data = json.dumps({'status': 'ok', 'features': ['addressed-mail', 'imap-readonly',
                                                              'imap-seen', 'drafts']}).encode()
            self.respond(200, 'application/json', data)
            return
        client = None
        try:
            client = connect_mailbox()
            if path == '/v1/messages':
                ids = sorted(mailbox_index(client))
                self.respond(200, 'application/json', json.dumps(ids).encode())
                return
            prefix = '/v1/messages/'
            if not path.startswith(prefix):
                self.error(404, 'Not found')
                return
            tail = path[len(prefix):]
            message, sep, resource = tail.partition('/')
            if (not ID_RE.fullmatch(message) or
                    (sep and resource not in ('metadata', 'attachment', 'attachments') and
                     not re.fullmatch(r'attachments/[0-9]{1,6}', resource))):
                self.error(404, 'Not found')
                return
            location = mailbox_index(client).get(message)
            if not location:
                self.error(404, 'Not found')
                return
            folder, _, uid = location
            raw, _ = fetch_raw(client, folder, uid)
            metadata, body, attachments = parse_message(raw)
            metadata['folder'] = folder
            metadata['seen'] = is_seen(client, folder, uid)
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
        seen = re.fullmatch(r'/v1/messages/([a-f0-9]{32})/seen', path)
        if seen:
            client = None
            try:
                client = connect_mailbox()
                location = mailbox_index(client).get(seen.group(1))
                if not location:
                    self.error(404, 'Message not found')
                    return
                folder, _, uid = location
                mark_seen(client, folder, uid)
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
            if sender != ADDRESS or not re.fullmatch(r'[a-z0-9._+\-]+@[a-z0-9.\-]+', recipient):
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
    if not ADDRESS_RE.fullmatch(ADDRESS):
        raise RuntimeError('MAILBRIDGE_IMAP_ACCOUNT must be a lowercase email address')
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
        try:
            info = path.lstat()
        except OSError:
            raise RuntimeError(label + ' file is unavailable') from None
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError(label + ' path must be a regular file')
        if label != 'IMAP CA certificate' and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise RuntimeError(label + ' file must be owned by this user and private (0600)')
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
