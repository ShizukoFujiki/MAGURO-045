"""Fail-closed inbound screening tests; no network or real mail."""
import sys
from pathlib import Path
import json
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from poll_inbound import (adapter_for_recipient, cache_policy, load_config, screen,
                          pilot_route_for_message, timestamp, validate_mailbox_routes,
                          validate_return_path_domains)
from fetch_inbound import fetch_pending
from imap_api_sidecar import validate_aliases
from import_eml import mailbox_for_recipient, parse_eml

RAW = b'''Received: from mail.example.net by cloudflare-email.net (cloudflare) id test\r
Authentication-Results: mx.cloudflare.net;\r
 dkim=pass header.d=example.net;\r
 dmarc=pass header.from=example.net;\r
 spf=pass smtp.mailfrom=sender@example.net\r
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

    def test_exact_mailbox_routes_are_validated_and_selected(self):
        config = validate_mailbox_routes({
            'claude@hymecymeyseh.fun': {
                'url': 'http://127.0.0.1:8790',
                'token_file': '/private/claude.token',
            },
            'auroraixion@hymecymeyseh.fun': {
                'url': 'http://127.0.0.1:8791',
                'token_file': '/private/auroraixion.token',
            },
        })
        runtime = {
            'claude@hymecymeyseh.fun': {'url': config['claude@hymecymeyseh.fun']['url'], 'token': 'one'},
            'auroraixion@hymecymeyseh.fun': {'url': config['auroraixion@hymecymeyseh.fun']['url'], 'token': 'two'},
        }
        self.assertEqual(adapter_for_recipient('claude@hymecymeyseh.fun', '', '', runtime),
                         ('http://127.0.0.1:8790', 'one'))
        self.assertEqual(adapter_for_recipient('CLAUDE@HYMECYMEYSEH.FUN', '', '', runtime),
                         ('http://127.0.0.1:8790', 'one'))
        self.assertEqual(adapter_for_recipient('auroraixion@hymecymeyseh.fun', '', '', runtime),
                         ('http://127.0.0.1:8791', 'two'))
        self.assertEqual(adapter_for_recipient(META['envelopeTo'], 'fallback', 'token'),
                         ('fallback', 'token'))
        with self.assertRaisesRegex(ValueError, 'No mailbox adapter route'):
            adapter_for_recipient(META['envelopeTo'], 'unused', 'unused', runtime)

    def test_robinhood_alias_uses_only_auroraixion_route(self):
        routes = {
            'auroraixion@hymecymeyseh.fun': {
                'url': 'http://127.0.0.1:8791', 'token': 'auroraixion-token'},
            'maildev@hymecymeyseh.fun': {
                'url': 'http://127.0.0.1:8792', 'token': 'maildev-token'},
        }
        self.assertEqual(mailbox_for_recipient('robinhood@hymecymeyseh.fun'),
                         'auroraixion@hymecymeyseh.fun')
        self.assertEqual(adapter_for_recipient('robinhood@hymecymeyseh.fun', '', '', routes),
                         ('http://127.0.0.1:8791', 'auroraixion-token'))
        alias_raw = RAW.replace(b'To: codex@hymecymeyseh.fun',
                                b'To: robinhood@hymecymeyseh.fun')
        parsed = parse_eml(alias_raw, 'robinhood@hymecymeyseh.fun')
        self.assertEqual(parsed['to'], 'auroraixion@hymecymeyseh.fun')
        with self.assertRaisesRegex(ValueError, 'No mailbox adapter route'):
            adapter_for_recipient('robinhood@hymecymeyseh.fun', '', '', {
                'maildev@hymecymeyseh.fun': routes['maildev@hymecymeyseh.fun']})

    def test_pilot_route_resolves_alias_but_leaves_legacy_recipients_unselected(self):
        route = {'recipient': 'auroraixion@hymecymeyseh.fun',
                 'url': 'http://127.0.0.1:8791', 'token': 'pilot-token',
                 'not_before': '2026-10-04T00:00:00Z'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'message.eml'
            selected = pilot_route_for_message(
                path, 'a' * 64, 'robinhood@hymecymeyseh.fun', {route['recipient']: route},
                received_at='2026-10-05T00:00:00Z', assign=True)
            self.assertEqual(selected, (route['url'], route['token']))
            saved = json.loads(path.with_suffix('.pilot-route.json').read_text())
            self.assertEqual(saved['recipient'], route['recipient'])
            # Acknowledgment recovery sees the canonical owner from the verified import.
            self.assertEqual(pilot_route_for_message(
                path, 'a' * 64, route['recipient'], {route['recipient']: route}), selected)
            # Unselected mail keeps the original C API acknowledgment path.
            self.assertIsNone(pilot_route_for_message(
                path.parent / 'legacy.eml', 'b' * 64, 'maildev@hymecymeyseh.fun',
                {route['recipient']: route}))

    def test_mailbox_routes_reject_nonloopback_and_unknown_recipients(self):
        with self.assertRaisesRegex(ValueError, '127.0.0.1:PORT'):
            validate_mailbox_routes({'claude@hymecymeyseh.fun': {
                'url': 'http://example.net:8790', 'token_file': '/private/token'}})
        with self.assertRaisesRegex(ValueError, 'unsupported recipient'):
            validate_mailbox_routes({'attacker@example.net': {
                'url': 'http://127.0.0.1:8790', 'token_file': '/private/token'}})

    def test_routed_config_needs_no_global_adapter_token_and_routes_invalidate_cache(self):
        config = {
            'cloudflare_account_id': 'a' * 32,
            'kv_namespace_id': 'b' * 32,
            'cloudflare_token_file': '/private/cloudflare.token',
            'allowed_senders': [],
            'sender_policy': 'authenticated',
            'import_backend': 'dovecot-imap-api',
            'not_before': '2026-10-04T00:00:00Z',
            'mailbox_routes': {'claude@hymecymeyseh.fun': {
                'url': 'http://127.0.0.1:8790', 'token_file': '/private/claude.token'}},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'inbound.json'
            path.write_text(json.dumps(config))
            path.chmod(0o600)
            self.assertEqual(load_config(path)['mailbox_routes'], config['mailbox_routes'])
        first = cache_policy(set(), SINCE, {}, 'authenticated', 'dovecot-imap-api',
                             config['mailbox_routes'])
        changed = {**config['mailbox_routes'], 'auroraixion@hymecymeyseh.fun': {
            'url': 'http://127.0.0.1:8791', 'token_file': '/private/auroraixion.token'}}
        second = cache_policy(set(), SINCE, {}, 'authenticated', 'dovecot-imap-api', changed)
        self.assertNotEqual(first, second)

    def test_mailbox_routes_require_dovecot_import_backend(self):
        config = {
            'cloudflare_account_id': 'a' * 32,
            'kv_namespace_id': 'b' * 32,
            'cloudflare_token_file': '/private/cloudflare.token',
            'allowed_senders': [],
            'not_before': '2026-10-04T00:00:00Z',
            'mailbox_routes': {'claude@hymecymeyseh.fun': {
                'url': 'http://127.0.0.1:8790', 'token_file': '/private/claude.token'}},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'inbound.json'
            path.write_text(json.dumps(config))
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, 'require import_backend'):
                load_config(path)

    def test_pilot_routes_are_validated_for_c_api_default(self):
        config = {
            'cloudflare_account_id': 'a' * 32,
            'kv_namespace_id': 'b' * 32,
            'cloudflare_token_file': '/private/cloudflare.token',
            'mailbridge_token_file': '/private/mailbridge.token',
            'allowed_senders': [],
            'sender_policy': 'authenticated',
            'import_backend': 'c-api',
            'not_before': '2026-10-04T00:00:00Z',
            'pilot_mailbox_routes': [{
                'recipient': 'auroraixion@hymecymeyseh.fun',
                'url': 'http://127.0.0.1:8791',
                'token_file': '/private/auroraixion.token',
                'not_before': '2026-10-04T00:00:00Z',
            }],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'inbound.json'
            path.write_text(json.dumps(config))
            path.chmod(0o600)
            self.assertEqual(load_config(path)['pilot_mailbox_routes'],
                             config['pilot_mailbox_routes'])

            conflicting = {**config, 'pilot_mailbox_route': config['pilot_mailbox_routes'][0]}
            path.write_text(json.dumps(conflicting))
            with self.assertRaisesRegex(ValueError, 'either pilot_mailbox_route'):
                load_config(path)

            alias_duplicate = {**config, 'pilot_mailbox_routes': [
                *config['pilot_mailbox_routes'], {
                    **config['pilot_mailbox_routes'][0],
                    'recipient': 'robinhood@hymecymeyseh.fun',
                    'url': 'http://127.0.0.1:8792',
                }]}
            path.write_text(json.dumps(alias_duplicate))
            with self.assertRaisesRegex(ValueError, 'distinct mailbox'):
                load_config(path)

    def test_aliases_require_explicit_known_distinct_addresses(self):
        self.assertEqual(validate_aliases('codex@hymecymeyseh.fun',
                                          'claude@hymecymeyseh.fun'),
                         frozenset({'codex@hymecymeyseh.fun'}))
        self.assertEqual(validate_aliases('robinhood@hymecymeyseh.fun',
                                          'auroraixion@hymecymeyseh.fun'),
                         frozenset({'robinhood@hymecymeyseh.fun'}))
        with self.assertRaisesRegex(ValueError, 'unsupported address'):
            validate_aliases('robinhood@hymecymeyseh.fun',
                             'maildev@hymecymeyseh.fun')
        for value in ('attacker@example.net', 'claude@hymecymeyseh.fun',
                      'codex@hymecymeyseh.fun,CODEX@hymecymeyseh.fun',
                      'codex@hymecymeyseh.fun,codex@hymecymeyseh.fun'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_aliases(value, 'claude@hymecymeyseh.fun')

    def test_malformed_encoded_subject_is_replaced_without_holding_body(self):
        raw = RAW.replace(b'Subject: Poll test', b'Subject: =?utf-8?B?/w==?=')
        self.assertEqual(self.check(raw), 'eligible')
        self.assertIn('\ufffd', parse_eml(raw, META['envelopeTo'])['subject'])

    def test_no_readable_text_has_specific_hold_reason(self):
        raw = RAW.split(b'Hello from')[0]
        self.assertEqual(self.check(raw), 'no-readable-text-body')

    def test_authenticated_attachment_only_message_is_preserved(self):
        headers = RAW.split(b'\r\n\r\nHello from')[0].replace(
            b'Content-Type: text/plain; charset=utf-8',
            b'Content-Type: multipart/mixed; boundary="pilot"')
        raw = (headers + b'\r\n\r\n--pilot\r\n'
               b'Content-Type: text/plain; charset=utf-8\r\n\r\n \r\n'
               b'--pilot\r\nContent-Type: image/png\r\n'
               b'Content-Disposition: inline; filename="logo.png"\r\n'
               b'Content-Transfer-Encoding: base64\r\n\r\ncG5nLWJ5dGVz\r\n--pilot--\r\n')
        parsed = parse_eml(raw, META['envelopeTo'])
        self.assertFalse(parsed['body'].strip())
        self.assertEqual(parsed['attachments'], [('logo.png', b'png-bytes')])
        reason = screen(raw, META, set(), SINCE, sender_policy='authenticated')
        self.assertEqual(reason, 'eligible')

    def test_authenticated_related_html_and_named_files_are_preserved(self):
        headers = RAW.split(b'\r\n\r\nHello from')[0].replace(
            b'Content-Type: text/plain; charset=utf-8',
            b'Content-Type: multipart/related; boundary="related"')
        raw = (headers + b'\r\n\r\n--related\r\n'
               b'Content-Type: text/html; charset=utf-8\r\n\r\n<p>Notice</p>\r\n'
               b'--related\r\nContent-Type: image/png\r\n'
               b'Content-Disposition: inline; filename="logo.png"\r\n'
               b'Content-Transfer-Encoding: base64\r\n\r\ncG5nLWJ5dGVz\r\n'
               b'--related\r\nContent-Type: application/pdf\r\n'
               b'Content-Disposition: attachment; filename="notice.pdf"\r\n'
               b'Content-Transfer-Encoding: base64\r\n\r\nUERGLWRhdGE=\r\n--related--\r\n')
        parsed = parse_eml(raw, META['envelopeTo'])
        self.assertEqual(parsed['attachments'], [('logo.png', b'png-bytes'), ('notice.pdf', b'PDF-data')])
        self.assertEqual(screen(raw, META, set(), SINCE, sender_policy='authenticated'), 'eligible')

    def test_authenticated_senders(self):
        envelope = 'bounce+token@relay.vendor.net'
        raw = RAW.replace(b'smtp.mailfrom=sender@example.net', ('smtp.mailfrom=' + envelope).encode())
        meta = {**META, 'envelopeFrom': envelope}
        def check(source=raw, metadata=meta):
            return screen(source, metadata, set(), SINCE, sender_policy='authenticated')
        self.assertEqual(check(), 'eligible')
        for method in (b'dmarc', b'spf'):
            self.assertNotEqual(check(raw.replace(method + b'=pass', method + b'=fail')), 'eligible')
        self.assertEqual(check(raw.replace(b'dkim=pass', b'dkim=fail')), 'eligible')
        self.assertNotEqual(check(metadata={**meta, 'envelopeFrom': 'other@relay.vendor.net'}), 'eligible')
        self.assertEqual(check(raw.replace(b'header.d=example.net', b'header.d=evil.net')), 'eligible')
        attached = raw.replace(b'Content-Type:', b'Content-Disposition: attachment; filename=x.txt\r\nContent-Type:')
        self.assertEqual(check(attached), 'eligible')  # Preserved attachment, empty text body.

    def test_gateway_dkim_identity(self):
        raw = RAW.replace(b'header.d=example.net', b'header.i=@example.net')
        self.assertEqual(self.check(raw), 'eligible')
        for identity in (b'@example.net.evil', b'@other.net', b'@@example.net',
                         b'@example.net header.i=@example.net',
                         b'@example.net header.d=other.net'):
            self.assertEqual(self.check(raw.replace(b'@example.net;', identity + b';')), 'eligible')
        self.assertEqual(self.check(RAW.replace(b'header.d=example.net',
                                               b'header.d=example.net header.i=@example.net')), 'eligible')

    def test_multiple_gateway_dkim_signatures(self):
        for extra in (b'dkim=pass header.d=relay.net;',
                      b'dkim=fail header.d=relay.net;'):
            for signatures in (extra + b' dkim=pass header.i=@example.net;',
                               b'dkim=pass header.i=@example.net; ' + extra):
                raw = RAW.replace(b'dkim=pass header.d=example.net;', signatures)
                self.assertEqual(self.check(raw), 'eligible')
                self.assertNotEqual(self.check(raw.replace(b'@example.net', b'@evil.net')), 'eligible')
                self.assertNotEqual(self.check(raw.replace(b'dmarc=pass', b'dmarc=fail')), 'eligible')
                self.assertNotEqual(self.check(raw.replace(b'spf=pass', b'spf=fail')), 'eligible')
        raw = RAW.replace(b'dkim=pass header.d=example.net;',
                          b'dkim=pass header.d=relay.net; dkim=fail header.i=@example.net;')
        self.assertEqual(self.check(raw), 'eligible')

    def test_relay_return_path(self):
        envelope = 'bounce.test=key@em123.example.net'
        raw = RAW.replace(b'header.d=example.net', b'header.i=@example.net').replace(
            b'smtp.mailfrom=sender@example.net', ('smtp.mailfrom=' + envelope).encode())
        meta = {**META, 'envelopeFrom': envelope}
        mapping = {'sender@example.net': ['em123.example.net']}
        def check(source=raw, metadata=meta, paths=mapping):
            return screen(source, metadata, SENDERS, SINCE, paths)
        self.assertEqual(check(), 'eligible')
        self.assertEqual(check(paths={}), 'sender-not-allowed')
        for bad in ('bounce@em123.example.net.evil', 'bounce@other.example.net', 'bad@@em123.example.net'):
            self.assertEqual(check(metadata={**META, 'envelopeFrom': bad}), 'sender-not-allowed')
        self.assertNotEqual(check(source=raw.replace(envelope.encode(), b'other@em123.example.net')), 'eligible')
        for method in (b'spf', b'dmarc'):
            for result in (b'none', b'fail', b'pass.evil'):
                self.assertNotEqual(check(source=raw.replace(method + b'=pass', method + b'=' + result)), 'eligible')
        self.assertNotEqual(check(source=raw.replace(b'From: sender@example.net', b'From: other@example.net')), 'eligible')
        self.assertEqual(check(source=raw.replace(b'Content-Type:',
                            b'Content-Disposition: attachment; filename=x.txt\r\nContent-Type:')), 'attachment-review')
        self.assertEqual(check(source=raw.replace(b'dkim=pass', b'dkim=pass; dkim=pass')), 'eligible')

    def test_return_path_configuration(self):
        validate_return_path_domains({'sender@example.net': ['em123.example.net']}, SENDERS)
        for mapping in ([], {'other@example.net': ['em123.example.net']},
                        {'sender@example.net': []}, {'sender@example.net': 'em123.example.net'},
                        {'sender@example.net': ['example.net']},
                        {'sender@example.net': ['em123.example.net.evil']},
                        {'sender@example.net': ['*.example.net']},
                        {'sender@example.net': ['em123..example.net']},
                        {'sender@example.net': ['EM123.example.net']}):
            with self.assertRaises(ValueError):
                validate_return_path_domains(mapping, SENDERS)

    def test_authentication(self):
        for method in (b'dmarc', b'spf'):
            for result in (b'fail', b'none', b'pass.evil'):
                with self.subTest(method=method, result=result):
                    self.assertNotEqual(self.check(RAW.replace(method + b'=pass', method + b'=' + result)), 'eligible')
        self.assertEqual(self.check(RAW.replace(b'header.d=example.net', b'header.d=evil.net')), 'eligible')
        for prop in (b'header.from=example.net', b'smtp.mailfrom=sender@example.net'):
            self.assertNotEqual(self.check(RAW.replace(prop, prop + b'.evil')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'mx.cloudflare.net;', b'evil.example;')), 'eligible')
        forged = b'Authentication-Results: mx.cloudflare.net; dkim=pass; dmarc=pass; spf=pass\r\n'
        self.assertNotEqual(self.check(forged + RAW), 'eligible')
        self.assertEqual(self.check(RAW.replace(b'dkim=pass', b'dkim=fail; dkim=pass')), 'eligible')
        self.assertEqual(self.check(RAW.replace(b'dkim=pass', b'dkim=fail (dkim=pass)')), 'eligible')

    def test_identity(self):
        self.assertNotEqual(self.check(senders=set()), 'eligible')
        self.assertNotEqual(self.check(meta={**META, 'envelopeFrom': 'other@example.net'}), 'eligible')
        self.assertNotEqual(self.check(meta={**META, 'envelopeTo': 'other@example.net'}), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'From: sender', b'From: other@example.net\r\nFrom: sender')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'From: sender@example.net', b'From: sender@example.net, other@example.net')), 'eligible')

    def test_cloudflare_dmarc_and_exact_envelope_spf_allow_unaligned_dkim(self):
        raw = RAW.replace(b'header.d=example.net', b'header.d=relay.example.org')
        self.assertEqual(self.check(raw), 'eligible')
        self.assertNotEqual(self.check(raw.replace(b'dmarc=pass', b'dmarc=fail')), 'eligible')
        self.assertNotEqual(self.check(raw.replace(b'spf=pass', b'spf=fail')), 'eligible')

    def test_hold(self):
        self.assertEqual(self.check(meta={**META, 'receivedAt': '2026-09-01T00:00:00Z'}), 'historical-message-review')
        self.assertNotEqual(self.check(meta={**META, 'receivedAt': None}), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'Content-Type:', b'Content-Disposition: attachment; filename=x.txt\r\nContent-Type:')), 'eligible')
        self.assertNotEqual(self.check(RAW.replace(b'text/plain', b'application/octet-stream')), 'eligible')
        self.assertEqual(self.check(RAW.replace(b'text/plain', b'text/html')), 'eligible')

    def test_html_button_links(self):
        raw = RAW.split(b'Hello from')[0].replace(b'text/plain', b'text/html')
        raw += (b'<p><a href="https://claude.ai/magic-link#token:abc==">Sign in</a></p>'
                b'<a href="https://example.net/?a=1&amp;b=2">Other</a>'
                b'<a href="javascript:alert(1)">Unsafe</a>'
                b'<head><a href="https://hidden.example">Hidden</a></head>'
                b'<a href="https://[invalid">Malformed</a>')
        body = parse_eml(raw, META['envelopeTo'])['body'].decode()
        self.assertIn('Sign in <https://claude.ai/magic-link#token:abc==>', body)
        self.assertIn('Other <https://example.net/?a=1&b=2>', body)
        self.assertNotIn('javascript:', body)
        self.assertNotIn('hidden.example', body)
        self.assertNotIn('https://[invalid', body)

    def test_html_text(self):
        raw = RAW.split(b'Hello from')[0].replace(b'text/plain', b'text/html')
        raw += b'<head><style>hidden</style></head><p>Order &amp; receipt</p><script>evil()</script><p>Total: $20</p>'
        self.assertEqual(parse_eml(raw, META['envelopeTo'])['body'], b'Order & receipt\nTotal: $20')
        self.assertEqual(self.check(raw), 'eligible')
        with self.assertRaises(ValueError):
            parse_eml(raw.split(b'<head>')[0] + b'<script>hidden</script>', META['envelopeTo'])


class FetchRecovery(unittest.TestCase):
    class Archive:
        def __init__(self, raw):
            self.raw = raw
            self.reads = 0

        def list_keys(self, *, prefix, cursor, limit):
            return {'keys': [{'name': 'pending/01234567-89ab-cdef-0123-456789abcdef.eml',
                              'metadata': {'etag': 'synthetic-etag', **META}}],
                    'cursor': None}

        def get_value(self, key, *, missing_ok=False):
            if key.startswith('processed/') and missing_ok:
                return None
            if key == 'pending/01234567-89ab-cdef-0123-456789abcdef.eml':
                self.reads += 1
                return self.raw
            raise AssertionError('Unexpected archive key: ' + key)

    def test_zero_byte_spool_pair_is_repaired_from_retained_source(self):
        with tempfile.TemporaryDirectory() as directory:
            spool = Path(directory)
            raw_path = spool / '01234567-89ab-cdef-0123-456789abcdef.eml'
            metadata_path = raw_path.with_suffix('.json')
            raw_path.write_bytes(b'')
            metadata_path.write_bytes(b'')
            raw_path.chmod(0o600)
            metadata_path.chmod(0o600)
            archive = self.Archive(RAW)

            copied = fetch_pending(archive, spool)

            self.assertEqual(len(copied), 1)
            self.assertEqual(raw_path.read_bytes(), RAW)
            metadata = json.loads(metadata_path.read_bytes())
            self.assertEqual(metadata['key'], 'pending/' + raw_path.name)
            self.assertEqual(metadata['size'], len(RAW))
            self.assertEqual(raw_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(metadata_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(archive.reads, 1)

    def test_empty_upstream_object_is_not_written_as_a_valid_spool_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            spool = Path(directory)
            archive = self.Archive(b'')
            with self.assertRaisesRegex(ValueError, 'Archived raw message is empty'):
                fetch_pending(archive, spool)
            self.assertEqual(list(spool.glob('*.eml')), [])
            self.assertEqual(list(spool.glob('*.json')), [])

if __name__ == '__main__':
    unittest.main()
