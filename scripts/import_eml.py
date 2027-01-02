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
from recipient_policy import load_extra_recipients
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

LIMIT = 16 * 1024 * 1024

# Stable operator-facing categories. These describe importer limitations, not
# necessarily malformed Internet email or a permanent SMTP rejection.
IMPORT_HOLDS = {
    'canonical-message-too-large': 'Original exceeds the proposed 25 MiB canonical mailbox limit.',
    'canonical-source-format-review': 'Original needs review for SMTP line endings or a reserved local delivery header.',
    'message-too-large': 'Original message exceeds the current 16 MiB import limit.',
    'recipient-not-configured': 'Recipient is not configured for this importer.',
    'invalid-message-sender': 'Importer could not obtain a supported From address.',
    'multiple-attachments-not-supported': 'Current importer supports only one attachment per message.',
    # Historical sidecars and operator reports may still contain this reason.
    'no-readable-message-body': 'Legacy importer required readable text or convertible HTML.',
    'decoded-body-too-large': 'Decoded body exceeds the current 16 MiB import limit.',
    'attachment-name-too-long': 'Attachment filename exceeds the current metadata limit.',
    'decoded-attachment-too-large': 'Decoded attachment exceeds the current 16 MiB import limit.',
}


class ImportRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(IMPORT_HOLDS[code])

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

# Extra recipients are accepted only when an operator explicitly configures a trusted file.
_extra_recipients_file = os.environ.get('MAILBRIDGE_EXTRA_RECIPIENTS_FILE')
ADDITIONAL_RECIPIENTS = set()
if _extra_recipients_file is not None:
    ADDITIONAL_RECIPIENTS = load_extra_recipients(_extra_recipients_file) - ALLOWED_RECIPIENTS
    ALLOWED_RECIPIENTS.update(ADDITIONAL_RECIPIENTS)

MAILBOX_ALIASES = {
    'robinhood@hymecymeyseh.fun': 'auroraixion@hymecymeyseh.fun',
}


def mailbox_for_recipient(recipient):
    """Resolve an explicitly configured inbound alias to its owning mailbox."""
    if not isinstance(recipient, str):
        return None
    recipient = recipient.lower()
    if recipient not in ALLOWED_RECIPIENTS:
        return None
    return MAILBOX_ALIASES.get(recipient, recipient)


def decode(value):
    return str(make_header(decode_header(value or '')))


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
        raise ImportRejected('message-too-large')
    recipient = recipient.lower()
    mailbox = mailbox_for_recipient(recipient)
    if mailbox is None:
        raise ImportRejected('recipient-not-configured')
    message = BytesParser(policy=policy.default).parsebytes(raw)
    sender = (message['From'].addresses[0].addr_spec.lower()
              if message['From'] and message['From'].addresses else '')
    if not ADDRESS.fullmatch(sender):
        raise ImportRejected('invalid-message-sender')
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
    if len(attachments) > 1:
        raise ImportRejected('multiple-attachments-not-supported')
    body = '\n'.join(plain).encode('utf-8')
    if not body.strip() and html:
        reader = HTMLText()
        reader.feed('\n'.join(html))
        reader.close()
        body = reader.text().encode('utf-8')
    # Empty text is valid: screenshot-only and intentionally blank messages
    # still have useful headers and/or attachments. Keep the original archived
    # RFC 5322 message as the recovery source.
    if len(body) > LIMIT:
        raise ImportRejected('decoded-body-too-large')
    filename, attachment = attachments[0] if attachments else ('', None)
    if len(encoded(filename)) >= 768:
        raise ImportRejected('attachment-name-too-long')
    if attachment is not None and len(attachment) > LIMIT:
        raise ImportRejected('decoded-attachment-too-large')
    return {
        'from': sender,
        'to': mailbox,
        'subject': subject,
        'body': body,
        'filename': filename,
        'attachment': attachment,
    }


def encoded(value):
    return urllib.parse.quote(value, safe='')


def import_message(path, recipient, url, token, dry_run=False):
    if isinstance(recipient, str) and recipient.lower() in ADDITIONAL_RECIPIENTS:
        raise ValueError('Additional recipient cannot use the legacy importer')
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
                                                 'X-Mailbridge-From': parsed['from'],
                                                 'X-Mailbridge-To': parsed['to'],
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
