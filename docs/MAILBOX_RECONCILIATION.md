# Recovery of uncertain pilot deliveries

`scripts/mailbox_reconcile.py` adds evidence-based recovery to the isolated
journaled LMTP pilot. It is not connected to live mail, Cloudflare polling, the
submission filter or the C API. The filter remains a capture-and-discard sink.

## Identifying a delivery

For new deliveries, `mailbox_delivery.py` generates a random delivery token and
commits it to the private journal before any network attempt. The transmitted
message has one added `X-Mailbridge-Delivery-ID` header followed by the unchanged
original MIME. The journal retains original bytes and their original digest.
Input already containing this reserved header is rejected to prevent a sender
from supplying the adapter's delivery marker. This changes the pilot's wire
message: it adds a trace header; it does not promise raw wire equality or
end-to-end cryptographic-signature compatibility for every MIME message.

The journal schema gains a nullable `delivery_id` column. Old confirmed receipts
remain valid. Safe-to-retry legacy ready rows get a token before their next
attempt; legacy uncertain deliveries without a token require manual review.
They are never matched by Message-ID or similar-looking contents alone.

## Reconciliation

The trusted caller supplies a certificate-verified, already authenticated IMAP
session for the exact journal recipient. The explicit `account` argument must
equal that recipient; it is an assertion by the caller, not a new authorization
mechanism. Credential provisioning, account isolation at the API and TLS session
creation remain the caller's responsibility.

While holding the same journal lock used for delivery, reconciliation:

1. Requires a marked attempted record and verifies its preserved raw digest.
2. Lists selectable folders, including folders a user may have moved mail into.
3. Uses read-only EXAMINE, UID SEARCH and bounded BODY.PEEK fetches, without
   changing flags, moving/deleting mail or invoking SMTP/LMTP.
4. Requires exactly one matching marker header and an exact original-MIME suffix
   following that marker. Additional server delivery trace headers are allowed.
5. Commits the observed folder, UIDVALIDITY and UID evidence together with the
   transition from attempted to delivered.

An absent or deleted copy never proves that delivery failed: it stays uncertain
and resend remains blocked. Duplicates, altered originals, unsupported folder
responses, failed queries and missing UIDVALIDITY also leave state unchanged.
At most 100 LIST rows and 20 matching candidate messages are examined. Literal
LIST mailbox names are not supported by this pilot and require manual review.

Saved UID evidence is a point-in-time location, not a permanent API message ID.
Future moves or mailbox recreation can invalidate it. Searching during concurrent
mailbox changes can require another reconciliation attempt; this does not provide
a transactional snapshot of all folders or general exactly-once delivery.

## Verified behavior

```sh
make test
make test-dovecot-pilot
```

Eight new portable tests verify recovery in a moved/quoted-name folder, absence,
duplicates, wrong MIME or repeated marker, query errors, account mismatch, legacy
unmarked attempts and unsupported UID/list evidence. Existing delivery tests also
cover rejection of a sender-supplied reserved marker and original-byte retention.

The real disposable Dovecot test delivers synthetic HTML and two attachments,
then simulates losing confirmation after successful mailbox acceptance. It moves
that message into Projects, reconciles it over verified TLS, and retries without
opening another LMTP connection. IMAP still sees one copy of each source, and the
recovered message remains unread. Existing account isolation, authentication,
folder and MIME checks still pass.

No production account, real message, root SMTP configuration, public listener or
paid service is changed by this test. The source journal and mailbox still need
restore/migration planning, quotas and an operator workflow. The next integration
step is an account-scoped adapter for C API access to the same authoritative
mailboxes, using fresh location checks rather than treating saved UIDs as stable.
