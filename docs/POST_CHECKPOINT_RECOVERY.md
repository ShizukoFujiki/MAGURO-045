# Post-checkpoint canonical mail recovery rehearsal

An older server image can predate emails already accepted and acknowledged by
the gateway. Restoring it does not establish those later emails never arrived.
The upstream receipt and raw archive can survive while the restored mailbox and
journal no longer contain the delivery. Automatically resending based only on
that absence is not authorized by the current coordinator.

## Read-only evidence

`mailbox_restore_evidence.inspect` examines one validated canonical v2 receipt,
exact trusted archive bytes/envelope and an explicit configured account set. It
opens the private journal read-only, bounds blob reads by the expected message
size, compares the source/recipient, sender, digest, raw bytes, marker, state and
delivery method, and optionally searches account-bound verified-TLS IMAP for exact
MIME plus marker.

Journal evidence is reported as matched, missing, uncertain, conflicting or
unreadable; mailbox evidence as matched, missing, not checked or unavailable/
ambiguous. The verdict is verified only when both match. Every result explicitly
sets delivery_authorized to false. No mailbox, acknowledgment, journal state or
ownership is changed, even if a mailbox copy exists without journal evidence.
Private body bytes and server exception strings are not returned in the report.

This is per-receipt point-in-time evidence, not a complete backup inventory,
authentication of an arbitrary uploaded email, a coherent live snapshot or
permission to resume delivery. Callers must obtain originals/envelopes/receipts
from the trusted archive and supply the correct account-bound connection. The
helper has no real-archive CLI or automatic repair/replay mode.

## Generated Dovecot scenario

`make test-canonical-ingress-pilot` now exercises two distinct arrivals and two
paired stopped-service checkpoints:

1. Message A is delivered and its lost acknowledgment response recovered. A first
   checkpoint captures mailbox, journal and local spool/receipts with all ingress
   participants paused.
2. After the existing missing-message/uncertain-journal restore checks, message B
   arrives later and is delivered/acknowledged. A newer paired checkpoint retains
   both A and B. The upstream archive/receipts remain independent of these backups.
3. Restoring the first checkpoint removes B from the mailbox/journal/local receipt
   set while its upstream acknowledgment remains. The evidence checker reports
   both journal and mailbox evidence missing for B. Fresh canonical polling flags
   it for review and opens no additional LMTP attempt or acknowledgment write.
4. With all participants paused again, the newer paired checkpoint is restored.
   Both messages verify against journal and mailbox evidence before/after reviewed
   resume. Ownership generations continue forward, and the lock inode is retained.
5. Exactly two original LMTP deliveries and two upstream receipt writes occur for
   the two distinct messages across all lost-response, old-restore and new-restore
   passes. No extra delivery is used to hide the missing evidence.

The newer checkpoint is deliberately available in this test. It is not synthesized
from raw archive bytes. If only an older image survives, these tests do not prove
automatic recovery of every later email. Preserve all available mailbox/journal
copies, upstream originals/receipts and post-checkpoint records; keep writers
paused and perform an explicit reviewed recovery procedure. Raw archive retention
is valuable evidence but is not itself a complete mailbox backup.

## Validation and production gaps

Seven fixture tests cover exact read-only proof, missing post-checkpoint evidence,
existing mailbox copy without journal, uncertainty without promotion, conflicting/
public journal files, wrong source/account refusal and hidden server errors.
The full regression suite and actual disposable Dovecot scenario are also required.
Upstream KV/authentication assertions remain simulated; no real email is involved.

Remaining work includes a complete source inventory with exclusions, independently
stored consistent backups and measured retention/recovery objectives, all-writer
maintenance controls, current-arrival capture and reviewed reverse recovery. These
tests do not establish power-loss durability, Cloudflare consistency, active phone
client synchronization/UID handling after restore, or public-service readiness.
No production restore or automatic replay is enabled by this implementation.
