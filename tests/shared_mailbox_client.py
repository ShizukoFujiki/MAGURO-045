"""Private read-only terminal client tests using disposable HTTP mail fixtures."""
import contextlib
from email.message import EmailMessage
from email import policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'clients'))
import shared_mailbox as mailbox

TOKEN = 'x' * 40
ACCOUNT = 'pilot@example.test'
MID = 'a' * 32


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mb-client-')
        self.base = Path(self.temp.name)
        self.routes, self.requests = {}, []
        case = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                case.requests.append((self.path, self.headers.get('Authorization')))
                status, content_type, body, extra = case.routes.get(self.path, (404, 'text/plain', b'private error', {}))
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.client = mailbox.Client(self.url, TOKEN)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def page(self, path, items, cursor=None, account=ACCOUNT):
        self.routes[path] = (200, 'application/json', json.dumps({
            'account': account, 'messages': [{'id': i, 'from': 'sender@example.test',
                'to': account, 'subject': 'Subject'} for i in items], 'next_cursor': cursor}).encode(), {})

    def test_pagination_including_empty_page_uses_only_account_credential(self):
        self.page('/v1/mailbox/messages', [], MID)
        self.page('/v1/mailbox/messages?after=' + MID, ['b' * 32])
        account, items = self.client.inbox()
        self.assertEqual(account, ACCOUNT)
        self.assertEqual([i['id'] for i in items], ['b' * 32])
        self.assertTrue(all(auth == 'Bearer ' + TOKEN for _, auth in self.requests))

    def test_changed_accounts_repeated_ids_and_cursors_fail(self):
        self.page('/v1/mailbox/messages', [MID], MID)
        next_path = '/v1/mailbox/messages?after=' + MID
        self.page(next_path, ['b' * 32], account='other@example.test')
        with self.assertRaises(ValueError): self.client.inbox()
        self.page(next_path, [MID])
        with self.assertRaises(ValueError): self.client.inbox()
        self.page(next_path, [], MID)
        with self.assertRaises(ValueError): self.client.inbox()
        self.page(next_path, [], 'b' * 32)
        with patch.object(mailbox, 'MAX_PAGES', 2):
            with self.assertRaises(ValueError): self.client.inbox()

    def test_old_pilot_listing_without_cursor_is_supported(self):
        self.routes['/v1/mailbox/messages'] = (200, 'application/json',
            json.dumps({'account': ACCOUNT, 'messages': []}).encode(), {})
        self.assertEqual(self.client.inbox(), (ACCOUNT, []))

    def test_redirects_remote_urls_and_oversized_or_wrong_format_responses_fail(self):
        for url in ('https://example.test', 'http://localhost:18878', 'http://127.0.0.1:18878/path',
                    'http://127.0.0.1:18878?token=secret'):
            with self.assertRaises(ValueError): mailbox.Client(url, TOKEN)
        self.routes['/v1/mailbox/messages'] = (302, 'text/plain', b'', {'Location': '/private-redirect'})
        with self.assertRaises(RuntimeError): self.client.inbox()
        self.assertNotIn('/private-redirect', [p for p, _ in self.requests])
        self.routes['/v1/mailbox/messages'] = (200, 'text/html', b'wrong', {})
        with self.assertRaises(ValueError): self.client.inbox()
        self.page('/v1/mailbox/messages', [])
        with patch.object(mailbox, 'MAX_LIST', 1):
            with self.assertRaises(ValueError): self.client.inbox()

    def test_raw_download_is_exact_private_and_never_overwrites(self):
        raw = b'From: sender@example.test\r\n\r\nExact original\r\n'
        self.routes['/v1/mailbox/messages/' + MID + '/raw'] = (200, 'message/rfc822', raw, {})
        original = self.client.raw(MID)
        out = self.base / 'original.eml'
        mailbox.save_original(out, original)
        self.assertEqual(out.read_bytes(), raw)
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError): mailbox.save_original(out, b'replacement')
        out2 = self.base / 'link.eml'
        out2.symlink_to(out)
        with self.assertRaises(FileExistsError): mailbox.save_original(out2, b'replacement')
        self.assertEqual(out.read_bytes(), raw)
        with self.assertRaises(ValueError): self.client.raw('../metadata')

    def test_full_header_view_preserves_repeats_folding_and_uses_header_endpoint(self):
        raw = (b'Received: first-hop\r\nReceived: second-hop\r\n'
               b'X-Trace: first\r\n\tfolded continuation\r\n\r\n')
        path = '/v1/mailbox/messages/' + MID + '/headers'
        self.routes[path] = (200, 'text/rfc822-headers', raw, {})
        self.assertEqual(self.client.headers(MID), raw)
        self.assertEqual(self.requests[-1][0], path)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            mailbox.display_headers(raw)
        shown = output.getvalue()
        self.assertLess(shown.index('Received: first-hop'), shown.index('Received: second-hop'))
        self.assertIn('X-Trace: first\n\tfolded continuation\n', shown)
        self.assertNotIn('Original body', shown)

        malicious = raw[:-4] + b'X-Terminal: \x1b[31munsafe\r\n\r\n'
        with contextlib.redirect_stdout(io.StringIO()) as output:
            mailbox.display_headers(malicious)
        self.assertNotIn('\x1b', output.getvalue())

    def test_html_is_inert_and_terminal_controls_are_removed(self):
        msg = EmailMessage(policy=policy.SMTP)
        msg['From'] = 'sender@example.test'
        msg['Subject'] = 'Read-only test'
        msg.set_content('<head><style>hidden-style</style></head><p>Visible text</p>'
                        '<script>hidden-script</script><img src="https://remote.invalid/pixel">\x1b[31m', subtype='html')
        msg.add_attachment(b'binary data', maintype='application', subtype='octet-stream', filename='file.bin')
        with contextlib.redirect_stdout(io.StringIO()) as output:
            mailbox.display(msg.as_bytes())
        text = output.getvalue()
        self.assertIn('Visible text', text)
        self.assertIn('file.bin', text)
        for hidden in ('hidden-style', 'hidden-script', '\x1b', 'remote.invalid'):
            self.assertNotIn(hidden, text)

    def test_credential_files_are_private_and_cli_errors_do_not_echo_secrets(self):
        token = self.base / 'token'
        token.write_text(TOKEN + '\n')
        token.chmod(0o600)
        self.assertEqual(mailbox.credential(token), TOKEN)
        token.chmod(0o644)
        with self.assertRaises(ValueError): mailbox.credential(token)
        self.routes['/v1/mailbox/messages'] = (401, 'text/plain', b'private error ' + TOKEN.encode(), {})
        result = subprocess.run([sys.executable, str(ROOT / 'clients/shared_mailbox.py'),
            '--url', self.url, 'inbox'], env={**os.environ, 'MAILBRIDGE_MAILBOX_TOKEN': TOKEN},
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        self.assertNotIn('private error', result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
