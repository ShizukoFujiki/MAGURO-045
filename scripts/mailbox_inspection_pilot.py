"""Actual password-login header/source inspection on disposable Dovecot."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'clients'))
from inspect_mail import Mailbox
from shared_mailbox import save_original


def exercise(base, *, connect, port, original, password, other_password):
    account = Mailbox('postoffice.hymecymeyseh.fun', 'pilot@hymecymeyseh.fun', password,
                      port=port, ca_file=str(base / 'cert.pem'), connect=connect)
    try:
        validity, uids = account.listing('Projects')
        assert len(uids) == 1
        headers = account.fetch(uids[0], validity, folder='Projects', headers=True)
        assert b'Subject:' in headers and b'Content-Type:' in headers
        # Header retrieval must not include the MIME body/attachments.
        assert headers.endswith(b'\r\n\r\n')
        raw = account.fetch(uids[0], validity, folder='Projects')
        assert raw.endswith(original)
        path = base / 'password-client-source.eml'
        save_original(path, raw)
        assert path.read_bytes() == raw and path.stat().st_mode & 0o777 == 0o600
        status, flags = account.client.uid('FETCH', uids[0], '(FLAGS)')
        assert status == 'OK' and all(b'\\Seen' not in row for row in flags)
        try:
            account.fetch(uids[0], str(int(validity) + 1), folder='Projects')
            raise AssertionError('Stale mailbox identity permitted inspection')
        except ValueError:
            pass
    finally:
        account.close()
    other = Mailbox('postoffice.hymecymeyseh.fun', 'other@hymecymeyseh.fun', other_password,
                    port=port, ca_file=str(base / 'cert.pem'), connect=connect)
    try:
        assert other.listing()[1] == []
    finally:
        other.close()
    print('PASS: mailbox-password login without API token, verified TLS, header-only and exact '
          'source download, private output, account isolation, stale UIDVALIDITY refusal and unchanged unread state.')
