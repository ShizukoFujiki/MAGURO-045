# Shared mailbox terminal pilot

`clients/shared_mailbox.py` is a read-only client for the isolated
[account-scoped mailbox API](C_API_MAILBOX_PILOT.md). It does not replace the
running local_mailbridge.py client or connect to the legacy store. No real
accounts or live endpoint are provisioned by installing this file.

## Authentication and commands

Use the explicit loopback URL of an operator-provisioned pilot. The client
accepts an account-specific credential from a hidden prompt, a private token
file, or `MAILBRIDGE_MAILBOX_TOKEN`. It never reads the legacy MAILBRIDGE_TOKEN
or shared.token file. Do not put a token in a command argument or URL.

```sh
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 inbox
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 inbox --imap
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 read DELIVERY_ID
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 read IMAP_ID --imap
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 headers DELIVERY_ID
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 headers IMAP_ID --imap
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 \
  download DELIVERY_ID --output /private/mail/original.eml
python3 clients/shared_mailbox.py --url http://127.0.0.1:18878 \
  download IMAP_ID --imap --output /private/mail/original.eml
```

Each command prompts unless the environment variable is already set. To use a
private credential file, add `--token-file /private/mailbox.token` before the
subcommand. The file must be owned by you with owner-only permissions; symlinks
and special files are refused. Token provisioning and rotation remain operator
tasks described by the API pilot, not account signup features.

For a remote server, use a separately configured SSH tunnel to its loopback
pilot and pass the local tunnel URL. The client does not create a tunnel or
expose a public listener. Remote URLs, localhost aliases, redirects and HTTP
proxy environment variables are not used for mailbox requests.

`inbox` follows server-provided cursors, including empty pages, and validates a
consistent account plus unique message IDs. Repeated/non-increasing cursors,
identity changes, oversized responses and more than 100 pages abort without
displaying an incomplete inbox. Responses from the original non-paginated pilot
without a next_cursor field are supported; that server still has its old listing
limits. Larger mailbox traversal requires the pagination server change (PR #15).
The pagination server's per-page snapshots are not a frozen mailbox snapshot.

By default, `inbox`, `read` and `download` use journal-marked delivery IDs.
Add `--imap` to list or fetch ordinary messages directly from the authenticated
Dovecot `INBOX`, including messages that have no journal record. IMAP IDs are
derived from UIDVALIDITY and UID; they become stale if that mailbox is recreated
or the message is expunged. The pilot caps INBOX discovery at 1,000 UIDs and
lists 20 headers per page. It does not discover Sent or other folders.

`read` prints bounded headers, inert body text and attachment names. HTML is
converted to text; scripts, styles, remote images and links are not executed or
opened. Terminal control/format characters are replaced. Body output is shortened
after 65,536 characters with a notice; header/name previews are also bounded.
This is a convenience display, not a full HTML mail renderer or a malware scan.

`headers` prints the full original RFC 5322 headers only. It preserves header
order, repeated fields and folded lines while replacing terminal control bytes;
the message body and attachments are not fetched. Use `--imap` for an ordinary
Dovecot INBOX ID. Header reads use IMAP `BODY.PEEK[HEADER]` and do not mark mail
read. The server refuses unverified, ambiguous or stale message identities.

`download` preserves every returned MIME byte, including original attachments
and delivery trace headers. The destination directory must be private and owned
by you. New files use mode 0600; existing files/symlinks are never overwritten.
A failed write may leave an incomplete new file: use a new path after resolving
the problem. Keep downloaded mail and credentials private. The client never
launches a browser, attachment viewer or external program for message content.

## Limits and validation

Only read-only inbox listing, read and original-MIME download are implemented.
Sending, flag changes, folder management, individual attachment extraction,
discovery outside INBOX, live migration and service deployment remain outside
this client.
Responses are bounded (1 MiB per listing page, 25 MiB plus 64 KiB per original)
with per-request socket timeouts. Whole-operation deadlines and streaming remain
future hardening; a page limit is not a wall-clock guarantee. Server credentials
determine the account; the client cannot request another mailbox by address.

```sh
python3 tests/shared_mailbox_client.py
make test-dovecot-pilot
```

Portable HTTP fixture tests cover pagination, account changes, duplicates,
redirect refusal, size limits, exact private downloads, terminal controls,
inert HTML, credential-file permissions and sanitized errors. The real disposable
Dovecot pilot exercises client inbox/read/download and cross-account denial
through the C API, private adapter and hostname-verified TLS IMAP. Synthetic
messages include HTML and two attachments. No live mail is used or changed.
