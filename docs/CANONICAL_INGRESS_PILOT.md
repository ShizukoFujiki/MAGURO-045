# Canonical ingress ownership and acknowledgment pilot

Implemented as synthetic-wired building blocks; not production polling or a
cutover command. No active account ownership or Cloudflare receipt changed.

## Cooperating writer gate

`mailbox_ingress_owner` maintains a private JSON checkpoint under a pre-created
owned 0700 directory, with a private regular lock file and a nonblocking exclusive
flock held throughout delivery AND acknowledgment. The initial account set is
explicit (maximum 100) and defaults to legacy ownership. Missing/invalid/private
file evidence, wrong account/owner, busy writer and stale generations fail closed.
Writes use fsynced temporary files, atomic replacement and directory fsync.

The allowed state transitions are legacy -> paused -> canonical and canonical ->
paused -> legacy. Entering an active state requires a reviewed checkpoint digest;
this is an administrator assertion, not verification of a backup or reconciliation.
Generation comparison prevents stale transitions. There is no expiring lease that
could hand ownership to another importer while a slow delivery is in progress.
A busy gate defers work; the current implementation serializes all configured
accounts and is not designed for distributed/high-throughput ingestion.

Only participating writers are excluded. The development legacy poller and manual
review importer now honor an optional absolute `ingress_ownership` configuration
path. When set, they hold the legacy writer gate around import AND acknowledgment,
including local/upstream receipt-recovery writes. Busy, paused, canonical or unknown
account ownership blocks those writes. Without the option, legacy behavior is
preserved. Cached report-only status does not itself import or acknowledge mail.
The running deployed copies have not changed. Direct administrative import/ack
commands and older processes remain outside this guard unless integrated or
disabled for the handoff. Stop/restart reviewed participants and check them during deployment.
An old unguarded process, another host, a different ownership directory or an
independent direct LMTP writer is outside the guarantee. No claim of a completed
live single-writer handoff is made.

## Proposed canonical flow

`mailbox_canonical_ingress.receive` requires an explicit owned recipient, archive
key and original bytes plus injected archive, screening, LMTP and account-bound
verified-TLS IMAP adapters. The only configured caller is the disposable pilot.

1. Acquire canonical ownership for the exact account.
2. Compare local/upstream originals and verify exact archived envelope recipient.
3. Run screening. A non-eligible outcome holds before delivery or acknowledgment.
4. Refuse incompatible existing upstream receipts or absent matching journals.
5. Deliver original MIME through the durable LMTP journal using source identity
   `archive-sha256:<raw digest>` plus exact recipient.
6. Require delivered journal state, exact sender/digest/raw bytes, stable delivery
   marker and LMTP method, then freshly locate exactly one stored original through
   read-only IMAP. Cached journal success alone cannot acknowledge missing mail.
7. Recompare upstream bytes and envelope metadata after mailbox verification.
8. Refuse a conflicting receipt; otherwise write the proposed immutable receipt.

Lost delivery acceptance remains attempted/uncertain and requires explicit
reconciliation. A lost upstream acknowledgment response is recoverable by repeating
all checks, without another delivery or blindly overwriting an existing receipt.
Receipt evidence does not authorize resending after missing/corrupt journal state.
Raw-digest per-recipient deduplication is an explicit policy requiring review for
real ingress. Historical replay and local exports retain their separate planners.

## Receipt contract under review

Version 2 identifies backend `dovecot`, state `mailbox-verified`, exact archive
key, raw source_key, recipient, source_id and delivery_id. It intentionally contains
no legacy C message_id and no unstable IMAP UID/folder. Fresh proof may locate a
message after a folder move without changing the receipt identity.

This v2 contract is NOT accepted by the current deployed v1 readers. Development
`fetch_inbound.decode_receipt/read_receipt` now validates backend-specific evidence:
legacy is the default and accepts only v1; canonical requires an explicit account
set and accepts only v2; an explicit either mode can inspect both. Duplicate JSON
properties, boolean versions, extra v2 fields, mismatched source IDs and unknown
accounts are refused. A v1 receipt is never repurposed as canonical proof.

`canonical_archive.CanonicalArchive` now adapts the existing archive client methods
to the coordinator. It reads the existing processed-key namespace with explicit
v2 validation, protects prior receipts against conflicting writes, checks source
bytes/envelope and saves private fsynced `.canonical-ack.json` local evidence after
upstream confirmation. A retry after remote success/local-save loss reconstructs
that evidence only after fresh canonical journal/IMAP checks. No legacy `.ack.json`
is manufactured. The read-only status report labels it canonical-receipt-recorded;
it does not claim fresh mailbox visibility from a saved sidecar. Both backend
receipts present together require review. Legacy inventory recognizes the sidecar
but excludes it for separate backend review rather than treating it as C-store proof.

The protocol pilot uses this real adapter against an in-memory upstream service,
including a lost write response and recovery of the local receipt. No production
canonical configuration or dispatcher CLI is enabled. Historical/v1 coexistence
still requires explicit migration/reconciliation and source assignment. Deployment
must configure every participating writer with the same checkpoint, verify active
account lists and define rollback before any real v2 writes. Never point this
prototype at the existing live configuration as an unreviewed cutover.

The canonical dispatcher has explicit `authenticated`, `allowlist`, and
`cloudflare` sender policies. `authenticated` requires the trusted gateway
trace and sender authentication checks described below. `cloudflare` preserves
the deployed policy for originals fetched from the authenticated private KV
archive and checks envelope, cutoff, recipient, and MIME validity; it does not
require SPF/DKIM/DMARC result headers. This policy is not a spam verdict, and
`X-CF-SpamH-Score` is not used as a delivery gate. The pilot still uses a
synthetic upstream; only the configured private archive adapter is trusted.
Uploaded `.eml` files cannot supply their own trusted archive metadata.

`screen(..., canonical_accounts={...})` opts into full-MIME screening, validates
the exact envelope recipient, enforces the proposed 25 MiB original limit and
canonical SMTP bytes/reserved-header checks, and skips legacy body/one-attachment
extraction. The `authenticated` policy requires gateway trace, unique
authentication result, aligned passing DKIM, SPF/DMARC, historical cutoff and
MIME defect checks. The `cloudflare` policy uses the private archive trust
boundary and still enforces cutoff, recipient and MIME checks. One supported
attachment is accepted under both policies. Default legacy polling
does not pass the option and still uses the existing 16 MiB decoded importer.
The common poller also accepts empty-text and screenshot-only messages for its
legacy one-attachment importer.
The existing authenticated policy still requires a nonempty supported envelope
sender and its current alignment rules. Null-sender delivery-status mail and
legitimate forwarding cases need explicit policy review before public service;
full-MIME support does not imply all standards-valid messages are accepted.

The multiple-DKIM fix from PR #18 is integrated here: independent signatures are
evaluated without combining unrelated identity evidence. At least one passing
aligned signature is required and ambiguous/conflicting identities fail closed.

## Validation

`python3 tests/mailbox_canonical_ingress.py`: 12 synthetic tests cover cooperating
lock exclusion, paused checkpoints, stale generations, rollback assertions,
private/symlinked state, screening and source/recipient mismatch, failed mailbox
proof, conflicting receipts, changed upstream metadata and lost delivery/ack replies.

`make test-canonical-ingress-pilot` additionally uses real disposable Dovecot LMTP
and certificate-verified TLS IMAP. A generated two-attachment email without a text
body is preserved byte-for-byte, remains unread, stays isolated by account, and is
verified before proposed acknowledgment. Simulated lost acknowledgment response
requires exactly one LMTP attempt and one receipt write across repeated processing.
The upstream component remains simulated; no Internet email is sent or released.
Eight canonical policy tests additionally cover parser separation, legacy limits,
individual authentication failures, gateway ambiguity, spam, account ownership,
source format, size, MIME defects and retained allowlist attachment review.

Eight receipt codec/adapter tests additionally cover backend separation, strict
schema/duplicate properties, remote/local conflicts, exact original matching,
lost-response local recovery and private receipt files. Poll/review tests verify
paused-account refusal and lock exclusion across both delivery and acknowledgment.

The [canonical polling dispatcher](CANONICAL_POLLING.md) now exercises this
coordinator in the disposable pilot, with default dry-run, explicit account
selection, versioned receipt recovery and bounded enumeration. It has no enabled
production launcher. The full `make test` suite is also required. The next stage is
reviewed configuration/launch, historical/v1 source assignment, remaining
administrative writer controls and cutover/restore rehearsal. Public
TLS, individual credentials, cloud deployment and actual phone acceptance remain
separate requirements.
