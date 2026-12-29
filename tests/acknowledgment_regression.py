"""Regression tests for safe acknowledgment of imported attachments."""
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ack_inbound as ack

MID = 'a' * 32
RAW = b'synthetic message'
PARSED = {'from': 'sender@example.test', 'to': 'recipient@example.test',
          'subject': 'Synthetic', 'filename': 'photo.jpg',
          'body': b'body', 'attachments': [('photo.jpg', b'image-data')]}

class FakePath:
    name = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa.eml'
    parent = None
    def __init__(self):
        self.parent = self
    def lstat(self):
        return SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=os.getuid())
    def with_suffix(self, suffix):
        return self
    def exists(self):
        return False
    def is_symlink(self):
        return False

class AcknowledgmentRegression(unittest.TestCase):
    def run_case(self, attachment_list, payload=b'image-data', expect_success=True,
                 parsed=PARSED):
        reader = Mock()
        def get(path):
            if path.endswith('/metadata'):
                return json.dumps({'from': parsed['from'], 'to': parsed['to'],
                                   'subject': parsed['subject'], 'filename': parsed['filename']}).encode()
            if path.endswith('/attachments'):
                return json.dumps(attachment_list).encode()
            if path.endswith('/attachments/0'):
                return payload
            return parsed['body']
        reader.get.side_effect = get
        client = Mock()
        client.get_value.return_value = RAW
        client.get_metadata.return_value = {'envelopeTo': parsed['to']}
        with patch.object(ack, 'Path', return_value=FakePath()), \
             patch.object(ack, 'private_bytes', return_value=RAW), \
             patch.object(ack, 'parse_eml', return_value=parsed), \
             patch.object(ack, 'encoded', side_effect=lambda x: x), \
             patch.object(ack, 'MailbridgeReader', return_value=reader), \
             patch.object(ack, 'read_receipt', return_value=None), \
             patch.object(ack, 'save_receipt') as save:
            if expect_success:
                result = ack.acknowledge(client, 'ignored', MID, 'ignored', 'synthetic')
                self.assertEqual(result['message_id'], MID)
                client.put_receipt.assert_called_once()
                save.assert_called_once()
            else:
                with self.assertRaises(ValueError):
                    ack.acknowledge(client, 'ignored', MID, 'ignored', 'synthetic')
                client.put_receipt.assert_not_called()
                save.assert_not_called()

    def test_legacy_filename_list_is_accepted(self):
        self.run_case(['photo.jpg'])

    def test_legacy_single_attachment_parser_shape_is_accepted(self):
        parsed = {key: value for key, value in PARSED.items() if key != 'attachments'}
        parsed['attachment'] = b'image-data'
        self.run_case(['photo.jpg'], parsed=parsed)

    def test_structured_attachment_list_is_accepted(self):
        self.run_case({'attachments': [{'index': 0, 'filename': 'photo.jpg'}]})

    def test_incorrect_attachment_index_cannot_acknowledge(self):
        self.run_case({'attachments': [{'index': 1, 'filename': 'photo.jpg'}]},
                      expect_success=False)

    def test_changed_attachment_cannot_acknowledge(self):
        self.run_case(['photo.jpg'], payload=b'different', expect_success=False)

if __name__ == '__main__':
    unittest.main()
