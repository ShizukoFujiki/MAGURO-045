"""Link extraction and local browser routing; no real browser or network."""
import contextlib
from email import policy
from email.parser import BytesParser
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'clients'))
from mailbridge import Client, message_links, terminal_link


class Links(unittest.TestCase):
    def test_internet_subjects_round_trip_without_nested_encoding(self):
        client = Client({'address': 'maildev@hymecymeyseh.fun', 'url': 'http://127.0.0.1:8787'}, '')
        for subject in ('Internet activation test', 'Long subject ' * 12, 'Unicode café 日本語 ' * 8):
            with self.subTest(subject=subject), patch.object(client, 'request', return_value=b'{}') as send, \
                    contextlib.redirect_stdout(io.StringIO()):
                client.deliver('a'*32, 'outside@example.test', subject)
                wire = send.call_args.args[3]['X-Mailbridge-Subject']
                raw = ('Subject: ' + wire + '\r\n\r\nBody\r\n').encode('ascii')
                message = BytesParser(policy=policy.default).parsebytes(raw)
                self.assertEqual(str(message['Subject']), subject)
                self.assertFalse(message['Subject'].defects)

    def test_read_before_open_and_messages_without_links(self):
        client = Client({'address': 'maildev@hymecymeyseh.fun', 'url': 'http://127.0.0.1:8787'}, '')
        with self.assertRaisesRegex(ValueError, 'Read a message first'):
            client.open_link(1)
        mid = 'a' * 32
        client.links = ['https://old.example/']
        with patch.object(client, 'metadata', return_value={'from': 'sender@example.net',
                          'to': client.address, 'subject': 'Plain message'}), \
                patch.object(client, 'attachments', return_value=None), \
                patch.object(client, 'request', return_value=b'No links here'), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            client.read(mid)
        self.assertIn('No HTTP/HTTPS links', output.getvalue())
        self.assertEqual(client.links, [])
        with self.assertRaisesRegex(ValueError, 'contains no HTTP/HTTPS links'):
            client.open_link(1)

    def test_sign_in_and_unsafe_urls(self):
        url = 'https://claude.ai/magic-link#token:abc=='
        self.assertEqual(message_links('Sign in <' + url + '>'), [url])
        self.assertEqual(message_links('https://[bad https://user:password@example.net javascript:alert(1)'), [])
        self.assertNotIn('\x1b', terminal_link('https://example.net/\x1b]8;;evil'))

    def test_local_browser_and_ssh(self):
        client = Client({'address': 'maildev@hymecymeyseh.fun', 'url': 'http://127.0.0.1:8787'}, '')
        client.links = ['https://claude.ai/magic-link#token']
        with patch.dict('os.environ', {}, clear=True), patch('webbrowser.open', return_value=True) as opener:
            client.open_link(1)
            opener.assert_called_once_with(client.links[0])
        with patch.dict('os.environ', {'SSH_CONNECTION': 'remote'}, clear=True), patch('webbrowser.open') as opener:
            with contextlib.redirect_stdout(io.StringIO()):
                client.open_link(1)
            opener.assert_not_called()
        with self.assertRaises(ValueError):
            client.open_link(0)


if __name__ == '__main__':
    unittest.main()
