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
from mailbox_delivery import ADDRESS, MAX_RAW, private_file
from mailbox_ingress_owner import legacy_writers, OwnershipRequired
from mailbox_reconcile import locate, MessageNotFound
from mailbox_inventory import directory

MAX_RECORDS = 20
MAX_RESPONSE = MAX_RAW + 65536
MAX_JOURNAL_BYTES = 2 * MAX_RAW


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


def mailbox_read(config, account, path):
    raw_id = None
    after = None
    cursor = re.fullmatch(r'/v1/mailbox/messages\?after=([0-9a-f]{32})', path)
    if cursor:
        after = cursor.group(1)
    elif path != '/v1/mailbox/messages':
        match = re.fullmatch(r'/v1/mailbox/messages/([0-9a-f]{32})/raw', path)
        if match is None:
            return 404, b'Not found\n'
        raw_id = match.group(1)
    rows, more = records(config, account['address'], raw_id, after)
    if raw_id is not None and (more or len(rows) > 1):
        raise ValueError('Ambiguous journal identity')
    if raw_id is not None and not rows:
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
                evidence = locate(client, delivery_id, raw, include_message=True)
            except MessageNotFound:
                if raw_id is not None:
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
