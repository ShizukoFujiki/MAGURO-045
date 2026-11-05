# Inspect mailbox headers and source without API tokens

`clients/inspect_mail.py` is a read-only direct IMAP utility. It prompts for the
individual mailbox password using a hidden prompt, authenticates over verified
TLS, and does not use Codex, an API token, an Ubuntu account or an SSH tunnel.
This is a client building block, not a deployed public service or browser portal.
The cloud IMAP endpoint and production mailbox credentials are not yet ready.
It cannot inspect the current legacy decoded store or its held-message archive.

## Commands after the standard mailbox service is deployed

Replace the example host/account with issued server settings. These commands can
run on a user's computer with Python 3; no server administrative login is needed.
The following hostname is an example, not a claim of a working public endpoint.

```sh
python3 clients/inspect_mail.py --host postoffice.example.com --account you@example.com list
```

The listing shows the latest 20 UIDs with date, sender and subject, along with the
folder's UIDVALIDITY. UIDs identify messages only within that folder and validity
epoch; they are not global IDs or list-row numbers. Copy the UID and UIDVALIDITY
from the listing for the next command. A separate hidden password prompt occurs
for each command; passwords are not stored in configuration or command arguments.

```sh
python3 clients/inspect_mail.py --host postoffice.example.com --account you@example.com headers 123 --uidvalidity 456
```

To save headers or the complete stored message, use a new filename inside a private
directory. Files are created exclusively with mode 0600; existing files are never
overwritten. On Windows/Python environments where owner/mode checks do not map to
the required semantics, the tool can refuse saving; Windows ACL support is not
claimed by the current implementation.

```sh
python3 clients/inspect_mail.py --host postoffice.example.com --account you@example.com headers 123 --uidvalidity 456 --output /private/path/headers.txt
python3 clients/inspect_mail.py --host postoffice.example.com --account you@example.com download 123 --uidvalidity 456 --output /private/path/message.eml
```

`--folder Sent` or another supported ASCII mailbox name selects a different folder.
Folder names are safely quoted, control characters refused, and the same identity
checks apply. Non-ASCII IMAP mailbox-name encoding is not implemented yet. Listings
over 1,000 UIDs are refused rather than claiming completeness; pagination remains
future work. Reads use read-only selection and BODY.PEEK, preserving unread state.

The client checks declared message size before fetching message content, limits
headers to 64 KiB, and checks UID and returned literal size. Certificate validation
and hostname checks cannot be disabled. `--port` and `--ca-file` support an isolated
private-CA pilot; they do not waive validation. The injected connection factory is
used only by generated-fixture tests and the actual disposable Dovecot pilot.

## What the source means

Download preserves the exact stored mailbox source. Incoming messages may contain
local delivery headers in addition to the unchanged original SMTP MIME. Legacy
composition exports remain labeled generated representations; no missing SMTP
headers are reconstructed. This does not query AOL's or Proton's later filtering
decision unless their original received message was itself preserved in this mailbox.
Terminal header display sanitizes control characters; downloading retains exact
bytes. Neither operation executes HTML or opens links or attachments.

## Validation and remaining interface work

Seven fixture tests exercise mandatory TLS settings, read-only PEEK requests,
UIDVALIDITY changes, UID/size mismatches, UID listing and folder-name quoting.
`make test-dovecot-pilot` additionally proves password login, header-only reads,
exact source download, private files, account isolation and unchanged unread state
against actual disposable Dovecot with a verified certificate. No real credentials
or Internet messages are used.

This utility reduces dependence on API credentials for technical users. It is not
the final ordinary-user interface. Finish production canonical delivery, public
TLS, credentials, Apple Mail/Outlook access and a properly authenticated mailbox
portal with View headers/Download source and held-mail status before claiming
general self-service access.
