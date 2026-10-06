"""Fail-closed inbound screening tests; no network or real mail."""
import sys
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from poll_inbound import screen, timestamp

RAW = b'''Received: from mail.example.net by cloudflare-email.net (cloudflare) id test\r
Authentication-Results: mx.cloudflare.net;\r
 dkim=pass header.d=example.net;\r
 dmarc=pass header.from=example.net;\r
 spf=pass smtp.mailfrom=sender@example.net\r
X-CF-SpamH-Score: 1\r
From: sender@example.net\r
To: codex@hymecymeyseh.fun\r
Subject: Poll test\r
Content-Type: text/plain; charset=utf-8\r
\r
Hello from the poll test.\r
'''
META = {'envelopeFrom': 'sender@example.net', 'envelopeTo': 'codex@hymecymeyseh.fun',
        'receivedAt': '2026-10-05T00:00:00Z'}
SINCE = timestamp('2026-10-04T00:00:00Z')
SENDERS = {'sender@example.net'}

class Screening(unittest.TestCase):
    def check(self, raw=RAW, meta=None, senders=SENDERS):
        return screen(raw, META if meta is None else meta, senders, SINCE)

    def test_valid(self):
        self.assertEqual(self.check(), 'eligible')

    def test_authentication(self):
        for method in (b'dkim', b'dmarc', b'spf'):
            for result in (b'fail', b'none', b'pass.evil'):
                with self.subTest(method=method, result=result):
                    self.assertNotEqual(self.check(RAW.replace(method + b'=pass', method + b'=' + result)), 'eligible')
        for prop in (b'header.d=example.net', b'header.from=example.net', b'smtp.mailfrom=sender@example.net'):
            self.assertNotEqual(self.check(RAW.replace(prop, prop + b'.evil')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'mx.cloudflare.net;', b'evil.example;')), 'eligible')
        forged = b'Authentication-Results: mx.cloudflare.net; dkim=pass; dmarc=pass; spf=pass\r\n'
        self.assertNotEqual(self.check(forged + RAW), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'dkim=pass', b'dkim=fail; dkim=pass')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'dkim=pass', b'dkim=fail (dkim=pass)')), 'eligible')

    def test_identity(self):
        self.assertNotEqual(self.check(senders=set()), 'eligible')
        self.assertNotEqual(self.check(meta={**META, 'envelopeFrom': 'other@example.net'}), 'eligible')
        self.assertNotEqual(self.check(meta={**META, 'envelopeTo': 'other@example.net'}), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'From: sender', b'From: other@example.net\r\nFrom: sender')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'From: sender@example.net', b'From: sender@example.net, other@example.net')), 'eligible')

    def test_hold(self):
        for score in (b'2', b'99', b'nan', b'1\r\nX-CF-SpamH-Score: 1', b''):
            self.assertNotEqual(self.check(RAW.replace(b'X-CF-SpamH-Score: 1', b'X-CF-SpamH-Score: ' + score)), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'X-CF-SpamH-Score: 1\r\n', b'')), 'eligible')
        self.assertEqual(self.check(meta={**META, 'receivedAt': '2026-09-01T00:00:00Z'}), 'historical-message-review')
        self.assertNotEqual(self.check(meta={**META, 'receivedAt': None}), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'Content-Type:', b'Content-Disposition: attachment; filename=x.txt\r\nContent-Type:')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'text/plain', b'application/octet-stream')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'text/plain', b'text/html')), 'eligible')

if __name__ == '__main__':
    unittest.main()
