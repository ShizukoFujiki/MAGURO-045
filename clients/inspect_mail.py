"""Read-only IMAP header/source inspection using a mailbox password, not API tokens.

Public service is not provisioned by this client. TLS verification is mandatory.
"""
import argparse
from email.parser import BytesHeaderParser
from email.policy import default
import getpass
import imaplib
import re
import ssl
import sys

from shared_mailbox import safe, save_original

MAX_RAW = 25 * 1024 * 1024 + 65536
MAX_HEADERS = 65536
MAX_UIDS = 1000


def number(value):
    value = str(value)
    if not re.fullmatch(r'[1-9][0-9]{0,9}', value) or int(value) > 0xffffffff:
        raise ValueError('Use a positive IMAP UID/UIDVALIDITY')
    return value


def ok(result):
    status, data = result
    if status != 'OK':
        raise ValueError('IMAP read failed')
    return data


def literals(data, uid):
    parts = [item for item in data if isinstance(item, tuple)]
    if (len(parts) != 1 or len(parts[0]) != 2 or not isinstance(parts[0][0], bytes)
            or not isinstance(parts[0][1], bytes)
            or re.findall(rb'\bUID ([0-9]+)\b', parts[0][0]) != [uid.encode()]):
        raise ValueError('Missing or ambiguous message response')
    sizes = re.findall(rb'\{([0-9]+)\}$', parts[0][0])
    if len(sizes) != 1 or int(sizes[0]) != len(parts[0][1]):
        raise ValueError('Message literal size differs from response metadata')
    return parts[0][1]


class Mailbox:
    def __init__(self, host, account, password, *, port=993, ca_file=None, connect=None):
        if (not isinstance(host, str) or len(host) > 253 or not re.fullmatch(r'[A-Za-z0-9.-]+', host)
                or not isinstance(account, str) or len(account) > 254
                or not re.fullmatch(r'[a-z0-9._+\-]+@[a-z0-9._\-]+', account)
                or type(port) is not int or not 1 <= port <= 65535
                or not isinstance(password, str) or not password or len(password) > 1024):
            raise ValueError('Invalid mailbox connection settings')
        context = ssl.create_default_context(cafile=ca_file)
        self.client = (connect or imaplib.IMAP4_SSL)(host, port, ssl_context=context, timeout=20)
        try:
            ok(self.client.login(account, password))
        except Exception:
            self.client.shutdown()
            raise

    def close(self):
        try:
            self.client.logout()
        except (OSError, imaplib.IMAP4.error):
            try:
                self.client.shutdown()
            except (OSError, imaplib.IMAP4.error):
                pass

    def select(self, folder='INBOX', *, validity=None):
        if (not isinstance(folder, str) or not folder or len(folder) > 200
                or any(ord(c) < 32 or ord(c) > 126 for c in folder)):
            raise ValueError('Use a supported ASCII mailbox name')
        quoted = '"' + folder.replace('\\', '\\\\').replace('"', '\\"') + '"'
        ok(self.client.select(quoted, readonly=True))
        _, values = self.client.response('UIDVALIDITY')
        if not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], bytes):
            raise ValueError('Missing UIDVALIDITY')
        actual = number(values[0].decode('ascii'))
        if validity is not None and actual != number(validity):
            raise ValueError('Mailbox identity changed; list messages again')
        return actual

    def listing(self, folder='INBOX'):
        validity = self.select(folder)
        data = ok(self.client.uid('SEARCH', None, 'ALL'))
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], bytes):
            raise ValueError('Unsupported UID listing')
        uids = data[0].split()
        if len(uids) > MAX_UIDS or len(set(uids)) != len(uids):
            raise ValueError('Mailbox listing exceeds limits or contains duplicate UIDs')
        return validity, [number(uid.decode('ascii')) for uid in uids]

    def fetch(self, uid, validity, *, folder='INBOX', headers=False):
        uid = number(uid)
        self.select(folder, validity=validity)
        meta = ok(self.client.uid('FETCH', uid, '(UID RFC822.SIZE)'))
        rows = [v for v in meta if isinstance(v, bytes) and v != b')']
        if (len(rows) != 1 or re.findall(rb'\bUID ([0-9]+)\b', rows[0]) != [uid.encode()]):
            raise ValueError('Missing or ambiguous message size response')
        sizes = re.findall(rb'\bRFC822.SIZE ([0-9]+)\b', rows[0])
        if len(sizes) != 1 or not 0 < int(sizes[0]) <= MAX_RAW:
            raise ValueError('Message exceeds supported inspection size')
        query = '(UID BODY.PEEK[HEADER])' if headers else '(UID BODY.PEEK[])'
        raw = literals(ok(self.client.uid('FETCH', uid, query)), uid)
        if headers:
            if len(raw) > MAX_HEADERS or len(raw) > int(sizes[0]):
                raise ValueError('Headers exceed inspection size')
        elif len(raw) != int(sizes[0]):
            raise ValueError('Message size changed while reading')
        return raw


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', required=True)
    p.add_argument('--account', required=True)
    p.add_argument('--port', type=int, default=993)
    p.add_argument('--ca-file', help='Optional trusted private-pilot CA; certificate verification stays enabled')
    p.add_argument('--folder', default='INBOX')
    commands = p.add_subparsers(dest='command', required=True)
    commands.add_parser('list')
    for name in ('headers', 'download'):
        command = commands.add_parser(name)
        command.add_argument('uid')
        command.add_argument('--uidvalidity', required=True)
        command.add_argument('--output', required=name == 'download')
    args = p.parse_args()
    mailbox = None
    try:
        mailbox = Mailbox(args.host, args.account, getpass.getpass('Mailbox password: '),
                          port=args.port, ca_file=args.ca_file)
        if args.command == 'list':
            validity, uids = mailbox.listing(args.folder)
            print('UIDVALIDITY: ' + validity)
            for uid in uids[-20:][::-1]:
                raw = mailbox.fetch(uid, validity, folder=args.folder, headers=True)
                header = BytesHeaderParser(policy=default).parsebytes(raw)
                summary = ' | '.join(str(header.get(k, ''))[:512] for k in ('Date', 'From', 'Subject'))
                print('UID: ' + uid + '  ' + safe(summary).replace('\n', ' ').replace('\r', ' '))
            if len(uids) > 20:
                print('Showing the newest 20 UIDs in this folder.')
        else:
            raw = mailbox.fetch(args.uid, args.uidvalidity, folder=args.folder,
                                headers=args.command == 'headers')
            if args.output:
                save_original(args.output, raw)
                print('Saved in the requested private file.')
            else:
                print(safe(raw.decode('utf-8', errors='replace')))
        return 0
    except (OSError, ValueError, RuntimeError, EOFError, UnicodeError, imaplib.IMAP4.error):
        print('Inspection failed; check login, trusted server, mailbox identity and private output path.', file=sys.stderr)
        return 1
    finally:
        if mailbox is not None:
            mailbox.close()


if __name__ == '__main__':
    raise SystemExit(main())
