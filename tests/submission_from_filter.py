import base64
import importlib.util
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest

source = Path(__file__).resolve().parents[1] / 'scripts/submission_from_filter.py'
spec = importlib.util.spec_from_file_location('from_filter', source)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
PILOT = 'pilot@hymecymeyseh.fun'
OTHER = 'other@hymecymeyseh.fun'
ALIAS = 'alias@hymecymeyseh.fun'
OWNERS = {PILOT: {PILOT}, OTHER: {OTHER}, ALIAS: {PILOT}}


class PolicyTests(unittest.TestCase):
    def test_owned_addresses_and_explicit_alias(self):
        for value in (PILOT, f'Pilot <{PILOT}>', f'Pilot\r\n <{PILOT}>', ALIAS):
            mod.validate([('From', value)], PILOT, OWNERS)
        mod.validate([('From', ALIAS), ('Sender', PILOT)], PILOT, OWNERS)

    def test_reject_ambiguous_malformed_or_unowned(self):
        bad = [[], [('From', PILOT), ('fRoM', PILOT)], [('From', OTHER)],
               [('From', 'missing@hymecymeyseh.fun')], [('From', '')],
               [('From', f'{PILOT}, {OTHER}')], [('From', f'Group: {PILOT};')],
               [('From', f'<{PILOT}')], [('From', f'{PILOT}\r\nBcc: x@example.com')],
               [('From', PILOT), ('Sender', OTHER)],
               [('From', PILOT), ('Sender', PILOT), ('Sender', PILOT)],
               [('From', PILOT), ('Resent-From', PILOT)],
               [('From', 'bad..dots@hymecymeyseh.fun')], [('From', 'a@-bad.example')]]
        for headers in bad:
            with self.subTest(headers=headers), self.assertRaises(mod.PolicyError):
                mod.validate(headers, PILOT, OWNERS)
        with self.assertRaises(mod.PolicyError):
            mod.validate([('From', PILOT)], None, OWNERS)
        with self.assertRaises(mod.PolicyError):
            mod.validate([('From', ALIAS)], OTHER, OWNERS)


class WireTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mailbridge-filter-test-')
        self.base = Path(self.temp.name)
        self.server = mod.Server(str(self.base / 'milter.sock'), mod.Handler)
        self.server.owners = OWNERS
        self.server.capture_dir = self.base
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def exact(self, client, count):
        output = b''
        while len(output) < count:
            chunk = client.recv(count - len(output))
            if not chunk:
                raise EOFError
            output += chunk
        return output

    def exchange(self, client, command, data=b'', reply=True):
        # Deliberate fragmentation verifies stream framing across recv boundaries.
        packet = mod.frame(command, data)
        client.sendall(packet[:2])
        client.sendall(packet[2:])
        if reply:
            size = struct.unpack('!I', self.exact(client, 4))[0]
            return self.exact(client, size)

    def connect(self):
        client = socket.socket(socket.AF_UNIX)
        client.settimeout(3)
        client.connect(str(self.base / 'milter.sock'))
        self.assertEqual(self.exchange(client, b'O', struct.pack('!III', 6, 0, 0))[:1], b'O')
        return client

    def message(self, client, identity, sender=PILOT):
        if identity:
            self.exchange(client, b'D', b'M{auth_authen}\0' + identity.encode() + b'\0', reply=False)
        self.assertEqual(self.exchange(client, b'M', b'<pilot@hymecymeyseh.fun>\0'), b'c')
        self.assertEqual(self.exchange(client, b'L', b'From\0' + sender.encode() + b'\0'), b'c')
        return self.exchange(client, b'N')

    def test_capture_and_message_identity_reset(self):
        with self.connect() as client:
            self.assertEqual(self.message(client, PILOT, ALIAS), b'c')
            self.assertEqual(self.exchange(client, b'B', b'body\r\n'), b'c')
            self.assertEqual(self.exchange(client, b'E'), b'd')
            captures = list(self.base.glob('*.json'))
            self.assertEqual(len(captures), 1)
            capture = json.loads(captures[0].read_text())
            self.assertEqual(capture['identity'], PILOT)
            self.assertEqual(base64.b64decode(capture['body_base64']), b'body\r\n')
            # A second message without auth macros must not inherit identity.
            self.assertTrue(self.message(client, None).startswith(b'y550'))
        self.assertEqual(len(list(self.base.glob('*.json'))), 1)

    def test_cross_account_is_not_captured(self):
        with self.connect() as client:
            self.assertTrue(self.message(client, PILOT, OTHER).startswith(b'y550'))
        self.assertEqual(list(self.base.glob('*.json')), [])

    def test_abort_clears_identity(self):
        with self.connect() as client:
            self.assertEqual(self.message(client, PILOT), b'c')
            self.exchange(client, b'A', reply=False)
            self.assertTrue(self.message(client, None).startswith(b'y550'))

    def test_unknown_callback_fails_closed(self):
        with self.connect() as client:
            self.assertEqual(self.exchange(client, b'?'), b't')

    def test_queue_accepts_owned_message_without_capture_and_resets_identity(self):
        self.server.queue_only = True
        self.server.capture_dir = None
        with self.connect() as client:
            self.assertEqual(self.message(client, PILOT, ALIAS), b'c')
            self.assertEqual(self.exchange(client, b'B', b'original\x00binary\r\n'), b'c')
            self.assertEqual(self.exchange(client, b'E'), b'a')
            self.assertTrue(self.message(client, None).startswith(b'y550'))
        self.assertEqual(list(self.base.glob('*.json')), [])

    def test_queue_rejects_foreign_sender_and_unvalidated_end(self):
        self.server.queue_only = True
        with self.connect() as client:
            self.assertTrue(self.message(client, PILOT, OTHER).startswith(b'y550'))
        with self.connect() as client:
            self.assertTrue(self.exchange(client, b'E').startswith(b'y550'))
        self.assertEqual(list(self.base.glob('*.json')), [])

    def test_queue_enforces_cumulative_body_limit_without_capture(self):
        self.server.queue_only = True
        with self.connect() as client:
            self.assertEqual(self.message(client, PILOT), b'c')
            chunk = b'x' * (mod.MAX_BODY // 2)
            self.assertEqual(self.exchange(client, b'B', chunk), b'c')
            self.assertEqual(self.exchange(client, b'B', chunk), b'c')
            self.assertTrue(self.exchange(client, b'B', b'x').startswith(b'y550'))
        self.assertEqual(list(self.base.glob('*.json')), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
