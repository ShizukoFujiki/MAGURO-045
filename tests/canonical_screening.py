"""Synthetic gateway policy: complete MIME delivery without legacy extraction."""
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import poll_inbound as poll

ACCOUNT = 'maildev@hymecymeyseh.fun'
META = {'envelopeTo': ACCOUNT, 'envelopeFrom': 'bounce@example.test',
        'receivedAt': '2026-11-01T12:00:00Z'}


def fixture():
    m = EmailMessage(policy=SMTP)
    m['Received'] = 'from synthetic.example.test by cloudflare-email.net (cloudflare) id fixture'
    m['Authentication-Results'] = ('mx.cloudflare.net; dkim=pass header.d=relay.example.test; '
        'dkim=pass header.d=example.test; dmarc=pass header.from=example.test; '
        'spf=pass smtp.mailfrom=bounce@example.test')
    m['X-CF-SpamH-Score'] = '1'
    m['From'] = 'synthetic@example.test'
    m['To'] = 'not-the-owner@example.test'
    m['Subject'] = 'Screenshot-only full MIME'
    m.make_mixed()
    for i in (1, 2):
        m.add_attachment(bytes([i]), maintype='image', subtype='png', filename=f'{i}.png')
    return m.as_bytes()


class CanonicalScreeningTests(unittest.TestCase):
    def check(self, raw=None, metadata=None, accounts=frozenset({ACCOUNT})):
        return poll.screen(fixture() if raw is None else raw, META if metadata is None else metadata,
                           set(), poll.timestamp('2026-11-01T00:00:00Z'),
                           sender_policy='authenticated', canonical_accounts=accounts)

    def test_complete_mime_does_not_call_legacy_parser(self):
        with patch.object(poll, 'parse_eml', side_effect=AssertionError('Legacy extraction forbidden')):
            self.assertEqual(self.check(), 'eligible')

    def test_legacy_import_still_reports_existing_limit(self):
        result = poll.screen(fixture(), META, set(), poll.timestamp('2026-11-01T00:00:00Z'),
                             sender_policy='authenticated')
        self.assertEqual(result, 'multiple-attachments-not-supported')

    def test_each_gateway_auth_failure_still_blocks_complete_mime(self):
        for method in (b'spf', b'dmarc'):
            self.assertEqual(self.check(fixture().replace(method + b'=pass', method + b'=fail')),
                             'authentication-not-passing-or-aligned')
        self.assertEqual(self.check(fixture().replace(b'dkim=pass header.d=example.test',
                                                     b'dkim=fail header.d=example.test')),
                         'authentication-not-passing-or-aligned')

    def test_gateway_trace_duplicate_results_spam_and_cutoff_remain_required(self):
        raw = fixture()
        self.assertEqual(self.check(raw.replace(b'by cloudflare-email.net', b'by attacker.example.test')),
                         'missing-gateway-trace')
        self.assertEqual(self.check(b'Authentication-Results: mx.cloudflare.net; dkim=pass\r\n' + raw),
                         'missing-or-ambiguous-authentication')
        self.assertEqual(self.check(raw.replace(b'X-CF-SpamH-Score: 1', b'X-CF-SpamH-Score: 9')),
                         'spam-score-missing-or-needs-review')
        self.assertEqual(self.check(metadata={**META, 'receivedAt': '2026-10-01T00:00:00Z'}),
                         'historical-message-review')

    def test_explicit_envelope_account_not_visible_to_controls_ownership(self):
        self.assertEqual(self.check(), 'eligible')
        self.assertEqual(self.check(metadata={**META, 'envelopeTo': 'not-the-owner@example.test'}),
                         'recipient-not-configured')
        for accounts in (set(), [ACCOUNT], {123}, {'invalid'}):
            self.assertEqual(self.check(accounts=accounts), 'invalid-canonical-recipient-policy')

    def test_noncanonical_lines_and_reserved_delivery_marker_require_review(self):
        for raw in (fixture().replace(b'\r\n', b'\n'), fixture().rstrip(b'\r\n'),
                    b'X-Mailbridge-Delivery-ID: forged\r\n' + fixture()):
            self.assertEqual(self.check(raw), 'canonical-source-format-review')

    def test_separate_raw_size_caps_and_malformed_mime(self):
        with patch.object(poll, 'MAX_RAW', 1):
            self.assertEqual(self.check(), 'canonical-message-too-large')
        # Malformed or unsupported MIME must never bypass the explicit source
        # checks; a truncated declared multipart is a definite parser defect.
        raw = fixture().split(b'--')[0]
        self.assertEqual(self.check(raw), 'malformed-mime')

    def test_allowlist_attachment_review_policy_is_not_silently_relaxed(self):
        result = poll.screen(fixture(), META, {'synthetic@example.test'},
                             poll.timestamp('2026-11-01T00:00:00Z'),
                             {'synthetic@example.test': ['return.example.test']},
                             canonical_accounts={ACCOUNT})
        self.assertEqual(result, 'sender-not-allowed')
        meta = {**META, 'envelopeFrom': 'synthetic@example.test'}
        raw = fixture().replace(b'smtp.mailfrom=bounce@example.test', b'smtp.mailfrom=synthetic@example.test')
        self.assertEqual(poll.screen(raw, meta, {'synthetic@example.test'},
                                    poll.timestamp('2026-11-01T00:00:00Z'), canonical_accounts={ACCOUNT}),
                         'attachment-review')


if __name__ == '__main__':
    unittest.main(verbosity=2)
