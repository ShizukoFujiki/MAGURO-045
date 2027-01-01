# Read-only C API / IMAP pilot

This opt-in, isolated prototype connects the C HTTP API to the canonical
Dovecot mailbox through a private Python Unix-socket adapter. It does not
replace the running Mailbridge service or enable public account signup.

## Verified behavior

- Each opaque bearer credential selects one configured IMAP account. The
  legacy shared token, mailbox headers and account query parameters cannot
  select another account.
- `GET /v1/mailbox/messages` lists marked, journaled pilot deliveries that
  still exist in that account's IMAP folders.
- Follow `next_cursor` with `GET /v1/mailbox/messages?after=CURSOR` until the
  response returns `next_cursor: null`. The only accepted query form is a
  single lowercase 32-hex `after` value; it cannot select another account.
- `GET /v1/mailbox/messages/DELIVERY_ID/raw` returns the actual IMAP MIME
  message, including its delivery marker and original MIME suffix.
- `GET /v1/mailbox/messages/DELIVERY_ID/headers` returns only the full original
  RFC 5322 header block. It finds the journal-marked copy with read-only folder
  searches and `BODY.PEEK[HEADER]`, then confirms the marker and saved original
  header suffix; it never fetches the message body or attachments.
- `GET /v1/mailbox/inbox` lists ordinary messages found by read-only IMAP
  `UID SEARCH ALL` in the authenticated account's `INBOX`, including mail
  delivered directly to Dovecot without a Mailbridge journal record. It reads
  bounded headers only; `GET /v1/mailbox/inbox/IMAP_ID/raw` retrieves the
  selected message and its original MIME attachments.
- `GET /v1/mailbox/inbox/IMAP_ID/headers` returns only that message's original
  header block using `BODY.PEEK[HEADER]`. Both header routes preserve repeated
  fields and folded lines, are account-scoped, and leave message flags alone.
  Header blocks are limited to 64 KiB; missing, stale, ambiguous or unverifiable
  identities fail without synthesizing headers.
- IMAP IDs encode the selected INBOX `UIDVALIDITY` and UID. They remain usable
  while that UIDVALIDITY is unchanged, but can become stale after mailbox
  recreation or message expunge. A stale UIDVALIDITY returns 409 and the client
  must restart the listing. This route is separate from journal delivery IDs.
- Delivery IDs survive folder moves. Folder, UIDVALIDITY and UID are fresh
  observations, not permanent message identifiers. Deleted messages disappear
  from the API even while their delivery receipts remain in the journal.
- Reads use read-only IMAP operations and BODY.PEEK, preserving unread state.
  Missing, duplicate, changed or unavailable evidence never falls back to the
  legacy store. Ambiguous evidence fails the request.
- All pilot HTTP responses, including errors, send `Cache-Control: no-store`
  so compliant browsers and proxies do not retain private mailbox responses.

The real disposable Dovecot test exercises the entire C HTTP → private adapter
→ hostname-verified TLS IMAP path, including HTML, two attachments, account
isolation, folder moves, deletion, header-only reads and unchanged unread state.
Portable API tests additionally exercise adapter/IMAP outages, invalid
credentials, repeated and folded headers, and ensure a header request uses only
`BODY.PEEK[HEADER]`.
The disposable Dovecot fixture also verifies operator-managed account creation,
password reset (old password rejected), disablement, and re-enablement using
only its temporary passwd file. This is lifecycle coverage for the pilot
backend; Mailbridge does not provide account signup or credential management.

## Running the disposable test

From the repository root:

```sh
make test
make test-dovecot-pilot
```

The second command creates private disposable accounts, certificates, config
and journals, starts both API components and Dovecot, then cleans them up.
It requires the existing pilot dependencies described in DOVECOT_PILOT.md.
It sends no Internet mail and performs no Cloudflare KV operations.

For an operator-created isolated environment, the component commands are:

```sh
python3 scripts/mailbox_backend.py --config /private/pilot/config.json --socket /private/pilot/api.sock
build/mailbridge --mailbox-pilot /private/pilot/api.sock 18878
```

Use a short absolute socket path in an owner-only directory. The config and
journal must be private and owned by the running user. Config has this shape
(values below are placeholders, not credentials):

```json
{
  "journal": "/private/pilot/journal",
  "imap": {
    "host": "certificate-hostname.example",
    "connect_host": "127.0.0.1",
    "port": 19993,
    "ca_file": "/private/pilot/ca.pem"
  },
  "accounts": [{
    "address": "pilot@example.test",
    "password": "DISPOSABLE_IMAP_PASSWORD",
    "token_sha256": "SHA256_HEX_OF_RANDOM_API_TOKEN"
  }]
}
```

Generate independent high-entropy API tokens; only their SHA-256 hashes belong
in config. Tokens must contain 32–256 ASCII letters, digits, underscores or
hyphens. IMAP passwords remain sensitive plaintext in this private pilot config.
The C listener binds loopback; the adapter verifies the peer UID and restricts
its socket permissions. This assumes a trusted local operator and user account.

## Limits and remaining work

This is a read-only pilot for journal-marked deliveries, not a complete listing
of arbitrary existing mail. It supports at most eight configured accounts and
twenty journal records per page. Folder search and fetch bounds come from
mailbox_reconcile.py. Before loading message bytes, a read-only SQLite snapshot
checks delivery IDs and individual 25 MiB size limits, then selects a prefix
within a combined 50 MiB journal-byte budget. Large listings continue in smaller
pages instead of exceeding that budget. A single record that cannot fit returns
413 before IMAP access. Duplicate/invalid journal IDs fail the request.
This bounds journal input, not total process memory or IMAP work;
streaming and an overall request deadline still need hardening before expanding
the pilot. Socket timeouts are per operation.

Pages use lexicographic delivery-ID order, not arrival order. A cursor identifies
the last journal record examined, including records whose messages were deleted.
An empty `messages` array can therefore still have a `next_cursor`; continue until
the cursor is null. The cursor is a position, not an authentication credential.
Every query still filters by the authenticated account. Each page has its own
journal snapshot and fresh IMAP observations; a multi-page walk is not a frozen
mailbox snapshot. Concurrent insertions before the cursor may appear only after
restarting the listing. There is no cursor expiry or persistent listing session.
SQLite scan/query planning is not given a hard work budget in this pilot.

Writes, flag updates, folder discovery beyond INBOX, migration of live mail,
production credential provisioning/rotation, concurrent service operation,
rate limiting, public HTTPS and external-client acceptance remain future work.
INBOX discovery is capped at 1,000 UIDs and 20
messages per page; responses are not a frozen mailbox snapshot. Duplicate markers
require operator investigation. No live deployment, SMTP cutover, Worker change
or additional polling is part of this change.

The separate optional [legacy API ownership gate](LEGACY_API_OWNERSHIP_GATE.md)
allows the old C API to cooperate with the shared ingress ownership checkpoint
during an isolated handoff rehearsal. It remains disabled by default and has not
been configured on the live service.

The next-stage [migration plan](MAILBOX_MIGRATION_PLAN.md) separates offline
inventory, disposable rehearsal, ingress ownership and rollback prerequisites.

The opt-in [terminal client](SHARED_MAILBOX_TERMINAL.md) can list and read pilot
messages and save original MIME without changing the legacy live client.
