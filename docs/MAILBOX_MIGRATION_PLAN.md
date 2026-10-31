# Shared mailbox migration plan

Design only: no migration command or live switch is implemented by this plan.
The currently running service remains authoritative until a separately reviewed
cutover. The isolated C API pilot is not yet suitable for an existing mailbox.

## What the source code establishes

The legacy C store writes each message as a directory containing `metadata`,
`body` and optionally `attachment`. Metadata includes sender, recipient,
percent-encoded subject, creation time, reply reference, filename and, for
imports that supply it, the SHA-256 `source_key`. This is a decoded application
representation, not a retained copy of the full original SMTP MIME message.

The inbound spool retains `.eml` originals, archive metadata, screening decisions
and acknowledgment receipts. A receipt associates a raw SHA-256 digest with a
legacy message ID and recipient. poll_inbound.py verifies remote archive bytes,
screening and stored import before acknowledging eligible mail. Held messages
are a separate review queue; neither an old cache entry nor this migration plan
authorizes releasing them.

The delivery journal binds a stable source ID and exact recipient to sender,
original bytes, digest and attempt state. Its generated delivery marker permits
read-only IMAP recovery without resending. The pilot API lists only such marked
records and pages them within record-count and byte budgets. General existing-mail
discovery and a reviewed consistent enumeration strategy are prerequisites for a real
mailbox cutover, not post-cutover conveniences.

## First implementation: offline inventory, no delivery

The initial [offline inventory tool](MAILBOX_INVENTORY.md) now implements this
stage against synthetic fixtures; no real backup run is claimed. Run it only
against a consistent private backup of the legacy
store and archive spool. It must open no SMTP, LMTP, IMAP or Cloudflare connection
and must not update acknowledgments, screening caches or delivery journals.
Its private output should identify records by legacy ID and digest; avoid
subjects, bodies, passwords and attachment contents in logs or public reports.

The [offline candidate manifest](MAILBOX_MIGRATION_MANIFEST.md) adds explicit
account mapping, snapshot binding, stable per-recipient identities and exclusion
accounting. It verifies saved candidates against private backups but never
authorizes or performs delivery. A consistent real backup review and the live
handoff below remain required.

Classify every record, with separate counts and explicit reasons:

| Class | Required handling |
| --- | --- |
| Archive-backed import | Match receipt, raw digest, recipient and legacy ID; check stored representation against the archive using existing import rules |
| Legacy import without a source key | Require independently verified archive/receipt correspondence; never infer identity from subject or timestamp alone |
| Local composition or reply | Preserve available body, metadata and attachment; any generated MIME is a new export representation, not the original SMTP bytes |
| Held/unacknowledged archive | Keep outside the delivery manifest pending the existing screening/review policy |
| Missing, conflicting or corrupt evidence | Quarantine for operator review; never silently omit or guess |

Validate file types, ownership, permissions, size limits and symlinks before
reading. Detect duplicate receipts, multiple archive candidates, inconsistent
recipient mappings, attachment loss and dangling reply references. Preserve
per-recipient identity: the existing raw digest alone must not collapse distinct
deliveries. Record ambiguous duplicate originals for review rather than choosing
new source IDs to bypass an existing attempted delivery.

An inventory is not approval to import. Its acceptance condition is that every
input is accounted for and all unresolved classes are explicitly excluded from
the proposed delivery manifest. Inventory fixtures must cover duplicates,
missing originals, stale receipts, corruption, local replies and held mail.

## Disposable rehearsal

The [synthetic rehearsal](MAILBOX_MIGRATION_REHEARSAL.md) now exercises inventory
exclusions, original-MIME replay to disposable accounts, retry/reconciliation,
and stopped-service paired restore with mismatch refusal. It consumes a saved
candidate from the offline manifest builder, recomputing and verifying its
evidence before replay and checking the loaded originals against the exact
generated fixture. It accepts no real
backup inputs. Historical dates, local-message exports, production restore and
the live ingress handoff below remain outstanding.

After inventory implementation and review:

1. Use synthetic fixtures and disposable accounts first. Keep account aliases
   and canonical recipients explicit; never derive ownership from visible To.
2. Deliver only the reviewed manifest using stable source/recipient identities
   and the durable adapter. Preserve original MIME when it exists. Bind locally
   composed exports to a documented version and digest before their first send.
3. Repeat the same manifest: confirmed entries must open no new LMTP delivery.
   Interrupt delivery after acceptance and recover by exact IMAP evidence.
   Missing, changed or duplicate evidence must leave the outcome uncertain.
4. Compare manifest counts and hashes against actual IMAP messages. Verify HTML,
   every attachment, account isolation, folder moves, deletion and unread state.
   Define intended historical timestamps and folder placement before importing;
   current LMTP delivery alone does not preserve original IMAP INTERNALDATE.
5. Rehearse restore of both mail storage and journal to the same checkpoint.
   Reconcile mailbox/journal differences before any resumed sending. Restoring
   one component alone is not proof that retry is safe.

Do not use local real-mail archives in an exported test fixture or a public PR.

## Live ingress handoff requirements

The new raw-mail delivery path must retain authentication/screening and remote
archive verification. A durable journal receipt plus verified mailbox evidence
must replace the legacy-C-store proof before any new acknowledgment is written.
Existing acknowledgment semantics cannot simply be reused with an IMAP ID.
The capture-and-discard submission filter must not be mistaken for a working
SMTP-to-mailbox delivery path.

Before a separately approved cutover, implement a durable handoff checkpoint
for a defined account set and prove the old and new importers cannot both own a
source/recipient pair. Pause the legacy importer only during that controlled
handoff; retain upstream pending mail and original archives for replay. Define
how processed historical receipts, held messages and post-checkpoint arrivals
are assigned. Restore polling only after the chosen owner and acknowledgment
contract are verified. This must not increase Cloudflare polling frequency.

## Administrator preparation and rollback

No root action is requested for this design. A later deployment handoff must
name the reviewed commit, account set, exact paths and units, required packages,
service identities, socket permissions, credential handling and TLS renewal.
It must include exact commands and acceptance checks after a disposable rehearsal.
Public listeners, DNS and billing require separate scoped decisions.

Back up the legacy store, raw spool/receipts, new mailbox data, journal, private
configuration and ingress checkpoint consistently before switching ownership.
Test that restore works. Record all new arrivals during the migration window.
Rollback must first stop the new writer and reconcile its accepted deliveries;
do not blindly restart the old importer or replay all pending mail. Preserve the
new mailbox/journal and upstream archives for recovery instead of deleting them.
Keep read-only access to the legacy store until completeness and restore checks
are accepted. Never claim zero loss or duplicate-free rollback without evidence.

## Next review gate

Review the [historical date/INBOX placement pilot](HISTORICAL_MAIL_PLACEMENT.md)
before binding placement into a real migration manifest. It proposes gateway
receipt time rather than the visible Date header and refuses missing time
evidence. LMTP still does not preserve historical INTERNALDATE; the opt-in
APPEND pilot is isolated, not an approved live migration path.

Review the offline inventory and its unresolved classes first. In parallel planning, define
consistent enumeration, a whole-request deadline, credential lifecycle, quotas, stable
cross-client identity, ingress acknowledgment and restore behavior. None of
these requirements is satisfied merely by merging the read-only API pilot.


## Local composition export building block

The [reviewed local exporter](LOCAL_MESSAGE_EXPORT.md) now constructs a versioned,
deterministic MIME representation from explicitly reviewed legacy compositions
and replies. It preserves body/attachment bytes and unresolved reply IDs without
claiming original SMTP provenance or authorizing delivery. Snapshot-bound local
candidate selection, account/folder copies and disposable replay integration are
still required before this can migrate real mail.
