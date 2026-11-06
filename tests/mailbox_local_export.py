"""Offline evidence-preserving local export; no live data or connections."""
import copy
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
import sys
import unittest
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from mailbox_local_export import export_record, message_id


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.meta = {'from': 'maildev@hymecymeyseh.fun', 'to': 'external@example.test',
                     'subject': quote('Local café 日本語', safe=''), 'filename': '',
                     'created': 123, 'reply_to': ''}
        self.body = b'No final newline\r\nsecond line\n'

    def export(self, **kw):
        return export_record('a' * 32, self.meta, self.body, reviewed_local=True, **kw)

    def test_deterministic_representation_preserves_exact_body_and_metadata(self):
        before = copy.deepcopy(self.meta)
        first = self.export()
        self.assertEqual(first, self.export())
        m = BytesParser(policy=default).parsebytes(first['raw'])
        self.assertEqual(m.get_payload(decode=True), self.body)
        self.assertEqual(str(m['Subject']), 'Local café 日本語')
        self.assertEqual(str(m['To']), self.meta['to'])
        self.assertEqual(str(m['Message-ID']), message_id('a' * 32))
        self.assertFalse(first['delivery_authorized'])
        self.assertFalse(first['original_smtp_mime'])
        self.assertEqual(self.meta, before)

    def test_binary_attachment_and_unicode_name_preserved_deterministically(self):
        self.meta['filename'] = quote('é.bin', safe='')
        raw = bytes(range(256))
        first = self.export(attachment=raw)
        self.assertEqual(first, self.export(attachment=raw))
        parts = list(BytesParser(policy=default).parsebytes(first['raw']).iter_parts())
        self.assertEqual(parts[0].get_payload(decode=True), self.body)
        self.assertEqual(parts[1].get_payload(decode=True), raw)
        self.assertEqual(parts[1].get_filename(), 'é.bin')

    def test_reply_requires_explicit_target_and_retains_unresolved_reference(self):
        self.meta['reply_to'] = 'b' * 32
        first = self.export()
        self.assertEqual(first['unresolved_reply_id'], 'b' * 32)
        self.assertNotIn(b'In-Reply-To:', first['raw'])
        target = message_id('b' * 32)
        linked = self.export(reply_ids={'b' * 32: target})
        m = BytesParser(policy=default).parsebytes(linked['raw'])
        self.assertEqual(str(m['In-Reply-To']), target)
        self.assertIsNone(linked['unresolved_reply_id'])
        with self.assertRaises(ValueError):
            self.export(reply_ids={'b' * 32: '<x@x>\r\nBcc: victim@example.test'})

    def test_absent_source_key_does_not_automatically_authorize_local_provenance(self):
        with self.assertRaises(ValueError):
            export_record('a' * 32, self.meta, self.body)
        self.meta['source_key'] = '0' * 64
        with self.assertRaises(ValueError):
            self.export()

    def test_invalid_metadata_and_attachment_mismatch_refused(self):
        for field, value in (('subject', 'bad%0D%0ABcc%3Aevil'), ('filename', '%ZZ'),
                             ('created', True), ('created', -1), ('reply_to', 'invalid'),
                             ('from', 'injected\r\n@example.test')):
            with self.subTest(field=field, value=value):
                original = self.meta.copy()
                self.meta[field] = value
                with self.assertRaises(ValueError):
                    self.export()
                self.meta = original
        with self.assertRaises(ValueError):
            self.export(attachment=b'unnamed')
        self.meta['filename'] = 'missing.bin'
        with self.assertRaises(ValueError):
            self.export()

    def test_changed_content_changes_digest_but_not_legacy_identity(self):
        first = self.export()
        self.body = b'changed'
        second = self.export()
        self.assertEqual(first['message_id'], second['message_id'])
        self.assertNotEqual(first['sha256'], second['sha256'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
