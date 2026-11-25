#!/usr/bin/env python3
"""Check the terminal client against the isolated Claude staging mailbox."""
from email import policy
from email.message import EmailMessage
import imaplib
import os
from pathlib import Path
import re
import secrets
import smtplib
import socket
import ssl
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
CONFIG = RUNTIME / 'claude-staging-client.json'
MAILBASE = RUNTIME / 'dovecot-claude-staging'
ADDRESS = 'claude@hymecymeyseh.fun'
TOKEN = (RUNTIME / 'imap-api-sidecar-claude.token').read_text().strip()


class LocalTLS(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname='localhost')


def run_client(*args):
    env = dict(os.environ)
    env['MAILBRIDGE_TOKEN'] = TOKEN
    result = subprocess.run(
        [sys.executable, str(ROOT / 'clients/mailbridge.py'), '--config', str(CONFIG), *args],
        env=env, capture_output=True, text=True, timeout=30,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def imap_search(folder, *criteria):
    context = ssl.create_default_context(cafile=str(MAILBASE / 'certs/server.pem'))
    password = (MAILBASE / 'claude-password').read_text().strip()
    with LocalTLS('localhost', 19994, ssl_context=context, timeout=10) as client:
        client.login(ADDRESS, password)
        assert client.select(folder)[0] == 'OK'
        status, rows = client.search(None, *criteria)
        assert status == 'OK', rows
        return rows[0].split()


def main():
    health = run_client('health')
    assert '"status": "ok"' in health
    assert ('"drafts"' in health and '"imap-seen"' in health and '"imap-junk"' in health
            and '"imap-folders"' in health)

    marker = secrets.token_hex(12)
    unread = EmailMessage()
    unread['From'] = 'sender@example.net'
    unread['To'] = ADDRESS
    unread['Subject'] = 'Claude staging unread check ' + marker
    unread['X-Mailbridge-Staging-Client-ID'] = marker
    unread['X-Mailbridge-Pilot-ID'] = secrets.token_hex(16)
    unread.set_content('Synthetic staging read-state check')
    with smtplib.LMTP('127.0.0.1', 2025, timeout=10) as delivery:
        assert delivery.sendmail('sender@example.net', [ADDRESS],
                                 unread.as_bytes(policy=policy.SMTP)) == {}

    listing = run_client('inbox')
    assert 'Claude staging unread check ' + marker in listing
    matches = imap_search('INBOX', 'UNSEEN', 'HEADER', 'X-Mailbridge-Staging-Client-ID', marker)
    assert len(matches) == 1, 'inbox listing changed unread state or lost the synthetic message'
    api_listing = run_client('inbox')
    # Resolve the test message by its unique subject from the adapter listing.
    rows = api_listing.splitlines()
    index = next(i for i, line in enumerate(rows) if marker in line)
    message_id = re.fullmatch(r'\s*([a-f0-9]{32})\s*', rows[index + 1]).group(1)
    run_client('read', message_id)
    assert not imap_search('INBOX', 'UNSEEN', 'HEADER', 'X-Mailbridge-Staging-Client-ID', marker), \
        'reading the message did not mark it seen'
    run_client('junk', message_id)
    run_client('junk', message_id)  # The operation is safe to retry.
    junk_listing = run_client('junk')
    assert 'Claude staging unread check ' + marker in junk_listing
    assert 'Claude staging unread check ' + marker not in run_client('inbox')
    assert not imap_search('INBOX', 'HEADER', 'X-Mailbridge-Staging-Client-ID', marker)
    assert len(imap_search('Junk', 'HEADER', 'X-Mailbridge-Staging-Client-ID', marker)) == 1

    folder_name = 'Custom Projects 2026'
    context = ssl.create_default_context(cafile=str(MAILBASE / 'certs/server.pem'))
    password = (MAILBASE / 'claude-password').read_text().strip()
    with LocalTLS('localhost', 19994, ssl_context=context, timeout=10) as client:
        client.login(ADDRESS, password)
        if client.select('"' + folder_name + '"', readonly=True)[0] != 'OK':
            status, detail = client.create('"' + folder_name + '"')
            assert status == 'OK', detail
    folders = run_client('folders')
    assert folder_name in folders
    assert 'No messages.' in run_client('folder', folder_name)

    with tempfile.TemporaryDirectory(prefix='claude-client-acceptance-', dir=RUNTIME) as directory:
        work = Path(directory)
        source = work / 'draft.bin'
        source.write_bytes(b'synthetic Claude staging draft attachment')
        created = run_client('send', 'recipient@example.net', '--subject',
                             'Claude staging draft ' + marker,
                             '--body', 'This must remain a draft.', '--file', str(source))
        assert 'Saved as a draft' in created
        match = re.search(r'ID: ([a-f0-9]{32})', created)
        assert match, created
        draft_id = match.group(1)
        draft_listing = run_client('drafts')
        assert draft_id in draft_listing and 'Claude staging draft ' + marker in draft_listing
        rendered = run_client('read', draft_id)
        assert 'This must remain a draft.' in rendered and 'Attachment 0: draft.bin' in rendered

        downloaded = work / 'downloaded.bin'
        run_client('download', draft_id, str(downloaded))
        assert downloaded.read_bytes() == source.read_bytes()
        replacement = work / 'replacement.bin'
        replacement.write_bytes(b'replacement synthetic staging attachment')
        run_client('attach', draft_id, str(replacement))
        downloaded.unlink()
        run_client('download', draft_id, str(downloaded))
        assert downloaded.read_bytes() == replacement.read_bytes()
        # Draft creation, initial attachment upload, and replacement append
        # revisions; all stay in Drafts because this pilot rejects Deleted flags.
        draft_versions = imap_search('Drafts', 'HEADER', 'X-Mailbridge-Pilot-ID', draft_id)
        assert len(draft_versions) == 3, draft_versions
        assert not imap_search('Sent', 'HEADER', 'X-Mailbridge-Pilot-ID', draft_id), \
            'draft appeared in Sent without a delivery action'
        rejected = subprocess.run(
            [sys.executable, str(ROOT / 'clients/mailbridge.py'), '--config', str(CONFIG),
             'junk', draft_id], env={**os.environ, 'MAILBRIDGE_TOKEN': TOKEN},
            capture_output=True, text=True, timeout=30,
        )
        assert rejected.returncode != 0 and 'Only inbox messages' in rejected.stderr

    print('PASS: inbox listing preserved unread state, reading marked the message seen, '
          'and compose/download/attachment replacement stayed in Drafts without sending.')


if __name__ == '__main__':
    main()
