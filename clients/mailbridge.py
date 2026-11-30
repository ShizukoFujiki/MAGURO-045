#!/usr/bin/env python3
"""Private Mailbridge terminal client. Python 3.9+, standard library only."""
import argparse
import base64
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

DEFAULT_CONFIG = Path.home() / '.mailbridge' / 'config.json'
LIMIT = 16 * 1024 * 1024
ID = re.compile(r'[0-9a-f]{32}\Z')


def safe(text):
    """Prevent received mail from injecting terminal control sequences."""
    return ''.join(c if c.isprintable() or c in '\n\t' else '?' for c in str(text))


def message_links(text):
    links = []
    for match in re.finditer(r'https?://[^\s<>\x00-\x1f\x7f]+', text):
        url = match.group().rstrip('.,;')
        try:
            parsed = urllib.parse.urlsplit(url)
            if not parsed.hostname or parsed.username or parsed.password:
                continue
            if any(not c.isprintable() for c in url):
                continue
        except ValueError:
            continue
        if url not in links:
            links.append(url)
    return links


def terminal_link(url):
    # Only our validated HTTP(S) URLs may enter terminal escape sequences.
    if sys.stdout.isatty() and message_links(url) == [url]:
        return '\x1b]8;;' + url + '\x1b\\' + url + '\x1b]8;;\x1b\\'
    return safe(url)


def valid_address(value):
    value = value.lower()
    if len(value) > 254 or not re.fullmatch(r'[a-z0-9._+\-]+@[a-z0-9._\-]+', value):
        raise ValueError('Use an address such as maildev@hymecymeyseh.fun')
    return value


def tunnel_command(config):
    dest = config.get('ssh', '')
    if not dest or dest.startswith('-') or any(c.isspace() for c in dest):
        raise ValueError('Set a valid ssh destination in the configuration')
    parsed = urllib.parse.urlsplit(config['url'].rstrip('/'))
    if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.username or
            parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise ValueError('Use http://127.0.0.1:PORT through your SSH tunnel')
    local_port = parsed.port or 80
    if not 1024 <= local_port <= 65535:
        raise ValueError('Local tunnel port must be between 1024 and 65535')
    remote_port = config.get('server_port', 8787)
    if type(remote_port) is not int or not 1024 <= remote_port <= 65535:
        raise ValueError('Server port must be between 1024 and 65535')
    return ['ssh', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=30',
            '-N', '-L', f'127.0.0.1:{local_port}:127.0.0.1:{remote_port}', dest]


class Client:
    def __init__(self, config, token):
        self.config = config
        self.address = valid_address(config['address'])
        self.url = config['url'].rstrip('/')
        parsed = urllib.parse.urlsplit(self.url)
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or
                parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise ValueError('Use http://127.0.0.1:PORT through your SSH tunnel')
        self.token = token
        self.rows = []
        self.links = []
        self.last_read = None
        # Credentials must never follow redirects or pass through HTTP proxies.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.url + '/v1/' + path, data=body, method=method,
                                     headers={'Authorization': 'Bearer ' + self.token,
                                              'X-Mailbridge-Account': self.address,
                                              **(headers or {})})
        try:
            with self.http.open(req, timeout=15) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            detail = safe(exc.read(512).decode('utf-8', errors='replace')).strip()
            raise RuntimeError(f'HTTP {exc.code}: {detail}') from None
        except urllib.error.URLError:
            raise RuntimeError('Cannot connect. Check the C service and SSH tunnel.') from None

    def metadata(self, mid):
        if not ID.fullmatch(mid):
            raise ValueError('Invalid message ID')
        try:
            meta = json.loads(self.request('GET', f'messages/{mid}/metadata'))
        except RuntimeError as exc:
            if not str(exc).startswith('HTTP 404:'):
                raise
            return dict(from_legacy=True, subject='', created=0, filename='', reply_to='', **{'from': '', 'to': ''})
        try:
            names = json.loads(self.request('GET', f'messages/{mid}/attachments'))
            if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                raise ValueError('Invalid attachment list')
            meta['attachments'] = names
        except RuntimeError as exc:
            if not str(exc).startswith('HTTP 404:'):
                raise
            meta['attachments'] = [meta['filename']] if meta.get('filename') else []
        return meta

    def listing(self, folder, query=None):
        health = json.loads(self.request('GET', 'health'))
        features = health.get('features', []) if isinstance(health, dict) else []
        if 'imap-message-index' in features:
            rows = json.loads(self.request('GET', 'messages/index'))
            if (not isinstance(rows, list) or any(
                    not isinstance(row, dict) or not ID.fullmatch(str(row.get('id', '')))
                    or not isinstance(row.get('attachments', []), list)
                    for row in rows)):
                raise RuntimeError('The server returned an invalid message index.')
        else:
            rows = []
            for mid in json.loads(self.request('GET', 'messages')):
                rows.append({'id': mid, **self.metadata(mid)})
        filtered = []
        for row in rows:
            mid = row['id']
            meta = row
            if folder == 'drafts' and meta.get('folder') != 'Drafts':
                continue
            if folder == 'inbox':
                if meta.get('folder'):
                    if meta['folder'] != 'INBOX':
                        continue
                elif meta['to'] != self.address:
                    continue
            if folder == 'sent':
                if meta.get('folder'):
                    if meta['folder'] != 'Sent':
                        continue
                elif meta['from'] != self.address:
                    continue
            if folder == 'junk' and meta.get('folder') != 'Junk':
                continue
            if folder == 'trash' and meta.get('folder') != 'Trash':
                continue
            if folder not in ('all', 'inbox', 'sent', 'drafts', 'junk', 'trash') and meta.get('folder') != folder:
                continue
            if query is not None:
                body = self.request('GET', 'messages/' + mid).decode('utf-8', errors='replace')
                fields = [meta['from'], meta['to'], urllib.parse.unquote(meta['subject']),
                          *(urllib.parse.unquote(name) for name in meta.get('attachments', [])), body]
                if query.casefold() not in '\n'.join(fields).casefold():
                    continue
            filtered.append(row)
        rows = filtered
        rows.sort(key=lambda r: (r['created'], r['id']), reverse=True)
        self.rows = rows
        for i, row in enumerate(rows, 1):
            date = datetime.fromtimestamp(row['created'], timezone.utc).strftime('%Y-%m-%d %H:%M') if row['created'] else 'legacy'
            subject = urllib.parse.unquote(row['subject']) or '(no subject)'
            count = len(row.get('attachments', []))
            marker = f' [{count} file' + ('s]' if count != 1 else ']') if count else ''
            read_state = (' [unread]' if row.get('seen') is False else
                          ' [read]' if row.get('seen') is True else '')
            print(safe(f"{i:3}  {date}{read_state}  {row['from']} -> {row['to']}  {subject}{marker}"))
            print('     ' + row['id'])
        if not rows:
            print('No messages.')
        return rows

    def folder_names(self):
        health = json.loads(self.request('GET', 'health'))
        if 'imap-folders' not in health.get('features', []):
            raise RuntimeError('The running server does not support IMAP folder listing.')
        names = json.loads(self.request('GET', 'folders'))
        if (not isinstance(names, list) or any(not isinstance(name, str) for name in names)
                or len(names) != len(set(names))):
            raise RuntimeError('The server returned an invalid folder list.')
        return names

    def list_folder(self, name):
        if name not in self.folder_names():
            raise ValueError('Folder not found. Run folders to see available names.')
        return self.listing(name)

    def resolve(self, ref):
        if ID.fullmatch(ref):
            return ref
        if ref.isdecimal() and 1 <= int(ref) <= len(self.rows):
            return self.rows[int(ref) - 1]['id']
        raise ValueError('Use a full message ID, or a number from the last inbox/sent/all listing in this session')

    def read(self, ref):
        self.links = []
        self.last_read = None
        mid = self.resolve(ref)
        meta = self.metadata(mid)
        print(safe(f"From: {meta['from']}\nTo: {meta['to']}\nSubject: {urllib.parse.unquote(meta['subject'])}\nID: {mid}"))
        for index, filename in enumerate(meta.get('attachments', [])):
            print(f'Attachment {index}: ' + safe(urllib.parse.unquote(filename)))
        body = self.request('GET', 'messages/' + mid).decode('utf-8', errors='replace')
        health = json.loads(self.request('GET', 'health'))
        if 'imap-seen' in health.get('features', []):
            self.request('POST', f'messages/{mid}/seen', b'')
        if not body.strip() and meta.get('attachments'):
            print('\n(No readable text body; download the listed attachments to view this message.)')
        else:
            print('\n' + safe(body))
        self.links = message_links(body)
        self.last_read = mid
        if self.links:
            print('\nLinks (Ctrl+click in terminals that support links):')
            for i, url in enumerate(self.links, 1):
                print(f'{i}: ' + terminal_link(url))
            print('Use open NUMBER to open a link on this computer.')
        else:
            print('\nNo HTTP/HTTPS links were found in this message.')

    def open_link(self, number):
        if not self.links:
            if self.last_read is None:
                raise ValueError('Read a message first, then use open with its link number')
            raise ValueError('The message you just read contains no HTTP/HTTPS links')
        if not 1 <= number <= len(self.links):
            raise ValueError(f'Choose a link number between 1 and {len(self.links)} from the Links section')
        url = self.links[number - 1]
        if os.environ.get('SSH_CONNECTION') or os.environ.get('SSH_TTY'):
            print('This is an SSH session. Ctrl+click or copy this link into your own browser:')
            print(terminal_link(url))
            return
        if not webbrowser.open(url):
            raise RuntimeError('Could not open a browser. Copy the link from the message into your browser.')

    def deliver(self, mid, to, subject, filename=''):
        chunks = []
        current = ''
        size = 0
        for char in subject:
            width = len(char.encode('utf-8'))
            if current and size + width > 42:
                chunks.append(current)
                current, size = '', 0
            current += char
            size += width
        if current:
            chunks.append(current)
        words = ['=?UTF-8?B?' + base64.b64encode(chunk.encode('utf-8')).decode('ascii') + '?='
                 for chunk in chunks]
        encoded_subject = ' '.join(words)
        headers = {'X-Mailbridge-From': self.address, 'X-Mailbridge-To': valid_address(to),
                   'X-Mailbridge-Subject': encoded_subject}
        if filename:
            headers['X-Mailbridge-Filename'] = filename
        self.request('POST', f'messages/{mid}/deliver', b'', headers)
        print('Accepted by the local Postfix queue. This does not confirm delivery to the recipient.')

    def redeliver(self, ref):
        mid = self.resolve(ref)
        meta = self.metadata(mid)
        if meta.get('from_legacy') or meta.get('from') != self.address or not meta.get('to'):
            raise ValueError('Only an addressed message sent from this configured mailbox can be submitted')
        self.deliver(mid, meta['to'], urllib.parse.unquote(meta['subject']), meta.get('filename', ''))

    def send(self, to, subject, body, filename=None, reply='', internet=False):
        health = json.loads(self.request('GET', 'health'))
        if 'addressed-mail' not in health.get('features', []):
            raise RuntimeError('The running server is outdated. Restart it with the rebuilt C binary before sending.')
        if internet and 'postfix-outbound' not in health.get('features', []):
            raise RuntimeError('The running server lacks Postfix outbound support. Restart it with the updated C service.')
        to = valid_address(to)
        if internet and len(subject.encode('utf-8')) > 330:
            raise ValueError('Internet subject must be at most 330 UTF-8 bytes')
        content = body.encode('utf-8')
        if len(content) > LIMIT:
            raise ValueError('Message exceeds 16 MiB')
        attachment = None
        if filename:
            path = Path(filename).expanduser()
            with path.open('rb') as source:
                attachment = source.read(LIMIT + 1)
            if len(attachment) > LIMIT:
                raise ValueError('Attachment exceeds 16 MiB')
        title = urllib.parse.quote(subject, safe='')
        name = urllib.parse.quote(path.name, safe='') if filename else ''
        if len(title) >= 1024 or len(name) >= 768:
            raise ValueError('Subject or filename is too long')
        headers = {'X-Mailbridge-From': self.address, 'X-Mailbridge-To': to,
                   'X-Mailbridge-Subject': title, 'X-Mailbridge-Filename': name}
        if reply:
            headers['X-Mailbridge-Reply-To'] = reply
        mid = json.loads(self.request('POST', 'messages', content, headers))['id']
        if attachment is not None:
            try:
                self.request('PUT', f'messages/{mid}/attachment', attachment,
                             {'X-Mailbridge-Filename': name})
            except RuntimeError as exc:
                raise RuntimeError(f'Message {mid} was saved, but attachment upload failed. '
                                   f'Retry with: attach {mid} "{filename}". {exc}') from None
        if 'drafts' in health.get('features', []):
            print(f'Saved as a draft in the private Mailbridge store for {to}\nID: {mid}')
        else:
            print(f'Saved in private Mailbridge store for {to}\nID: {mid}')
        if internet:
            self.deliver(mid, to, subject, name if attachment is not None else '')
        return mid

    def reply(self, ref, body, filename=None, internet=False):
        mid = self.resolve(ref)
        meta = self.metadata(mid)
        subject = urllib.parse.unquote(meta['subject'])
        subject = subject if subject.lower().startswith('re:') else 'Re: ' + subject
        if self.address not in (meta['from'], meta['to']):
            raise ValueError('This message is not addressed to or from your configured mailbox')
        to = meta['to'] if meta['from'] == self.address else meta['from']
        return self.send(to, subject, body, filename, mid, internet)

    def download(self, ref, output, attachment_index=0):
        mid = self.resolve(ref)
        names = self.metadata(mid).get('attachments', [])
        if not 0 <= attachment_index < len(names):
            raise ValueError(f'Choose an attachment index between 0 and {len(names) - 1}')
        try:
            data = self.request('GET', f'messages/{mid}/attachments/{attachment_index}')
        except RuntimeError as exc:
            if not str(exc).startswith('HTTP 404:') or attachment_index != 0:
                raise
            data = self.request('GET', f'messages/{mid}/attachment')
        # Never overwrite files or use sender-controlled filenames as paths.
        path = Path(output).expanduser()
        with path.open('xb') as target:
            target.write(data)
        print(f'Saved {len(data)} bytes to {safe(path)}')

    def attach(self, ref, filename):
        mid = self.resolve(ref)
        with Path(filename).expanduser().open('rb') as source:
            data = source.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError('Attachment exceeds 16 MiB')
        self.request('PUT', f'messages/{mid}/attachment', data)
        print('Attachment uploaded. Original attachment label is unchanged.')

    def junk(self, ref):
        mid = self.resolve(ref)
        health = json.loads(self.request('GET', 'health'))
        if 'imap-junk' not in health.get('features', []):
            raise RuntimeError('The running server does not support moving mail to Junk.')
        self.request('POST', f'messages/{mid}/junk', b'')
        print('Moved the inbox message to Junk.')

    def trash(self, ref):
        mid = self.resolve(ref)
        health = json.loads(self.request('GET', 'health'))
        if 'imap-trash' not in health.get('features', []):
            raise RuntimeError('The running server does not support moving mail to Trash.')
        self.request('POST', f'messages/{mid}/trash', b'')
        print('Moved the message to Trash. It remains available in that folder.')


def parser():
    p = argparse.ArgumentParser(description='Private terminal mail; no Internet SMTP delivery')
    p.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    p.add_argument('--mailbox', help='Use this mailbox for this command/session (shared access)')
    sub = p.add_subparsers(dest='command', required=True)
    init = sub.add_parser('init', help='Save connection settings (never the token)')
    init.add_argument('--address', required=True)
    init.add_argument('--url', default='http://127.0.0.1:8787')
    init.add_argument('--ssh', default='', help='SSH destination or alias; optional')
    init.add_argument('--server-port', type=int, default=8787,
                      help='remote Mailbridge API port used by the SSH tunnel')
    for cmd in ['shell', 'connect', 'health', 'inbox', 'sent', 'drafts', 'all', 'folders']:
        sub.add_parser(cmd)
    folder = sub.add_parser('folder', help='List messages in an IMAP folder')
    folder.add_argument('name')
    junk = sub.add_parser('junk', help='List Junk, or move an inbox message there')
    junk.add_argument('message', nargs='?')
    trash = sub.add_parser('trash', help='List Trash, or move a message there')
    trash.add_argument('message', nargs='?')
    opener = sub.add_parser('open', help='Open a numbered link from the last read message in this session')
    opener.add_argument('number', type=int)
    search = sub.add_parser('search', help='Search mailbox addresses, subject, filename and body')
    search.add_argument('query', nargs='+')
    search.add_argument('--folder', choices=['inbox', 'sent', 'all'], default='inbox')
    send = sub.add_parser('send')
    send.add_argument('to'); send.add_argument('--subject', required=True)
    send.add_argument('--body', required=True); send.add_argument('--file')
    send.add_argument('--internet', action='store_true', help='also submit through the server Postfix queue')
    read = sub.add_parser('read'); read.add_argument('message')
    reply = sub.add_parser('reply'); reply.add_argument('message')
    reply.add_argument('--body', required=True); reply.add_argument('--file')
    reply.add_argument('--internet', action='store_true', help='also submit through the server Postfix queue')
    download = sub.add_parser('download'); download.add_argument('message'); download.add_argument('output')
    download.add_argument('--attachment', type=int, default=0, help='zero-based attachment index (default 0)')
    attach = sub.add_parser('attach'); attach.add_argument('message'); attach.add_argument('file')
    delivery = sub.add_parser('delivery-status'); delivery.add_argument('message')
    submit = sub.add_parser('deliver'); submit.add_argument('message')
    return p


def execute(client, args):
    cmd = args.command
    if cmd in ('inbox', 'sent', 'drafts', 'all'):
        client.listing(cmd)
    elif cmd == 'folders':
        for name in client.folder_names():
            print(safe(name))
    elif cmd == 'folder':
        client.list_folder(args.name)
    elif cmd == 'junk':
        if args.message:
            client.junk(args.message)
        else:
            client.listing('junk')
    elif cmd == 'trash':
        if args.message:
            client.trash(args.message)
        else:
            client.listing('trash')
    elif cmd == 'search':
        client.listing(args.folder, ' '.join(args.query))
    elif cmd == 'health':
        print(client.request('GET', 'health').decode())
    elif cmd == 'delivery-status':
        print(client.request('GET', f'messages/{client.resolve(args.message)}/delivery-status').decode())
    elif cmd == 'deliver':
        client.redeliver(args.message)
    elif cmd == 'read':
        client.read(args.message)
    elif cmd == 'open':
        client.open_link(args.number)
    elif cmd == 'send':
        client.send(args.to, args.subject, args.body, args.file, internet=args.internet)
    elif cmd == 'reply':
        client.reply(args.message, args.body, args.file, internet=args.internet)
    elif cmd == 'download':
        client.download(args.message, args.output, args.attachment)
    elif cmd == 'attach':
        client.attach(args.message, args.file)
    else:
        raise ValueError('Use inbox, sent, all, folders, folder, junk, trash, read, send, reply, download, attach, or health')


def shell(client):
    print('Mailbridge private mail — ' + client.address)
    client.listing('inbox')
    print('Commands: inbox, search WORDS, sent, drafts, junk [NUMBER], trash [NUMBER], folders, folder NAME, all, read NUMBER, open LINK_NUMBER, compose, reply NUMBER, download NUMBER "PATH", help, quit')
    while True:
        try:
            line = input('mailbridge> ').strip()
            if not line:
                continue
            if line in ('quit', 'exit'):
                return
            if line == 'help':
                parser().print_help()
                print('compose prompts for a new message; reply NUMBER prompts for a reply.')
                continue
            if line == 'compose' or re.fullmatch(r'reply [a-f0-9]+', line):
                ref = line.split(' ', 1)[1] if line.startswith('reply ') else None
                to = input('To: ').strip() if not ref else None
                subject = input('Subject: ') if not ref else None
                print('Message (a single dot on its own line finishes):')
                lines = []
                while True:
                    value = input()
                    if value == '.':
                        break
                    lines.append(value)
                filename = input('Attachment path (Enter for none): ').strip().strip('"') or None
                if ref:
                    client.reply(ref, '\n'.join(lines), filename)
                else:
                    client.send(to, subject, '\n'.join(lines), filename)
                continue
            # Keep Windows backslashes intact; double-quote paths containing spaces.
            parts = [x[1:-1] if len(x) >= 2 and x[0] == x[-1] and x[0] in "\\\"'" else x
                     for x in shlex.split(line, posix=False)]
            execute(client, parser().parse_args(parts))
        except EOFError:
            return
        except KeyboardInterrupt:
            print('\nCancelled. Type quit to exit.')
        except SystemExit:
            pass
        except (OSError, ValueError, RuntimeError) as exc:
            print('Error: ' + safe(exc), file=sys.stderr)


def main():
    args = parser().parse_args()
    if args.command == 'init':
        if not 1024 <= args.server_port <= 65535:
            raise ValueError('Server port must be between 1024 and 65535')
        config = {'address': valid_address(args.address), 'url': args.url, 'ssh': args.ssh,
                  'server_port': args.server_port}
        Client(config, '')  # Validate before persisting.
        args.config.parent.mkdir(parents=True, exist_ok=True)
        with args.config.open('x', encoding='utf-8') as out:
            json.dump(config, out, indent=2)
        print('Settings saved to ' + str(args.config))
        return
    config = json.loads(args.config.read_text(encoding='utf-8-sig'))
    if args.mailbox:
        config['address'] = valid_address(args.mailbox)
    if args.command == 'connect':
        command = tunnel_command(config)
        print('Keep this terminal open for the SSH tunnel. Open Mailbridge in another terminal.', flush=True)
        result = subprocess.run(command)
        if result.returncode:
            raise RuntimeError('SSH tunnel exited unsuccessfully')
        return
    token = os.environ.get('MAILBRIDGE_TOKEN') or getpass.getpass('Mailbridge token (hidden): ')
    client = Client(config, token)
    if args.command == 'shell':
        client.request('GET', 'health')
        shell(client)
    else:
        execute(client, args)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print('Error: ' + safe(exc), file=sys.stderr)
        sys.exit(1)
    except (EOFError, KeyboardInterrupt):
        print('\nCancelled.', file=sys.stderr)
        sys.exit(130)
