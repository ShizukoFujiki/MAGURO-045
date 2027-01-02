#!/usr/bin/env python3
"""Read-only terminal access to the isolated account-scoped mailbox API."""
import argparse
from email import policy
from email.parser import BytesParser
from email.errors import MessageError
import getpass
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ID = re.compile(r'[0-9a-f]{32}\Z')
TOKEN = re.compile(r'[A-Za-z0-9_-]{32,256}\Z')
MAX_RAW = 25 * 1024 * 1024 + 65536
MAX_HEADER = 65536
MAX_LIST = 1024 * 1024
MAX_PAGES = 100


def safe(value):
    return ''.join(c if c in '\n\t' or not unicodedata.category(c).startswith('C') else '\ufffd'
                   for c in str(value))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class InertHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'head', 'template'):
            self.hidden += 1
        if not self.hidden and tag in ('br', 'p', 'div', 'li', 'tr'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'head', 'template'):
            self.hidden = max(0, self.hidden - 1)
        if not self.hidden and tag in ('p', 'div', 'li', 'tr'):
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


class Client:
    def __init__(self, url, token):
        match = re.fullmatch(r'http://127\.0\.0\.1:([0-9]{1,5})', url)
        if not match or not 1024 <= int(match.group(1)) <= 65535:
            raise ValueError('Use an explicit loopback HTTP URL on port 1024–65535')
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError('Provide an account-specific mailbox credential')
        self.url, self.token = url, token
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def get(self, path, raw=False, headers=False):
        request = Request(self.url + path, headers={'Authorization': 'Bearer ' + self.token})
        try:
            with self.http.open(request, timeout=20) as response:
                expected = ('message/rfc822' if raw else
                            'text/rfc822-headers' if headers else 'application/json')
                if response.headers.get_content_type() != expected:
                    raise ValueError('Unexpected mailbox response format')
                limit = MAX_RAW if raw else MAX_HEADER if headers else MAX_LIST
                body = response.read(limit + 1)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            raise RuntimeError('Mailbox request failed (HTTP ' + str(code) + ')') from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError('Cannot reach the private mailbox API') from None
        if len(body) > limit:
            raise ValueError('Mailbox response exceeds client size limit')
        return body if raw or headers else json.loads(body)

    def inbox(self, *, imap=False):
        root = '/v1/mailbox/inbox' if imap else '/v1/mailbox/messages'
        path, account, messages, cursors, ids = root, None, [], set(), set()
        for _ in range(MAX_PAGES):
            page = self.get(path)
            if (not isinstance(page, dict) or not isinstance(page.get('account'), str)
                    or not re.fullmatch(r'[a-z0-9._+\-]+@[a-z0-9._\-]+', page['account'])
                    or not isinstance(page.get('messages'), list) or len(page['messages']) > 20):
                raise ValueError('Invalid mailbox listing')
            if account is not None and account != page['account']:
                raise ValueError('Mailbox identity changed between pages')
            account = page['account']
            for item in page['messages']:
                if (not isinstance(item, dict) or not isinstance(item.get('id'), str)
                        or not ID.fullmatch(item['id']) or item['id'] in ids
                        or any(not isinstance(item.get(k), str) for k in ('subject', 'from', 'to'))):
                    raise ValueError('Invalid or repeated mailbox message')
                if imap:
                    validity, uid = item.get('uidvalidity'), item.get('uid')
                    if (item.get('folder') != 'INBOX' or type(validity) is not int
                            or not 0 < validity <= 0xffffffff or type(uid) is not int
                            or not 0 < uid <= 0xffffffff
                            or item['id'] != f'{validity:08x}{uid:08x}' + ('0' * 16)):
                        raise ValueError('Invalid IMAP message identity')
                ids.add(item['id'])
                messages.append(item)
            # The pre-pagination pilot has no next_cursor field.
            cursor = page.get('next_cursor')
            if cursor is None:
                return account, messages
            if (not isinstance(cursor, str) or not ID.fullmatch(cursor) or cursor in cursors
                    or (cursors and cursor <= max(cursors))):
                raise ValueError('Invalid or repeated continuation cursor')
            cursors.add(cursor)
            path = root + '?after=' + cursor
        raise ValueError('Listing exceeds client page limit; no complete inbox was displayed')

    def raw(self, delivery_id, *, imap=False):
        if not ID.fullmatch(delivery_id):
            raise ValueError('Use the full lowercase 32-hex message ID')
        root = '/v1/mailbox/inbox/' if imap else '/v1/mailbox/messages/'
        return self.get(root + delivery_id + '/raw', raw=True)

    def headers(self, delivery_id, *, imap=False):
        if not ID.fullmatch(delivery_id):
            raise ValueError('Use the full lowercase 32-hex message ID')
        root = '/v1/mailbox/inbox/' if imap else '/v1/mailbox/messages/'
        header = self.get(root + delivery_id + '/headers', headers=True)
        if not header.endswith(b'\r\n\r\n'):
            raise ValueError('Mailbox returned incomplete original headers')
        return header


def display(raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    for key in ('From', 'To', 'Subject', 'Date'):
        print(safe(key + ': ' + str(message.get(key, ''))[:4096]))
    print()
    part = message.get_body(preferencelist=('plain', 'html'))
    body = ''
    if part is not None:
        body = str(part.get_content())
        if part.get_content_type() == 'text/html':
            parser = InertHTML()
            parser.feed(body)
            parser.close()
            body = ''.join(parser.parts)
    print(safe(body[:65536]))
    if len(body) > 65536:
        print('[Display shortened; download preserves the complete original.]')
    attachments = list(message.iter_attachments())
    if attachments:
        print('Attachments (retained in original MIME):')
        for part in attachments:
            print('  ' + safe((part.get_filename() or 'unnamed attachment')[:1024]))


def display_headers(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_HEADER or not raw.endswith(b'\r\n\r\n'):
        raise ValueError('Mailbox returned incomplete or oversized original headers')
    # Preserve field order, duplicates, and folding while preventing raw
    # terminal control bytes from being interpreted as terminal commands.
    text = raw.decode('latin-1').replace('\r\n', '\n').replace('\r', '\n')
    print(safe(text), end='')


def save_original(path, raw):
    path = Path(path)
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Save originals in an owner-only directory')
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(fd, 'wb') as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.fsync(parent)
    finally:
        os.close(parent)


def credential(path):
    if path is None:
        return os.environ.get('MAILBRIDGE_MAILBOX_TOKEN') or getpass.getpass('Mailbox credential: ')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Credential file must be a private owned regular file')
        raw = source.read(258)
        if len(raw) > 257:
            raise ValueError('Credential file exceeds limit')
        return raw.decode('ascii').strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True, help='Loopback pilot endpoint, optionally reached via SSH tunnel')
    parser.add_argument('--token-file', type=Path, help='Private account credential file; never a legacy shared token')
    commands = parser.add_subparsers(dest='command', required=True)
    inbox = commands.add_parser('inbox')
    inbox.add_argument('--imap', action='store_true', help='show ordinary messages in the Dovecot INBOX')
    read = commands.add_parser('read')
    read.add_argument('id')
    read.add_argument('--imap', action='store_true', help='read a message from the Dovecot INBOX')
    headers = commands.add_parser('headers')
    headers.add_argument('id')
    headers.add_argument('--imap', action='store_true', help='show headers for a message in the Dovecot INBOX')
    download = commands.add_parser('download')
    download.add_argument('id')
    download.add_argument('--output', type=Path, required=True)
    download.add_argument('--imap', action='store_true', help='download a message from the Dovecot INBOX')
    args = parser.parse_args()
    try:
        client = Client(args.url, credential(args.token_file))
        if args.command == 'inbox':
            account, messages = client.inbox(imap=args.imap)
            print('Mailbox: ' + safe(account))
            for item in messages:
                print(item['id'] + '  ' + safe(item['from'][:512]).replace('\n', ' ') + '  ' +
                      safe(item['subject'][:512]).replace('\n', ' '))
            print(str(len(messages)) + ' messages visible in this listing.')
        elif args.command == 'read':
            display(client.raw(args.id, imap=args.imap))
        elif args.command == 'headers':
            display_headers(client.headers(args.id, imap=args.imap))
        else:
            save_original(args.output, client.raw(args.id, imap=args.imap))
            print('Original MIME saved in the requested private file.')
        return 0
    except (OSError, ValueError, RuntimeError, EOFError, UnicodeError, LookupError,
            TypeError, MessageError, RecursionError):
        # Never echo response bodies, credentials or attacker-controlled errors.
        print('Mailbox command failed; check the endpoint, account credential, message ID and private output path.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
