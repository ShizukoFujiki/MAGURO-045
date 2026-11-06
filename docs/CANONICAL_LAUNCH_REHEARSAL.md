# Reviewed canonical launch and paused restore rehearsal

This is operator tooling and a generated-data rehearsal, not a production install,
public mailbox login or authority to move existing accounts. No timer/service is
enabled and no real configuration or passwords are supplied by the example.

## Configuration and one-shot command

`scripts/canonical_launch.py` validates the strict version-1 schema shown in
`deploy/canonical.example.json`. The sample intentionally contains invalid archive
IDs/cutoff placeholders so it cannot run unchanged. Proposed hostname/ports require
separate provisioning; the example is not evidence they exist.

Configuration, credential files and a private-pilot CA must be private regular
files in owned private directories. Paths must be absolute. Spool, ownership and
journal are disjoint; ownership and spool must already exist, and a new journal's
parent must be private. Accounts are explicit and unique. Credentials are single
nonempty ASCII lines read from private files, not arguments, environment variables
or source control. These are operator-held backend credentials; a customer should
use their normal mail-app account setup rather than this launcher.

Backend LMTP and IMAP connections are restricted to 127.0.0.1. IMAP uses a separate
certificate hostname with mandatory certificate/hostname validation. `ca_file: null`
uses system trust; a private CA is loaded from captured reviewed bytes. There is
no insecure TLS switch. Authentication is account-bound, and no target connection
settings come from email content. TCP LMTP is supported here; production Unix-socket
deployment/service permissions are still a separate administrator decision.

```sh
python3 scripts/canonical_launch.py --config /absolute/private/canonical.json --check-config
```

This checks local files/TLS configuration and prints the account count plus a
review_sha256, without remote connections or testing credentials. It may create
the private ownership lock file; it never changes account ownership. The digest
binds configuration, captured credential/CA hashes, ownership state and relevant
implementation files. It is a review fence, not mailbox authentication or proof
that credentials, backing services or backups work. Do not publish private config
or use a digest as a substitute for review.

```sh
python3 scripts/canonical_launch.py --config /absolute/private/canonical.json
```

Default execution is a dispatcher dry-run: it may fetch and save private originals
and local screening decisions, but never sends LMTP or acknowledges upstream.
Selected accounts must already be canonical-owned even for this dry-run; use the
local --check-config stage while accounts are paused. It is not a no-I/O command.

```sh
python3 scripts/canonical_launch.py --config /absolute/private/canonical.json --apply --review-sha256 REVIEWED_64_HEX_DIGEST
```

Apply requires the exact reviewed digest, and the dispatcher checks the captured
ownership fingerprint again before fetching. Changed configuration/credentials/
ownership/code require a new check/review. Configuration or network errors emit a
fixed message, not credential-bearing exception text. The command returns nonzero
for errors; --refresh forces fresh recorded-receipt verification. No one-shot
command changes legacy/canonical ownership or resolves migration exclusions.

## Paired restore coordination

`mailbox_ingress_owner.restore_paused` requires both saved and current ownership
account sets fully paused and the expected current generation. It runs a supplied
paired-data restoration callback under the ownership gate, then writes a new fully
paused generation. It never restores an older generation number or replaces the
ownership lock inode. Failed restoration leaves ownership paused and does not
authorize replay. Resuming still requires a reviewed checkpoint assertion.

The callback and checkpoint digests remain administrator assertions, not proofs
of a complete backup or restored data. They must be followed by fresh mailbox/
journal/raw-source verification. This function does not implement a production
backup format, snapshot tool, automatic data restore or rollback CLI.

## Disposable Dovecot evidence

`make test-canonical-ingress-pilot` now also exercises the reviewed launcher:

- Generated private backend credentials/configuration and trusted test CA are loaded;
  the real launcher creates the certificate-verified IMAP connection.
- Generated upstream KV/gateway assertions feed actual LMTP and IMAP. Lost upstream
  acknowledgment recovery makes exactly one delivery and one receipt write.
- Both fixture participants are paused. With the spool lock and ownership gate held
  and Dovecot stopped, mail storage, journal and spool/receipts are copied together.
- A stored message is deleted and its journal deliberately made uncertain. Fresh
  polling refuses those mismatches without resending.
- A paired stopped-service restore preserves the ownership/poll lock inodes and
  leaves all accounts paused with a strictly newer generation. Stale resume attempts
  are refused. Fresh verification after reviewed resume finds the restored message.
- Returning the fixture account to legacy ownership blocks the canonical poller.
  This proves writer exclusion, NOT a complete usable reverse migration: mail
  received only in canonical storage still needs explicit reverse reconciliation
  before a legacy client could be promised a complete mailbox.

The [post-checkpoint recovery extension](POST_CHECKPOINT_RECOVERY.md) now adds a
second arrival and newer paired checkpoint. It verifies that an older restore
blocks the later acknowledged source rather than resending, then verifies recovery
from the newer paired evidence with two deliveries total for two distinct messages.

The restore helper only accepts fixed generated paths under the disposable pilot
directory. The upstream component is simulated and not restored. This is not proof
of Cloudflare consistency, image-backup durability, post-checkpoint arrival recovery,
general recovery without newer paired evidence, power-loss atomicity or active-client restore correctness. Production maintenance
must quiesce every writer, including submission/direct delivery, admin tools and
IMAP clients; the ingress gate alone cannot freeze them.

Six focused launch/restore tests cover private/schema validation, no-network checks,
credential-sensitive review binding, explicit apply, stale ownership, generation
monotonicity, lock inode preservation and failed-restore pause state. Full regression
and real disposable protocol tests are required alongside these checks.

Remaining production gates: real backup/retention evidence, historical v1 assignment,
post-checkpoint arrival handling, remaining writer controls, resource/deadline/latency
limits, reviewed service installation and public TLS/credential provisioning. Actual
Apple Mail/Outlook phone acceptance is still pending.
