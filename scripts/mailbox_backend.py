"""Private read-only IMAP adapter for the isolated C API pilot, not deployment."""
import argparse
from contextlib import closing
from email import policy
from email.parser import BytesParser
import hashlib
import hmac
import imaplib
import json
import os
from pathlib import Path
import re
import signal
import socket
import socketserver
import sqlite3
import ssl
import stat
import struct
import threading

from ack_inbound import private_bytes
from mailbox_delivery import ADDRESS, DELIVERY_HEADER, MAX_RAW, private_file, wire_message
from mailbox_ingress_owner import legacy_writers, OwnershipRequired
from mailbox_reconcile import (LIST_ROW, MAX_CANDIDATES, MAX_FOLDERS, locate,
                               MessageNotFound, checked)
from mailbox_inventory import directory

MAX_RECORDS = 20
MAX_RESPONSE = MAX_RAW + 65536
MAX_JOURNAL_BYTES = 2 * MAX_RAW
MAX_INBOX_UIDS = 1000
MAX_HEADER_BYTES = 65536
MAX_HEADER_FETCH = MAX_HEADER_BYTES + 1
MAX_LIST_RESPONSE = 1024 * 1024


def checked(status, data):
    if status != 'OK':
        raise ValueError('IMAP read failed')
    return data


def inbox_id(uidvalidity, uid):
    return f'{uidvalidity:08x}{uid:08x}' + ('0' * 16)


def decode_inbox_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value) or value[16:] != '0' * 16:
        raise ValueError('Invalid inbox message identity')
    uidvalidity, uid = int(value[:8], 16), int(value[8:16], 16)
    if not uidvalidity or not uid:
        raise ValueError('Invalid inbox message identity')
    return uidvalidity, uid


def selected_inbox(client):
    checked(*client.select('INBOX', readonly=True))
    _, values = client.response('UIDVALIDITY')
    if (not values or len(values) != 1 or not isinstance(values[0], bytes)
            or not values[0].isdigit() or not 0 < int(values[0]) <= 0xffffffff):
        raise ValueError('Missing or invalid INBOX UIDVALIDITY')
    return int(values[0])


def fetch_inbox_header(client, uid):
    data = checked(*client.uid('FETCH', str(uid),
                               '(UID RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])'))
    parts = [item for item in data if isinstance(item, tuple) and len(item) == 2]
    if not parts:
        return None
    if len(parts) != 1 or not all(isinstance(part, bytes) for part in parts[0]):
        raise ValueError('Incomplete IMAP header response')
    description, header = parts[0]
    returned = re.findall(rb'\bUID\s+(\d+)\b', description)
    sizes = re.findall(rb'\bRFC822\.SIZE\s+(\d+)\b', description)
    if (returned != [str(uid).encode('ascii')] or len(sizes) != 1
            or len(header) > MAX_HEADER_BYTES):
        raise PilotLimit('IMAP message or header exceeds pilot limit')
    return header, int(sizes[0])


def fetch_inbox_raw(client, uid, expected_size):
    if expected_size > MAX_RAW:
        raise PilotLimit('IMAP message exceeds original download limit')
    data = checked(*client.uid('FETCH', str(uid), '(UID BODY.PEEK[])'))
    parts = [item for item in data if isinstance(item, tuple) and len(item) == 2]
    if not parts:
        return None
    if len(parts) != 1 or not all(isinstance(part, bytes) for part in parts[0]):
        raise ValueError('Incomplete IMAP message response')
    description, raw = parts[0]
    returned = re.findall(rb'\bUID\s+(\d+)\b', description)
    if returned != [str(uid).encode('ascii')] or len(raw) != expected_size or len(raw) > MAX_RAW:
        raise ValueError('IMAP message identity or size changed')
    return raw


def fetch_full_headers(client, uid):
    data = checked(*client.uid('FETCH', str(uid),
                               f'(UID BODY.PEEK[HEADER]<0.{MAX_HEADER_FETCH}>)'))
    parts = [item for item in data if isinstance(item, tuple) and len(item) == 2]
    if not parts:
        return None
    if len(parts) != 1 or not all(isinstance(part, bytes) for part in parts[0]):
        raise ValueError('Incomplete IMAP header response')
    description, header = parts[0]
    returned = re.findall(rb'\bUID\s+(\d+)\b', description)
    if (returned != [str(uid).encode('ascii')] or len(header) > MAX_HEADER_BYTES
            or not header.endswith(b'\r\n\r\n')):
        raise PilotLimit('IMAP message headers exceed pilot limit or are incomplete')
    return header


def locate_journal_headers(client, delivery_id, original):
    """Return exact headers after matching the journal marker, without fetching bodies."""
    expected = wire_message(original, delivery_id).split(b'\r\n\r\n', 1)[0] + b'\r\n\r\n'
    rows = checked(*client.list())
    if not isinstance(rows, list) or not rows or len(rows) > MAX_FOLDERS:
        raise ValueError('Unsupported or oversized folder listing')
    matches = []
    candidates = 0
    for row in rows:
        match = (LIST_ROW.fullmatch(row) if isinstance(row, bytes)
                 and b'\r' not in row and b'\n' not in row else None)
        if match is None:
            raise ValueError('Unsupported folder listing')
        flags, folder = match.groups()
        if b'\\noselect' in flags.lower().split():
            continue
        checked(*client.select(folder, readonly=True))
        _, validity = client.response('UIDVALIDITY')
        if (not validity or len(validity) != 1 or not isinstance(validity[0], bytes)
                or not validity[0].isdigit() or not 0 < int(validity[0]) <= 0xffffffff):
            raise ValueError('Missing or invalid mailbox UIDVALIDITY')
        result = checked(*client.uid('SEARCH', None, 'HEADER', DELIVERY_HEADER, delivery_id))
        if len(result) != 1 or not isinstance(result[0], bytes):
            raise ValueError('Invalid mailbox search response')
        uids = result[0].split()
        candidates += len(uids)
        if candidates > MAX_CANDIDATES:
            raise ValueError('Too many delivery candidates')
        for uid in uids:
            if not uid.isdigit() or not 0 < int(uid) <= 0xffffffff:
                raise ValueError('Invalid message UID')
            header = fetch_full_headers(client, int(uid))
            if header is None:
                continue
            parsed = BytesParser(policy=policy.default).parsebytes(header, headersonly=True)
            values = [str(value).strip() for value in parsed.get_all(DELIVERY_HEADER, [])]
            if values != [delivery_id] or not header.endswith(expected):
                raise ValueError('Original message headers could not be confirmed')
            matches.append(header)
            if len(matches) > 1:
                raise ValueError('Multiple copies match; manual review required')
    if not matches:
        raise MessageNotFound('No confirmed message headers found')
    return matches[0]


class PilotLimit(ValueError):
    pass


def private_directory(path):
    info = Path(path).lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Adapter directories must be private and owned by this user')


def load_config(path):
    config = json.loads(private_bytes(Path(path), 65536))
    if not Path(config['journal']).is_absolute():
        raise ValueError('Use an absolute journal path')
    private_directory(config['journal'])
    imap = config['imap']
    if (imap.get('connect_host') != '127.0.0.1' or not isinstance(imap.get('port'), int)
            or not 1024 <= imap['port'] <= 65535 or not imap.get('host') or not imap.get('ca_file')):
        raise ValueError('Configure loopback IMAP with explicit hostname and trusted CA')
    accounts = config['accounts']
    if not isinstance(accounts, list) or not 1 <= len(accounts) <= 8:
        raise ValueError('Configure one to eight explicit pilot accounts')
    seen = set()
    for account in accounts:
        digest = account['token_sha256']
        if (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
                or digest in seen or not ADDRESS.fullmatch(account['address'])
                or not isinstance(account.get('password'), str) or not account['password']):
            raise ValueError('Invalid or duplicated account credential configuration')
        seen.add(digest)
    ownership_root = config.get('ingress_ownership')
    if ownership_root is not None:
        if not isinstance(ownership_root, str) or not Path(ownership_root).is_absolute():
            raise ValueError('Ingress ownership must be an explicit absolute directory')
        with directory(ownership_root) as fd:
            from mailbox_ingress_owner import read as read_ownership
            read_ownership(fd)
    return config


def imap_session(config, account):
    settings = config['imap']
    context = ssl.create_default_context(cafile=settings['ca_file'])
    class LocalTLS(imaplib.IMAP4_SSL):
        def _create_socket(self, timeout):
            sock = socket.create_connection((settings['connect_host'], self.port), timeout)
            try:
                return self.ssl_context.wrap_socket(sock, server_hostname=settings['host'])
            except BaseException:
                sock.close()
                raise
    client = LocalTLS(settings['host'], settings['port'], ssl_context=context, timeout=10)
    try:
        client.login(account['address'], account['password'])
    except BaseException:
        client.shutdown()
        raise
    return client


def records(config, address, delivery_id=None, after=None):
    directory = Path(config['journal'])
    private_directory(directory)
    database = directory / 'delivery.sqlite'
    fd = private_file(database, create=False)
    os.close(fd)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        sql = (" FROM deliveries WHERE recipient=? "
               "AND state IN ('attempted','delivered') AND delivery_id IS NOT NULL")
        args = [address]
        if delivery_id is not None:
            sql += ' AND delivery_id=?'
            args.append(delivery_id)
        if after is not None:
            sql += ' AND delivery_id>?'
            args.append(after)
        # Both queries share a snapshot: a concurrent journal update cannot
        # replace the bounded input between preflight and materialization.
        db.execute('BEGIN')
        sizes = db.execute('SELECT delivery_id,length(raw)' + sql + ' ORDER BY delivery_id LIMIT ?',
                           [*args, MAX_RECORDS + 1]).fetchall()
        if MAX_RECORDS < 1:
            raise PilotLimit('Pilot journal input limit exceeded')
        ids = [item[0] for item in sizes]
        if (any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value) for value in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('Invalid or duplicated journal delivery identity')
        count, total = 0, 0
        for _, size in sizes[:MAX_RECORDS]:
            if size is None or size > MAX_RAW:
                if count:
                    break
                raise PilotLimit('Pilot journal input limit exceeded')
            if total + size > MAX_JOURNAL_BYTES:
                if count:
                    break
                raise PilotLimit('Pilot journal input limit exceeded')
            total += size
            count += 1
        rows = db.execute('SELECT delivery_id,digest,raw' + sql + ' ORDER BY delivery_id LIMIT ?',
                          [*args, count]).fetchall()
        return rows, len(sizes) > count


def imap_inbox_read(config, account, raw_id=None, headers_id=None, after=None):
    cursor_uid = None
    requested_validity = None
    if raw_id is not None or headers_id is not None:
        requested_validity, cursor_uid = decode_inbox_id(raw_id or headers_id)
    elif after is not None:
        requested_validity, cursor_uid = decode_inbox_id(after)
    client = imap_session(config, account)
    try:
        validity = selected_inbox(client)
        if requested_validity is not None and requested_validity != validity:
            return 409, b'Inbox changed; restart the listing\n'
        if headers_id is not None:
            header = fetch_full_headers(client, cursor_uid)
            return (404, b'Not found\n') if header is None else (200, header)
        if raw_id is not None:
            header, size = fetch_inbox_header(client, cursor_uid)
            if header is None:
                return 404, b'Not found\n'
            raw = fetch_inbox_raw(client, cursor_uid, size)
            return (404, b'Not found\n') if raw is None else (200, raw)

        data = checked(*client.uid('SEARCH', None, 'ALL'))
        if len(data) != 1 or not isinstance(data[0], bytes):
            raise ValueError('Invalid IMAP inbox search response')
        values = data[0].split()
        if (len(values) > MAX_INBOX_UIDS or any(not item.isdigit() or not 0 < int(item) <= 0xffffffff
                                                 for item in values)
                or len(set(values)) != len(values)):
            raise PilotLimit('INBOX listing exceeds pilot limit')
        uids = sorted(int(item) for item in values if cursor_uid is None or int(item) > cursor_uid)
        selected = uids[:MAX_RECORDS]
        messages = []
        for uid in selected:
            fetched = fetch_inbox_header(client, uid)
            if fetched is None:
                # A concurrent expunge after SEARCH is a transiently stale view;
                # skip it and let the next listing start from the caller's cursor.
                continue
            header, _ = fetched
            parsed = BytesParser(policy=policy.default).parsebytes(header, headersonly=True)
            messages.append({'id': inbox_id(validity, uid), 'folder': 'INBOX',
                             'uidvalidity': validity, 'uid': uid,
                             'subject': str(parsed.get('Subject', ''))[:2048],
                             'from': str(parsed.get('From', ''))[:2048],
                             'to': str(parsed.get('To', ''))[:2048]})
        more = len(uids) > MAX_RECORDS
        next_cursor = inbox_id(validity, selected[-1]) if more and selected else None
        result = {'account': account['address'], 'messages': messages, 'next_cursor': next_cursor}
        body = json.dumps(result, ensure_ascii=True).encode()
        if len(body) > MAX_LIST_RESPONSE:
            raise PilotLimit('INBOX listing response exceeds pilot limit')
        return 200, body
    finally:
        try:
            client.logout()
        except (OSError, imaplib.IMAP4.error):
            client.shutdown()


def mailbox_read(config, account, path):
    inbox_cursor = re.fullmatch(r'/v1/mailbox/inbox\?after=([0-9a-f]{32})', path)
    if path == '/v1/mailbox/inbox':
        return imap_inbox_read(config, account)
    if inbox_cursor:
        return imap_inbox_read(config, account, after=inbox_cursor.group(1))
    inbox_raw = re.fullmatch(r'/v1/mailbox/inbox/([0-9a-f]{32})/raw', path)
    if inbox_raw:
        return imap_inbox_read(config, account, raw_id=inbox_raw.group(1))
    inbox_headers = re.fullmatch(r'/v1/mailbox/inbox/([0-9a-f]{32})/headers', path)
    if inbox_headers:
        return imap_inbox_read(config, account, headers_id=inbox_headers.group(1))
    raw_id = None
    headers_id = None
    after = None
    cursor = re.fullmatch(r'/v1/mailbox/messages\?after=([0-9a-f]{32})', path)
    if cursor:
        after = cursor.group(1)
    elif path != '/v1/mailbox/messages':
        match = re.fullmatch(r'/v1/mailbox/messages/([0-9a-f]{32})/(raw|headers)', path)
        if match is None:
            return 404, b'Not found\n'
        if match.group(2) == 'raw':
            raw_id = match.group(1)
        else:
            headers_id = match.group(1)
    selected_id = raw_id or headers_id
    rows, more = records(config, account['address'], selected_id, after)
    if selected_id is not None and (more or len(rows) > 1):
        raise ValueError('Ambiguous journal identity')
    if selected_id is not None and not rows:
        return 404, b'Not found\n'
    messages = []
    if not rows:
        return 200, json.dumps({'account': account['address'], 'messages': [], 'next_cursor': None}).encode()
    client = imap_session(config, account)
    try:
        for delivery_id, digest, raw in rows:
            if (not re.fullmatch(r'[0-9a-f]{32}', delivery_id) or len(raw) > MAX_RAW
                    or hashlib.sha256(raw).hexdigest() != digest):
                raise ValueError('Invalid journal input')
            try:
                if headers_id is not None:
                    return 200, locate_journal_headers(client, delivery_id, raw)
                evidence = locate(client, delivery_id, raw, include_message=True)
            except MessageNotFound:
                if selected_id is not None:
                    return 404, b'Not found\n'
                continue
            message = evidence.pop('raw')
            if raw_id is not None:
                return 200, message
            headers = BytesParser(policy=policy.default).parsebytes(message, headersonly=True)
            messages.append({'id': delivery_id, **evidence,
                             'subject': str(headers.get('Subject', '')),
                             'from': str(headers.get('From', '')),
                             'to': str(headers.get('To', ''))})
    finally:
        try:
            client.logout()
        except (OSError, imaplib.IMAP4.error):
            client.shutdown()
    return 200, json.dumps({'account': account['address'], 'messages': messages,
                           'next_cursor': rows[-1][0] if more else None}, ensure_ascii=True).encode()


class Handler(socketserver.BaseRequestHandler):
    def exact(self, length):
        data = bytearray()
        while len(data) < length:
            chunk = self.request.recv(length - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
        return bytes(data)

    def field(self, low, high):
        length = struct.unpack('!I', self.exact(4))[0]
        if not low <= length <= high:
            raise ValueError('Invalid internal frame')
        return self.exact(length)

    def handle(self):
        self.request.settimeout(15)
        try:
            _, uid, _ = struct.unpack('3i', self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid():
                return
            token = self.field(32, 256)
            path = self.field(1, 255).decode('ascii')
            if not re.fullmatch(rb'[A-Za-z0-9_-]{32,256}', token):
                raise ValueError('Invalid credential format')
            digest = hashlib.sha256(token).hexdigest()
            accounts = [account for account in self.server.config['accounts']
                        if hmac.compare_digest(account['token_sha256'], digest)]
            if len(accounts) != 1:
                code, body = 401, b'Unauthorized\n'
            else:
                code, body = mailbox_read(self.server.config, accounts[0], path)
                if len(body) > MAX_RESPONSE:
                    code, body = 413, b'Pilot response limit exceeded\n'
        except PilotLimit:
            code, body = 413, b'Pilot journal input limit exceeded\n'
        except (OSError, EOFError, ValueError, TypeError, KeyError, sqlite3.Error,
                imaplib.IMAP4.error, RuntimeError):
            code, body = 503, b'Mailbox backend unavailable\n'
        try:
            self.request.sendall(struct.pack('!II', code, len(body)) + body)
        except OSError:
            pass


class LegacyWriteGateHandler(socketserver.BaseRequestHandler):
    """Hold the ownership checkpoint lock until the C API closes its socket."""
    def exact(self, length):
        data = bytearray()
        while len(data) < length:
            chunk = self.request.recv(length - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
        return bytes(data)

    def field(self):
        length = struct.unpack('!I', self.exact(4))[0]
        if not 1 <= length <= 254:
            raise ValueError('Invalid mailbox address frame')
        return self.exact(length).decode('ascii')

    def handle(self):
        self.request.settimeout(10)
        try:
            _, uid, _ = struct.unpack('3i', self.request.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid():
                return
            sender, recipient = self.field(), self.field()
            with legacy_writers(self.server.ownership_root, (sender, recipient)):
                self.request.settimeout(None)
                self.request.sendall(b'A')
                # The C API holds the checkpoint lock throughout the write.
                while self.request.recv(1):
                    raise ValueError('Unexpected gate payload')
        except OwnershipRequired:
            try:
                self.request.sendall(b'D')
            except OSError:
                pass
        except (OSError, EOFError, ValueError, TypeError, UnicodeError):
            try:
                self.request.sendall(b'E')
            except OSError:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--socket', type=Path, required=True)
    parser.add_argument('--gate-socket', type=Path,
                        help='Optional private socket for cooperating legacy C API writes')
    args = parser.parse_args()
    os.umask(0o077)
    config = load_config(args.config)
    if not args.socket.is_absolute() or len(os.fsencode(args.socket)) > 100:
        raise ValueError('Use a short absolute socket path')
    private_directory(args.socket.parent)
    if args.socket.exists() or args.socket.is_symlink():
        raise ValueError('Socket path exists; refusing to replace it')
    gate_server = None
    if args.gate_socket is not None:
        if not args.gate_socket.is_absolute() or len(os.fsencode(args.gate_socket)) > 100:
            raise ValueError('Use a short absolute gate socket path')
        if not config.get('ingress_ownership'):
            raise ValueError('Configure ingress_ownership before enabling the write gate')
        private_directory(args.gate_socket.parent)
        if args.gate_socket.exists() or args.gate_socket.is_symlink():
            raise ValueError('Gate socket path exists; refusing to replace it')
        gate_server = socketserver.ThreadingUnixStreamServer(
            str(args.gate_socket), LegacyWriteGateHandler)
        gate_server.daemon_threads = True
        gate_server.ownership_root = config['ingress_ownership']
        os.chmod(args.gate_socket, 0o600)
        threading.Thread(target=gate_server.serve_forever, daemon=True).start()
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    with socketserver.UnixStreamServer(str(args.socket), Handler) as server:
        os.chmod(args.socket, 0o600)
        server.config = config
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            args.socket.unlink(missing_ok=True)
            if gate_server is not None:
                gate_server.shutdown()
                gate_server.server_close()
                args.gate_socket.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
