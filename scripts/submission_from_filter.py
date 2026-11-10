#!/usr/bin/env python3
"""Sender ownership Milter with explicit capture/discard or queue acceptance.

Queue mode validates ownership without capturing or modifying message contents.
Postfix remains responsible for durable queue acceptance and actual delivery.
"""
import argparse
import base64
from email import policy
import json
import os
from pathlib import Path
import pwd
import re
import socket
import socketserver
import struct
import uuid

MAX_HEADERS = 65536
MAX_BODY = 1024 * 1024
ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
ADDRESS = re.compile(rf"{ATOM}(?:\.{ATOM})*@(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\Z")


class PolicyError(ValueError):
    pass


def canonical(address):
    if not ADDRESS.fullmatch(address):
        raise PolicyError('Unsupported or malformed address')
    # Pilot identities and Postfix texthash keys are ASCII, case insensitive.
    return address.lower()


def read_owners(path):
    owners = {}
    for line in Path(path).read_text(encoding='ascii').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        address, identities = line.split(None, 1)
        address = canonical(address)
        if address in owners:
            raise PolicyError('Duplicate owner map entry')
        owners[address] = {canonical(identity.strip()) for identity in identities.split(',')}
    if not owners:
        raise PolicyError('Empty owner map')
    return owners


def mailbox(value):
    value = re.sub(r'\r?\n[ \t]+', ' ', value)
    if any(ord(char) < 32 and char != '\t' for char in value) or '\x7f' in value:
        raise PolicyError('Control character in sender header')
    try:
        header = policy.default.header_factory('From', value)
        if header.defects or any(group.display_name is not None for group in header.groups):
            raise PolicyError('Malformed or grouped sender header')
        if len(header.addresses) != 1:
            raise PolicyError('Exactly one sender address required')
        return canonical(header.addresses[0].addr_spec)
    except (ValueError, IndexError, AttributeError) as error:
        raise PolicyError('Malformed sender header') from error


def validate(headers, identity, owners):
    if not identity:
        raise PolicyError('Authenticated identity required')
    identity = canonical(identity)
    selected = {'from': [], 'sender': []}
    for name, value in headers:
        name = name.lower()
        if name.startswith('resent-'):
            raise PolicyError('Resent headers are unsupported in this pilot')
        if name in selected:
            selected[name].append(value)
    if len(selected['from']) != 1 or len(selected['sender']) > 1:
        raise PolicyError('Exactly one From header and at most one Sender required')
    for values in selected.values():
        for value in values:
            if identity not in owners.get(mailbox(value), set()):
                raise PolicyError('Visible sender is not owned by authenticated account')


def frame(command, data=b''):
    payload = command + data
    return struct.pack('!I', len(payload)) + payload


class Handler(socketserver.BaseRequestHandler):
    def exact(self, size):
        result = bytearray()
        while len(result) < size:
            chunk = self.request.recv(size - len(result))
            if not chunk:
                raise EOFError
            result.extend(chunk)
        return bytes(result)

    def handle(self):
        self.request.settimeout(120)
        pending_identity = None
        identity = None
        headers, body = [], bytearray()
        header_size = 0
        body_size = 0
        validated = False
        try:
            while True:
                size = struct.unpack('!I', self.exact(4))[0]
                if not 1 <= size <= MAX_BODY + 1:
                    return
                packet = self.exact(size)
                command, data = packet[:1], packet[1:]
                response = b'c'
                if command == b'O':
                    if len(data) != 12:
                        return
                    version, actions, protocol = struct.unpack('!III', data)
                    if version < 6:
                        self.request.sendall(frame(b't'))
                        return
                    # Receive every callback, request no modification capabilities.
                    self.request.sendall(frame(b'O', struct.pack('!III', 6, 0, 0)))
                    continue
                if command == b'D':
                    if data[:1] == b'M':
                        fields = data[1:].split(b'\0')
                        macros = dict(zip(fields[0::2], fields[1::2]))
                        value = macros.get(b'{auth_authen}', macros.get(b'auth_authen', b''))
                        pending_identity = value.decode('ascii') if value else None
                    continue
                if command in (b'Q', b'K'):
                    return
                if command in (b'A', b'M'):
                    identity = pending_identity if command == b'M' else None
                    pending_identity = None
                    headers, body = [], bytearray()
                    header_size, validated = 0, False
                    body_size = 0
                    if command == b'A':
                        continue
                elif command == b'L':
                    fields = data.split(b'\0')
                    if len(fields) != 3 or fields[-1]:
                        raise PolicyError('Malformed Milter header')
                    name = fields[0].decode('ascii')
                    value = fields[1].decode('utf-8')
                    if not re.fullmatch(r'[!-9;-~]+', name):
                        raise PolicyError('Invalid header field name')
                    header_size += len(data)
                    if header_size > MAX_HEADERS:
                        raise PolicyError('Header limit exceeded')
                    headers.append((name, value))
                elif command == b'N':
                    validate(headers, identity, self.server.owners)
                    validated = True
                elif command == b'B':
                    body_size += len(data)
                    if body_size > MAX_BODY:
                        raise PolicyError('Pilot message limit exceeded')
                    if not self.server.queue_only:
                        body.extend(data)
                elif command == b'E':
                    if not validated:
                        raise PolicyError('Header validation incomplete')
                    validate(headers, identity, self.server.owners)
                    if self.server.queue_only:
                        # ACCEPT leaves the unmodified message in Postfix's queue path.
                        # This is not confirmation of final delivery or durable storage.
                        response = b'a'
                    else:
                        capture = self.server.capture_dir / (uuid.uuid4().hex + '.json')
                        with open(capture, 'x', encoding='utf-8') as output:
                            json.dump({'identity': identity, 'headers': headers,
                                       'body_base64': base64.b64encode(body).decode('ascii')}, output)
                            output.flush()
                            os.fsync(output.fileno())
                        response = b'd'
                    identity, headers, body, validated = None, [], bytearray(), False
                    body_size = 0
                elif command not in (b'C', b'H', b'T', b'R', b'U', b'M'):
                    self.request.sendall(frame(b't'))
                    return
                self.request.sendall(frame(response))
        except PolicyError:
            try:
                self.request.sendall(frame(b'y', b'550 5.7.1 Sender ownership policy rejected message\0'))
            except OSError:
                pass
        except (OSError, EOFError, UnicodeError, ValueError):
            # Disconnect or temporary failure never acknowledges a message.
            return


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    queue_only = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--owners', required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--capture-dir', help='Privately capture test mail, then DISCARD')
    mode.add_argument('--queue', action='store_true', help='Validate and allow Postfix queueing; do not capture')
    parser.add_argument('--user')
    args = parser.parse_args()
    os.umask(0o077)
    owners = read_owners(args.owners)
    if args.user:
        account = pwd.getpwnam(args.user)
        os.initgroups(account.pw_name, account.pw_gid)
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
    with Server(args.socket, Handler) as server:
        os.chmod(args.socket, 0o600)
        server.owners = owners
        server.queue_only = args.queue
        server.capture_dir = Path(args.capture_dir) if args.capture_dir else None
        server.serve_forever()


if __name__ == '__main__':
    main()
