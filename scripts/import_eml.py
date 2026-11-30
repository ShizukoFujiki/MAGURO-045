#!/usr/bin/env python3
"""Import one raw RFC 5322 message into the private Mailbridge API.

The raw source remains in its gateway/spool storage. This importer does not
claim to authenticate the sender or screen spam/malware.
"""
import argparse
import hashlib
from html.parser import HTMLParser
from email import policy
from email.header import decode_header
from email.parser import BytesParser
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

LIMIT = 16 * 1024 * 1024
ADDRESS = re.compile(r'[a-z0-9._+\-]+@[a-z0-9._\-]+\Z')
ALLOWED_RECIPIENTS = {
    'maildev@hymecymeyseh.fun',
    'minamigessel@hymecymeyseh.fun',
    'vilguinvyhypca@hymecymeyseh.fun',
    'jellyfindev@hymecymeyseh.fun',
    'claude@hymecymeyseh.fun',
    'mediaspacedev@hymecymeyseh.fun',
    'devops@hymecymeyseh.fun',
    'seodev@hymecymeyseh.fun',
    'winscpuser@hymecymeyseh.fun',
    # Retain support for archived messages addressed to the former mailbox.
    'codex@hymecymeyseh.fun',
    'auroraixion@hymecymeyseh.fun',
}


def decode(value):
    """Decode RFC 2047 headers without rejecting malformed encoded words.

    Keep the raw source message as an attachment in the fallback path below, so
    replacement characters in this display copy never discard source bytes.
    """
    pieces = []
    for chunk, charset in decode_header(value or ''):
        if isinstance(chunk, bytes):
            try:
                pieces.append(chunk.decode(charset or 'ascii', errors='replace'))
            except LookupError:
                pieces.append(chunk.decode('utf-8', errors='replace'))
        else:
            pieces.append(chunk)
    return ''.join(pieces)


class HTMLText(HTMLParser):
    """Extract inert text without loading links, images, styles or scripts."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'head', 'template'):
            self.hidden += 1
        if not self.hidden and tag in ('br', 'p', 'div', 'tr', 'li', 'h1', 'h2', 'h3'):
            self.parts.append('\n')
        if not self.hidden and tag == 'a':
            href = dict(attrs).get('href') or ''
            # Keep links as inert text, including sign-in token fragments.
            href = href.strip()
            try:
                parsed = urllib.parse.urlsplit(href)
                allowed = (parsed.scheme.lower() in ('http', 'https') and bool(parsed.netloc)
                           and not any(c.isspace() or ord(c) < 32 for c in href))
            except ValueError:
                allowed = False
            self.links.append(href if allowed else '')

    def handle_endtag(self, tag):
        if not self.hidden and tag == 'a' and self.links:
            href = self.links.pop()
            if href:
                self.parts.append(' <' + href + '> ')
        if tag in ('script', 'style', 'head', 'template'):
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in ('p', 'div', 'tr', 'li', 'h1', 'h2', 'h3'):
            self.parts.append('\n')
        elif not self.hidden and tag in ('td', 'th'):
            self.parts.append(' ')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(re.sub(r'\s+', ' ', data))

    def text(self):
        return '\n'.join(line.strip() for line in ''.join(self.parts).splitlines() if line.strip())


def parse_eml(raw, recipient):
    if len(raw) > LIMIT:
        raise ValueError('Raw message exceeds Mailbridge 16 MiB limit')
    recipient = recipient.lower()
    if recipient not in ALLOWED_RECIPIENTS:
        raise ValueError('Recipient is not one of the configured Mailbridge inboxes')
    message = BytesParser(policy=policy.default).parsebytes(raw)
    sender = (message['From'].addresses[0].addr_spec.lower()
              if message['From'] and message['From'].addresses else '')
    if not ADDRESS.fullmatch(sender):
        raise ValueError('Message needs one valid From address')
    # HeaderRegistry can raise while converting malformed RFC 2047 encoded
    # words to str. raw_items() retains the original encoded representation.
    subject_raw = next((value for name, value in message.raw_items()
                        if name.lower() == 'subject'), '')
    subject = decode(subject_raw)
    if len(subject.encode('utf-8')) > 330:
        subject = subject.encode('utf-8')[:330].decode('utf-8', errors='ignore')

    plain = []
    html = []
    attachments = []
    unsupported_inline_part = False
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        content_type = part.get_content_type().lower()
        if filename is not None or part.get_content_disposition() == 'attachment':
            payload = part.get_payload(decode=True) or b''
            attachments.append((decode(filename or 'attachment'), payload))
        elif content_type in ('text/plain', 'text/html') and part.get_content_disposition() != 'attachment':
            try:
                value = part.get_content()
            except (LookupError, UnicodeError, ValueError):
                payload = part.get_payload(decode=True) or b''
                charset = part.get_content_charset() or 'utf-8'
                try:
                    value = payload.decode(charset, errors='replace')
                except LookupError:
                    value = payload.decode('utf-8', errors='replace')
            if isinstance(value, bytes):
                charset = part.get_content_charset() or 'utf-8'
                try:
                    value = value.decode(charset, errors='replace')
                except LookupError:
                    value = value.decode('utf-8', errors='replace')
            (plain if content_type == 'text/plain' else html).append(str(value))
        elif part.get_content_disposition() != 'attachment':
            # The single-file Mailbridge API cannot represent arbitrary inline
            # MIME parts. Preserve the full source rather than silently omit it.
            unsupported_inline_part = True
    body = '\n'.join(plain).encode('utf-8')
    if not body.strip() and html:
        reader = HTMLText()
        reader.feed('\n'.join(html))
        reader.close()
        body = reader.text().encode('utf-8')
    body_missing = not body.strip()
    if body_missing:
        body = (b'This message has no readable text body. The complete original '
                b'email is attached as original-message.eml.')
    if len(attachments) > 1 or unsupported_inline_part or body_missing:
        # Mailbridge currently stores one file. Attach the lossless RFC 5322
        # source as an inert .eml so all MIME parts remain available to the user.
        attachments = [('original-message.eml', raw)]
    if len(body) > LIMIT:
        raise ValueError('Decoded message body exceeds Mailbridge 16 MiB limit')
    filename, attachment = attachments[0] if attachments else ('', None)
    if len(encoded(filename)) >= 768:
        raise ValueError('Attachment filename is too long for Mailbridge metadata')
    if attachment is not None and len(attachment) > LIMIT:
        raise ValueError('Decoded attachment exceeds Mailbridge 16 MiB limit')
    return {
        'from': sender,
        'to': recipient,
        'subject': subject,
        'body': body,
        'body_readable': not body_missing,
        'filename': filename,
        'attachment': attachment,
    }


def encoded(value):
    return urllib.parse.quote(value, safe='')


def import_message(path, recipient, url, token, dry_run=False):
    raw = Path(path).read_bytes()
    source_key = hashlib.sha256(raw).hexdigest()
    parsed = parse_eml(raw, recipient)
    if dry_run:
        print(json.dumps({'from': parsed['from'], 'to': parsed['to'],
                          'subject': parsed['subject'],
                          'attachment': parsed['filename'] or None,
                          'body_bytes': len(parsed['body']),
                          'attachment_bytes': len(parsed['attachment'] or b'')}, ensure_ascii=False))
        return None
    url = url.rstrip('/')
    if url != 'http://127.0.0.1:8787' and not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}', url):
        raise ValueError('API URL must be loopback HTTP reached through the SSH tunnel')
    headers = {
        'Authorization': 'Bearer ' + token,
        'X-Mailbridge-From': parsed['from'],
        'X-Mailbridge-To': parsed['to'],
        'X-Mailbridge-Subject': encoded(parsed['subject']),
        'X-Mailbridge-Filename': encoded(parsed['filename']),
        'X-Mailbridge-Source-Key': source_key,
    }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url + '/v1/messages', data=parsed['body'],
                                     headers=headers, method='POST')
    try:
        with opener.open(request, timeout=15) as response:
            mid = json.loads(response.read())['id']
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'Mailbridge API returned HTTP {exc.code}') from None
    except urllib.error.URLError:
        raise RuntimeError('Cannot connect to Mailbridge; check the service and SSH tunnel') from None
    if parsed['attachment'] is not None:
        attach = urllib.request.Request(url + f'/v1/messages/{mid}/attachment',
                                        data=parsed['attachment'],
                                        headers={'Authorization': 'Bearer ' + token,
                                                 'Content-Type': 'application/octet-stream'},
                                        method='PUT')
        try:
            with opener.open(attach, timeout=15):
                pass
        except (urllib.error.HTTPError, urllib.error.URLError):
            raise RuntimeError(f'Message {mid} was created but attachment upload failed; recover from the raw source before retrying') from None
    return mid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('eml', type=Path)
    parser.add_argument('--to', required=True, help='Allowlisted Mailbridge inbox address')
    parser.add_argument('--url', default='http://127.0.0.1:8787')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    token = os.environ.get('MAILBRIDGE_TOKEN', '')
    if not args.dry_run and not token:
        parser.error('Set MAILBRIDGE_TOKEN in the importer environment')
    mid = import_message(args.eml, args.to, args.url, token, args.dry_run)
    if mid:
        print(f'Imported as Mailbridge message {mid}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        raise SystemExit(1)
