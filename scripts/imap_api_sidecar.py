#!/usr/bin/env python3
"""Read-only HTTP adapter exposing the isolated Dovecot pilot to Mailbridge clients."""
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import imaplib
import json
from pathlib import Path
import re
import socket
import ssl
import sys
from urllib.parse import quote, urlsplit

from import_eml import HTMLText

PROJECT = Path(__file__).resolve().parents[1]
BASE = PROJECT / '.runtime/dovecot-sidecar'
API_TOKEN = PROJECT / '.runtime/server.token'
ADDRESS = 'pilot-test@hymecymeyseh.fun'
IMAPS_PORT = 19993
HTTP_PORT = 8789
FOLDERS = ('INBOX', 'Sent', 'Projects')
ID_RE = re.compile(r'[a-f0-9]{32}\Z')


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname='localhost')


def connect_mailbox():
    password = (BASE / 'pilot-password').read_text().strip()
    context = ssl.create_default_context(cafile=str(BASE / 'certs/server.pem'))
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
            key = message_id(folder, validity, uid.decode('ascii'))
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
    attachment = None
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if filename is not None or part.get_content_disposition() == 'attachment':
            if attachment is None:
                attachment = (str(filename or 'attachment'), part.get_payload(decode=True) or b'')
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
        'filename': quote(attachment[0], safe='') if attachment else '',
        'reply_to': '',
    }
    return metadata, text.encode('utf-8'), attachment[1] if attachment else None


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
            data = json.dumps({'status': 'ok', 'features': ['addressed-mail', 'imap-readonly']}).encode()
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
            if not ID_RE.fullmatch(message) or (sep and resource not in ('metadata', 'attachment')):
                self.error(404, 'Not found')
                return
            location = mailbox_index(client).get(message)
            if not location:
                self.error(404, 'Not found')
                return
            folder, _, uid = location
            raw, _ = fetch_raw(client, folder, uid)
            metadata, body, attachment = parse_message(raw)
            if resource == 'metadata':
                self.respond(200, 'application/json', json.dumps(metadata).encode())
            elif resource == 'attachment':
                if attachment is None:
                    self.error(404, 'Not found')
                else:
                    self.respond(200, 'application/octet-stream', attachment)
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
        self.error(405, 'Read-only pilot; writes are not enabled')

    def do_PUT(self):
        self.error(405, 'Read-only pilot; writes are not enabled')


def main():
    if not API_TOKEN.exists():
        raise RuntimeError('Mailbridge sidecar API token is missing')
    server = ThreadingHTTPServer(('127.0.0.1', HTTP_PORT), Handler)
    print(f'Mailbridge IMAP adapter listening on 127.0.0.1:{HTTP_PORT} '
          f'for disposable account {ADDRESS}', flush=True)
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
