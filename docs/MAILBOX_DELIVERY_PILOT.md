# Journaled original-MIME delivery pilot

PR #4 integrated the inbound/client improvements and isolated submission pilot.
This next stage adds `scripts/mailbox_delivery.py`, exercised by the disposable
Dovecot pilot. It is not enabled in live polling, the SMTP filter or the C API.
The submission Milter still captures and discards synthetic test messages.

## Delivery behavior

The adapter accepts a stable archive/source ID, one exact provisioned recipient,
an envelope sender and original SMTP MIME bytes. The trusted caller supplies the
local LMTP connection factory and must authorize and screen recipients before
calling it. There is no public endpoint, default live socket or live mailbox
configuration in this module.

Original bytes, SHA-256 digest, envelope and source identity are committed to a
private SQLite journal before sending. The directory is owner-only; database
and lock are mode 0600. SQLite uses rollback journaling and EXTRA synchronous
commits; both the parent containing the journal directory and the journal
directory containing the database are synced before sending, including on retry
after a failed sync. A sync failure prevents network delivery. An exclusive
file lock serializes adapter attempts across processes.

| State | Meaning and retry behavior |
| --- | --- |
| `ready` | Preserved original, not attempted or explicitly refused with 4xx; retry allowed |
| `attempted` | Attempt committed before connection/send; outcome may be uncertain; retry refused |
| `delivered` | LMTP accepted the single recipient and receipt was committed; reuse receipt |
| `rejected` | Explicit 5xx refusal; retry refused pending operator review |

One source ID/recipient pair cannot be reused with a changed sender or original.
Different recipients have separate records. The caller must use stable canonical
recipient addresses consistently; alias/case normalization and provisioning are
outside this prototype.

The attempted boundary is conservative: even a connection failure requires
review rather than guessing that retry is safe. A crash between mailbox
acceptance and receipt commit also remains attempted. This is not a claim of
general exactly-once delivery across independent mailbox and journal transactions.
Evidence-based reconciliation is now available in the isolated pilot for marked
attempts; see [recovery rules and verification](MAILBOX_RECONCILIATION.md).
Do not reset an uncertain record or generate a new source ID to force a retry;
first establish whether the original reached the mailbox.

MIME must be nonempty, at most 25 MiB, CRLF-formatted and CRLF-terminated.
Unsupported framing is rejected instead of silently rewriting the original.
Neither MIME conversion nor attachment extraction occurs in this adapter. New
deliveries prepend a journal-generated trace header while preserving original
bytes. A sender-supplied `X-Mailbridge-Delivery-ID` header is rejected.

## Validation

```sh
make test
make test-dovecot-pilot
```

The twelve portable delivery tests cover saved originals/receipts, conflicting source
reuse, lost final replies, abrupt sender-process exit, temporary and permanent
refusals, recipient separation, invalid input rejection, pre-send directory-sync
ordering, recovery from parent/database-directory sync failures, and populated
legacy-journal migration. Eight additional reconciliation tests cover recovery
evidence and cases where an uncertain state must be retained.

The Dovecot pilot also passed: it sends synthetic HTML and two attachments through
the adapter, then reopens the journal and retries without opening another LMTP
connection. Encrypted IMAP sees exactly one message preserving original MIME,
and the other account remains empty. Existing authentication, folder and read-state
checks pass. All artifacts are removed with the private temporary directory.

## Remaining integration

The opt-in [historical placement pilot](HISTORICAL_MAIL_PLACEMENT.md) now adds
journaled IMAP APPEND with explicit gateway receipt dates and read-only MIME/date
verification. LMTP remains the default. This is not wired into a real manifest
runner or live ingress, and requires separate placement-policy review.

The journal is delivery bookkeeping and retained input, not another user-visible
mailbox. No second live mailbox view is activated. The isolated reconciliation
extension confirms existing marked deliveries without resending. Next work is
account-scoped C API access to the same IMAP backend, followed
by reviewed raw-archive polling/acknowledgment integration and historical migration.
The current Cloudflare/C-store importer is unchanged; do not run both delivery
paths for an actual mailbox without a migration plan.

Quota/retention, restore reconciliation, an operator recovery workflow, service
hardening and full SMTP-to-mailbox delivery remain unfinished. These tests do not
simulate machine power loss or establish production readiness.
