#!/usr/bin/env python3
"""Import one raw RFC 5322 message into the private Mailbridge API.

The raw source remains in its gateway/spool storage. This importer does not
claim to authenticate the sender or screen spam/malware.
"""
import argparse
import hashlib
from html.parser import HTMLParser
from email import policy
from email.header import decode_header, make_header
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
ATTACHMENT_COUNT_LIMIT = 16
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
    'robinhood@hymecymeyseh.fun',
}

MAILBOX_ALIASES = {
    'robinhood@hymecymeyseh.fun': 'auroraixion@hymecymeyseh.fun',
}


def mailbox_for_recipient(recipient):
    """Resolve an explicit delivery alias to its primary mailbox."""
    if not isinstance(recipient, str):
        return None
    recipient = recipient.lower()
    if recipient not in ALLOWED_RECIPIENTS:
        return None
    return MAILBOX_ALIASES.get(recipient, recipient)


def decode(value):
    chunks = decode_header(value or '')
    try:
        return str(make_header(chunks))
    except (LookupError, UnicodeError):
        # Bad encoded words should not make an otherwise valid, authenticated
        # message impossible to import. Preserve readable text and replace only
        # undecodable header bytes; the source .eml remains archived verbatim.
        decoded = []
        for part, charset in chunks:
            if not isinstance(part, bytes):
                decoded.append(part)
                continue
            try:
                decoded.append(part.decode(charset or 'utf-8', errors='replace'))
            except LookupError:
                decoded.append(part.decode('utf-8', errors='replace'))
        return ''.join(decoded)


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
    mailbox = mailbox_for_recipient(recipient)
    if mailbox is None:
        raise ValueError('Recipient is not one of the configured Mailbridge inboxes')
    message = BytesParser(policy=policy.default).parsebytes(raw)
    sender = (message['From'].addresses[0].addr_spec.lower()
              if message['From'] and message['From'].addresses else '')
    if not ADDRESS.fullmatch(sender):
        raise ValueError('Message needs one valid From address')
    subject = decode(str(message['Subject']) if message['Subject'] else '')
    if len(subject.encode('utf-8')) > 330:
        subject = subject.encode('utf-8')[:330].decode('utf-8', errors='ignore')

    plain = []
    html = []
    attachments = []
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
            except (LookupError, UnicodeError):
                value = (part.get_payload(decode=True) or b'').decode('utf-8', errors='replace')
            (plain if content_type == 'text/plain' else html).append(str(value))
    if len(attachments) > ATTACHMENT_COUNT_LIMIT:
        raise ValueError('Message exceeds the 16-attachment limit; left unimported')
    body = '\n'.join(plain).encode('utf-8')
    if not body.strip() and html:
        reader = HTMLText()
        reader.feed('\n'.join(html))
        reader.close()
        body = reader.text().encode('utf-8')
    if not body.strip() and attachments:
        body = b''
    if not body.strip() and not attachments:
        raise ValueError('Message has no readable text body; left unimported')
    if len(body) > LIMIT:
        raise ValueError('Decoded message body exceeds Mailbridge 16 MiB limit')
    total_attachment_bytes = 0
    for filename, payload in attachments:
        if len(encoded(filename)) >= 768:
            raise ValueError('Attachment filename is too long for Mailbridge metadata')
        total_attachment_bytes += len(payload)
    if total_attachment_bytes > LIMIT:
        raise ValueError('Combined decoded attachments exceed Mailbridge 16 MiB limit')
    filename, attachment = attachments[0] if attachments else ('', None)
    return {
        'from': sender,
        'to': mailbox,
        'subject': subject,
        'body': body,
        'filename': filename,
        'attachment': attachment,
        'attachments': attachments,
    }


def encoded(value):
    return urllib.parse.quote(value, safe='')


def import_message(path, recipient, url, token, dry_run=False, raw_import=False):
    raw = Path(path).read_bytes()
    source_key = hashlib.sha256(raw).hexdigest()
    parsed = parse_eml(raw, recipient)
    if dry_run:
        print(json.dumps({'from': parsed['from'], 'to': parsed['to'],
                          'subject': parsed['subject'],
                          'attachments': [{'filename': name, 'bytes': len(payload)}
                                          for name, payload in parsed['attachments']],
                          'body_bytes': len(parsed['body']),
                          'attachment_bytes': sum(len(payload) for _, payload in parsed['attachments'])},
                         ensure_ascii=False))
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
        'X-Mailbridge-Attachment-Count': str(len(parsed['attachments'])),
    }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if raw_import:
        headers.update({'X-Mailbridge-Account': parsed['to'],
                        'X-Mailbridge-Envelope-To': recipient,
                        'X-Mailbridge-Source-Key': source_key,
                        'Content-Type': 'message/rfc822'})
        request = urllib.request.Request(url + '/v1/raw-messages', data=raw,
                                         headers=headers, method='POST')
        try:
            with opener.open(request, timeout=30) as response:
                return json.loads(response.read())['id']
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'Mailbridge Dovecot adapter returned HTTP {exc.code}') from None
        except (urllib.error.URLError, KeyError, ValueError):
            raise RuntimeError('Could not import raw mail into the Dovecot mailbox; retry from the archived source') from None
    request = urllib.request.Request(url + '/v1/messages', data=parsed['body'],
                                     headers=headers, method='POST')
    try:
        with opener.open(request, timeout=15) as response:
            mid = json.loads(response.read())['id']
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'Mailbridge API returned HTTP {exc.code}') from None
    except urllib.error.URLError:
        raise RuntimeError('Cannot connect to Mailbridge; check the service and SSH tunnel') from None
    for index, (filename, payload) in enumerate(parsed['attachments']):
        attach = urllib.request.Request(url + f'/v1/messages/{mid}/attachments/{index}',
                                        data=payload,
                                        headers={'Authorization': 'Bearer ' + token,
                                                 'Content-Type': 'application/octet-stream',
                                                 'X-Mailbridge-Filename': encoded(filename)},
                                        method='PUT')
        try:
            with opener.open(attach, timeout=15):
                pass
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'Message {mid} was created but attachment {index} upload returned HTTP {exc.code}; recover from the raw source before retrying') from None
        except urllib.error.URLError:
            raise RuntimeError(f'Message {mid} was created but attachment {index} upload failed to connect; recover from the raw source before retrying') from None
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
