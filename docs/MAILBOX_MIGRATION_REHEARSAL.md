# Disposable mailbox migration rehearsal

This implements the first synthetic rehearsal in the
[migration plan](MAILBOX_MIGRATION_PLAN.md). It is a test harness, with no command
for importing real backups and no live ingress or account cutover.

From the reviewed checkout, with the existing Dovecot pilot dependencies:

```sh
make test-migration-rehearsal
```

This runs the existing Dovecot, verified TLS IMAP, durable delivery, C API and
terminal-client checks first. It then generates its own private synthetic legacy
store and archive spool beneath the pilot's temporary directory. It never reads
the running Mailbridge store, inbound configuration, credentials or real mail.
Only the disposable loopback Dovecot process is stopped/restarted for snapshots;
the live Dovecot, Postfix and Mailbridge services are not changed. No Internet
email is sent. The temporary process, data and credentials are cleaned up.

For extracted packages, use the existing pilot option:

```sh
make
python3 scripts/dovecot_pilot.py --migration-rehearsal --extracted-root /private/extracted-root
```

The module `scripts/mailbox_migration_rehearsal.py` is called by this harness;
it is not a general migration tool or a production checkpoint validator.

## What the rehearsal proves

The fixture contains two archive-backed imports, one held/unacknowledged archive,
one local/unlinked composition and one unresolved legacy record. Inventory must
account for all of them. Only the two exact generated verified records are
selected; the inventory continues to report `delivery_authorized: false`.
The fixture itself supplies synthetic replay authorization, not the inventory.

The rehearsal now uses the merged offline manifest builder rather than a separate
inventory-only selection format. It writes a mode-0600 candidate, reloads it and
recomputes its provenance/mapping against the synthetic backup before loading
original bytes. The loaded bytes are checked against the candidate and the exact
two-message fixture; another final backup fingerprint catches observed changes
during loading. Replays and restored checkpoints reverify that same saved
candidate. It always remains `delivery_authorized: false`: only this test's fixed
generated originals and disposable accounts are allowed by the harness.

Both imports share identical original bytes but have different explicit envelope
recipients. Static, test-only aliases map them to `pilot` and `other`. The visible
To header intentionally names neither owner. Source ID plus recipient remains the
delivery identity; the source digest alone must not collapse the two deliveries.
Each original includes Unicode, plain text, HTML and a binary attachment.
Source IDs use the manifest's `archive-sha256:<digest>` contract. The archived
envelope sender intentionally differs from the visible From address; the journal
and LMTP envelope must preserve the archived sender.

The rehearsal then checks:

- Original MIME is unchanged apart from normal delivery traces and the adapter's
  generated marker. Exact-byte IMAP evidence implies the HTML and attachment bytes
  are preserved; no HTML, link or attachment is opened.
- The second LMTP delivery loses its final reply after acceptance. Read-only IMAP
  reconciliation confirms the copy without another send.
- Replaying both confirmed records opens no LMTP connection. There are exactly
  two initial LMTP attempts, including the uncertain one; excluded records cause
  none. Each account cannot locate the other account's generated marker.
- Read-only verification and reconciliation leave both messages unread.
- With all sessions closed, the disposable Dovecot process stops cleanly. Its
  mailbox tree and the migration journal are copied to one checkpoint, then
  Dovecot restarts. Both are restored with the process stopped and verified again.
- A deleted mailbox copy alongside a delivered journal is rejected by the
  checkpoint gate. An attempted journal alongside accepted mailbox copies is
  likewise rejected. Neither mismatch authorizes resending.
- Synthetic backup input bytes and modes remain unchanged throughout.

The portable `make test` suite also checks offline inventory selection against
changed originals, ownership aliases, stable identities, held/unresolved evidence
and duplicate selections. It now exercises the saved candidate/recomputation
boundary and proves altered recipients, omitted exclusions and stale backups
open no delivery, IMAP or checkpoint connection, even when a tamperer replaces
the document's checksum. An authorization flag grants no permission. It also
checks incomplete, uncertain, corrupted and unmarked journal refusal before an
IMAP connection. Sockets are forbidden in those direct tests.

## Remaining live-migration work

Passing this rehearsal does not validate arbitrary real archives, mailbox
completeness, full restore after a crash, unexpected/unmarked mailbox discovery,
or historical dates and folder placement. LMTP assigns a fresh INTERNALDATE;
the original legacy creation time is not preserved as mailbox INTERNALDATE.
Local compositions/replies have no exact original SMTP representation and remain
excluded until a versioned export design is implemented. The legacy importer
still has its current MIME/attachment limits.

Before a live migration, review a consistent real backup inventory; define and
review a bounded manifest, recipient mapping and handling for every excluded
record; implement current archive verification and ingress acknowledgment against
the authoritative mailbox; and establish a single-writer cutover checkpoint.
Production backup/restore needs service supervision, consistent capture of all
writers, validated private inputs, durable snapshot publication and a recovery
procedure for one-sided or interrupted restore. The synthetic gate is not a
replacement for those mechanisms. Account provisioning, credential lifecycle,
renewing TLS, quotas, deadlines and real external client acceptance also remain.

The [migration plan](MAILBOX_MIGRATION_PLAN.md) remains the live-cutover gate.


## Combined historical-date rehearsal

Run `make test-dated-migration-rehearsal` in the integration branch containing
both migration rehearsal and historical placement pilots. This opt-in synthetic
mode verifies the saved non-authorizing manifest first, then derives proposed
INBOX placement from gateway `receivedAt` metadata bound by the same snapshot.
Missing or invalid receipt time aborts before delivery. It does not change the
manifest schema or turn a candidate into authorization.

Delivery uses journaled IMAP APPEND, verifies exact original MIME and historical
INTERNALDATE, recovers a lost final reply without resending, and checks the date
again after paired stopped-service mailbox/journal restore. Changed journal
method/date, absent messages and uncertain state block replay. Only the two
generated disposable fixture accounts are accepted; no real backup CLI exists.
The ordinary LMTP rehearsal and separate historical pilot remain available.
