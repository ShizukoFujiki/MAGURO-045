"""Offline tests for the disposable Postfix submission Milter prototype."""
from pathlib import Path
import io
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from submission_milter import authorize, load_owners, run_session


ROOT = Path(__file__).resolve().parents[1]
OWNERS = load_owners(ROOT / 'deploy/postfix-pilot/sender_owners')
PILOT = 'pilot@hymecymeyseh.fun'
OTHER = 'other@hymecymeyseh.fun'


class MemorySocket:
    def __init__(self, incoming):
        self.incoming = io.BytesIO(incoming)
        self.outgoing = bytearray()

    def recv(self, size):
        return self.incoming.read(size)

    def sendall(self, data):
        self.outgoing.extend(data)


def pack_frame(command, payload=b''):
    body = command + payload
    return struct.pack('!I', len(body)) + body


def unpack_frames(raw):
    frames = []
    offset = 0
    while offset < len(raw):
        size = struct.unpack('!I', raw[offset:offset + 4])[0]
        offset += 4
        frames.append(raw[offset:offset + size])
        offset += size
    return frames


class SubmissionMilterTests(unittest.TestCase):
    def test_matching_authenticated_visible_sender(self):
        self.assertTrue(authorize(PILOT, ['Pilot <pilot@hymecymeyseh.fun>'], OWNERS))

    def test_address_comparison_is_case_insensitive(self):
        self.assertTrue(authorize(PILOT.upper(), ['PILOT@HYMECYMEYSEH.FUN'], OWNERS))

    def test_missing_authentication_is_rejected(self):
        self.assertFalse(authorize('', ['pilot@hymecymeyseh.fun'], OWNERS))

    def test_another_account_sender_is_rejected(self):
        self.assertFalse(authorize(PILOT, [f'Other <{OTHER}>'], OWNERS))

    def test_unmapped_sender_is_rejected(self):
        self.assertFalse(authorize(PILOT, ['pilot@outside.example'], OWNERS))

    def test_missing_or_duplicate_from_is_rejected(self):
        self.assertFalse(authorize(PILOT, [], OWNERS))
        self.assertFalse(authorize(PILOT, ['pilot@hymecymeyseh.fun'] * 2, OWNERS))

    def test_multiple_addresses_and_malformed_from_are_rejected(self):
        self.assertFalse(authorize(PILOT, ['pilot@hymecymeyseh.fun, other@hymecymeyseh.fun'], OWNERS))
        self.assertFalse(authorize(PILOT, ['not an address'], OWNERS))

    def test_wire_protocol_uses_mail_auth_macro_and_rejects_mismatch(self):
        incoming = b''.join((
            pack_frame(b'O', struct.pack('!III', 6, 0, 0)),
            pack_frame(b'D', b'Mauth_authen\0' + PILOT.encode() + b'\0'),
            pack_frame(b'M', b'<pilot@hymecymeyseh.fun>\0\0'),
            pack_frame(b'L', b'From\0' + OTHER.encode() + b'\0'),
            pack_frame(b'N'), pack_frame(b'E'), pack_frame(b'Q'),
        ))
        stream = MemorySocket(incoming)
        run_session(stream, OWNERS)
        frames = unpack_frames(stream.outgoing)
        self.assertEqual(frames[0][:1], b'O')
        self.assertEqual(struct.unpack('!III', frames[0][1:]), (6, 0, 0))
        self.assertEqual(frames[1:], [b'c', b'c', b'c', b'r'])

    def test_authentication_does_not_leak_across_message_transactions(self):
        incoming = b''.join((
            pack_frame(b'O', struct.pack('!III', 6, 0, 0)),
            pack_frame(b'D', b'Mauth_authen\0' + PILOT.encode() + b'\0'),
            pack_frame(b'M', b'<pilot@hymecymeyseh.fun>\0\0'),
            pack_frame(b'L', b'From\0pilot@hymecymeyseh.fun\0'),
            pack_frame(b'N'), pack_frame(b'E'),
            # A second transaction without its own auth macro must fail.
            pack_frame(b'M', b'<pilot@hymecymeyseh.fun>\0\0'),
            pack_frame(b'L', b'From\0pilot@hymecymeyseh.fun\0'),
            pack_frame(b'N'), pack_frame(b'E'), pack_frame(b'Q'),
        ))
        stream = MemorySocket(incoming)
        run_session(stream, OWNERS)
        frames = unpack_frames(stream.outgoing)
        self.assertEqual(frames[1:], [b'c'] * 7 + [b'r'])

    def test_abort_clears_transaction_authentication(self):
        incoming = b''.join((
            pack_frame(b'O', struct.pack('!III', 6, 0, 0)),
            pack_frame(b'D', b'Mauth_authen\0' + PILOT.encode() + b'\0'),
            pack_frame(b'M', b'<pilot@hymecymeyseh.fun>\0\0'),
            pack_frame(b'A'),
            pack_frame(b'M', b'<pilot@hymecymeyseh.fun>\0\0'),
            pack_frame(b'L', b'From\0pilot@hymecymeyseh.fun\0'),
            pack_frame(b'N'), pack_frame(b'E'), pack_frame(b'Q'),
        ))
        stream = MemorySocket(incoming)
        run_session(stream, OWNERS)
        frames = unpack_frames(stream.outgoing)
        self.assertEqual(frames[1:], [b'c'] * 4 + [b'r'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
