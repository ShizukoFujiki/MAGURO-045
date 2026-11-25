"""Local Unix-socket Milter protocol test with a temporary file capture sink.

No Postfix daemon, SMTP listener, external relay or real mailbox is used.
"""
from pathlib import Path
import secrets
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from submission_milter import load_owners, receive_frame, send_frame, serve


ROOT = Path(__file__).resolve().parents[1]
OWNERS = load_owners(ROOT / 'deploy/postfix-pilot/sender_owners')
PILOT = 'pilot@hymecymeyseh.fun'
OTHER = 'other@hymecymeyseh.fun'


class MilterRuntimeTests(unittest.TestCase):
    def test_milter_response_controls_temporary_capture_only(self):
        with tempfile.TemporaryDirectory(prefix='mailbridge-milter-') as directory:
            root = Path(directory)
            socket_path = root / 'milter.sock'
            capture = root / 'capture'
            capture.mkdir(mode=0o700)
            stop = threading.Event()
            failures = []

            def run_server():
                try:
                    serve(socket_path, OWNERS, stop)
                except BaseException as exc:  # surface worker errors to unittest
                    failures.append(exc)

            worker = threading.Thread(target=run_server, daemon=True)
            worker.start()
            try:
                for _ in range(100):
                    if socket_path.exists():
                        break
                    time.sleep(0.01)
                else:
                    self.fail('Milter did not create its private Unix socket')

                message = (b'From: Pilot <pilot@hymecymeyseh.fun>\r\n'
                           b'To: other@hymecymeyseh.fun\r\n'
                           b'Subject: synthetic capture-only test\r\n\r\n'
                           b'No real mail is sent.\r\n')
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2)
                    client.connect(str(socket_path))
                    send_frame(client, b'O', struct.pack('!III', 6, 0, 0))
                    negotiated = receive_frame(client)
                    self.assertEqual(negotiated[:1], b'O')
                    self.assertEqual(struct.unpack('!III', negotiated[1:]), (6, 0, 0))

                    # The matching authenticated sender reaches only this sink.
                    send_frame(client, b'D', b'Mauth_authen\0' + PILOT.encode() + b'\0')
                    send_frame(client, b'M', b'<pilot@hymecymeyseh.fun>\0\0')
                    self.assertEqual(receive_frame(client), b'c')
                    send_frame(client, b'L', b'From\0Pilot <pilot@hymecymeyseh.fun>\0')
                    self.assertEqual(receive_frame(client), b'c')
                    send_frame(client, b'N')
                    self.assertEqual(receive_frame(client), b'c')
                    send_frame(client, b'E')
                    self.assertEqual(receive_frame(client), b'c')
                    accepted = capture / f'{secrets.token_hex(8)}.eml'
                    accepted.write_bytes(message)
                    accepted.chmod(0o600)
                    self.assertEqual(accepted.read_bytes(), message)

                    # A cross-account visible From receives reject and is never captured.
                    send_frame(client, b'D', b'Mauth_authen\0' + PILOT.encode() + b'\0')
                    send_frame(client, b'M', b'<pilot@hymecymeyseh.fun>\0\0')
                    self.assertEqual(receive_frame(client), b'c')
                    send_frame(client, b'L', b'From\0' + OTHER.encode() + b'\0')
                    self.assertEqual(receive_frame(client), b'c')
                    send_frame(client, b'N')
                    self.assertEqual(receive_frame(client), b'c')
                    send_frame(client, b'E')
                    self.assertEqual(receive_frame(client), b'r')
                    self.assertEqual(list(capture.glob('*.eml')), [accepted])
                    send_frame(client, b'Q')
            finally:
                stop.set()
                worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(failures, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
