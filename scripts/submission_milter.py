#!/usr/bin/env python3
"""Experimental Postfix Milter for the disposable submission pilot only.

This validates the visible From header against Postfix's authenticated SASL
identity and the exact sender-owner map. It is not production-ready.
"""
import argparse
from email import policy
from email.parser import Parser
import os
from pathlib import Path
import socket
import struct
import sys

MAX_FRAME = 26 * 1024 * 1024
CONTINUE = b'c'
REJECT = b'r'
TEMPFAIL = b't'


def load_owners(path):
    owners = {}
    for number, raw_line in enumerate(Path(path).read_text(encoding='ascii').splitlines(), 1):
        line = raw_line.partition('#')[0].strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) != 2 or any('@' not in value for value in fields):
            raise ValueError(f'Invalid sender-owner entry on line {number}')
        sender, owner = (value.casefold() for value in fields)
        if sender in owners:
            raise ValueError(f'Duplicate sender-owner entry on line {number}')
        owners[sender] = owner
    if not owners:
        raise ValueError('Sender-owner map is empty')
    return owners


def visible_from_identity(values):
    if len(values) != 1 or not values[0] or '\r' in values[0] or '\n' in values[0]:
        return None
    try:
        message = Parser(policy=policy.default).parsestr(f'From: {values[0]}\n\n')
        header = message['From']
        addresses = header.addresses
        if (message.defects or header.defects or len(addresses) != 1
                or not addresses[0].username or not addresses[0].domain):
            return None
        return addresses[0].addr_spec.casefold()
    except (AttributeError, ValueError, TypeError):
        return None


def authorize(auth_identity, from_values, owners):
    """Return True only for one syntactically valid, exactly mapped From."""
    if not auth_identity or '\r' in auth_identity or '\n' in auth_identity:
        return False
    visible = visible_from_identity(from_values)
    if visible is None:
        return False
    owner = owners.get(visible)
    return owner is not None and owner == auth_identity.strip().casefold()


def recv_exact(sock, size):
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise EOFError
        chunks.extend(part)
    return bytes(chunks)


def receive_frame(sock):
    length = struct.unpack('!I', recv_exact(sock, 4))[0]
    if length < 1 or length > MAX_FRAME:
        raise ValueError('Invalid Milter frame size')
    return recv_exact(sock, length)


def send_frame(sock, command, payload=b''):
    body = command + payload
    sock.sendall(struct.pack('!I', len(body)) + body)


def nul_fields(payload):
    if not payload.endswith(b'\0'):
        raise ValueError('Malformed Milter string fields')
    return payload[:-1].split(b'\0')


def run_session(sock, owners):
    auth_identity = ''
    pending_auth_identities = []
    from_values = []
    greeted = False
    while True:
        frame = receive_frame(sock)
        command, payload = frame[:1], frame[1:]
        if command == b'O':
            if len(payload) != 12:
                raise ValueError('Malformed Milter option negotiation')
            version, _actions, _protocol = struct.unpack('!III', payload)
            send_frame(sock, b'O', struct.pack('!III', min(version, 6), 0, 0))
            greeted = True
            continue
        if not greeted:
            raise ValueError('Milter option negotiation required')
        if command == b'Q':
            return
        if command == b'A':
            auth_identity = ''
            pending_auth_identities = []
            from_values = []
            continue
        if command == b'D':
            if not payload:
                raise ValueError('Malformed Milter macro definition')
            stage = payload[:1]
            fields = nul_fields(payload[1:])
            if len(fields) % 2:
                raise ValueError('Malformed Milter macro pairs')
            if stage == b'M':
                for name, value in zip(fields[::2], fields[1::2]):
                    if name.decode('ascii', 'ignore').strip('{}') == 'auth_authen':
                        pending_auth_identities.append(value.decode('utf-8', 'replace'))
            continue
        if command == b'M':
            # Macro definitions arrive immediately before their SMTP event.
            # Bind auth_authen to this MAIL transaction only; a later MAIL
            # command without a fresh macro must not inherit the old identity.
            auth_identity = (pending_auth_identities[0]
                             if len(pending_auth_identities) == 1 else '')
            pending_auth_identities = []
            from_values = []
        elif command == b'L':
            try:
                name, value, *_ = nul_fields(payload)
                if name.decode('ascii', 'ignore').casefold() == 'from':
                    from_values.append(value.decode('utf-8', 'replace'))
            except ValueError:
                send_frame(sock, TEMPFAIL)
                continue
        elif command == b'E':
            accepted = authorize(auth_identity, from_values, owners)
            send_frame(sock, CONTINUE if accepted else REJECT)
            # Do not let one message's SASL identity authorize a later
            # transaction on the same SMTP connection.
            auth_identity = ''
            pending_auth_identities = []
            from_values = []
            continue
        elif command not in (b'C', b'H', b'M', b'R', b'T', b'N', b'B'):
            send_frame(sock, TEMPFAIL)
            continue
        send_frame(sock, CONTINUE)


def serve(path, owners, stop_event=None):
    socket_path = Path(path)
    if socket_path.exists() or socket_path.is_symlink():
        raise ValueError('Refusing to replace an existing Milter socket path')
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(socket_path))
        os.chmod(socket_path, 0o660)
        listener.listen(8)
        listener.settimeout(0.2)
        while stop_event is None or not stop_event.is_set():
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                continue
            with connection:
                try:
                    run_session(connection, owners)
                except (EOFError, OSError, ValueError):
                    # Fail closed on a malformed or interrupted Milter session.
                    continue
    finally:
        listener.close()
        try:
            socket_path.unlink()
        except FileNotFoundError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True, help='private Unix socket path')
    parser.add_argument('--owners', required=True, help='exact sender-owner map')
    args = parser.parse_args()
    try:
        serve(args.socket, load_owners(args.owners))
    except (OSError, ValueError) as exc:
        print(f'submission Milter: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
