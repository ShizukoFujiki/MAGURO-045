# Canonical polling dispatcher

`scripts/canonical_poll.py` supplies an injected `poll_once` function. It has no
CLI, service unit, timer, production credentials or enabled cutover. The active
legacy mailbox/login behavior is unchanged.
The separate [reviewed one-shot launcher](CANONICAL_LAUNCH_REHEARSAL.md) now
provides local configuration checks, default dry-run and explicit reviewed apply.
It installs no service or timer and has no active production configuration.

## Selection and handoff

Callers supply an explicit canonical account set, consistent private spool,
ownership checkpoint, journal, gateway policy/cutoff and configured LMTP/TLS IMAP
factories. Spool, journal and ownership paths must be disjoint. Every selected
account must be canonical-owned at preflight; actual delivery/acknowledgment still
reacquires the ownership gate and rechecks the account. Selection never follows
the visible To header or accepts connection settings from message content.

The archive collector filters by gateway list envelope metadata before fetching
unselected accounts' originals. Fresh gateway metadata and raw bytes are compared
again before screening and inside the canonical coordinator. Listing selection is
not authentication or delivery authorization. Gateway eventual listing changes
may be noticed on a subsequent pass; no instant arrival guarantee is made.

The dispatcher shares the existing spool `.poll.lock` with the legacy poller and
manual review. A concurrent operation is refused rather than interleaved. Deployment
must still configure every participating process with the same ownership root;
unguarded administrative/old processes remain outside this guarantee.

## Dry run and delivery

Dry run is the default. It can fetch private originals and write local screening
decisions/caches, but never opens delivery/IMAP factories, creates delivery journal
attempts or writes upstream acknowledgments. Explicit `dry_run=False` is required
to invoke the previously tested canonical handoff. This is only enabled in the
generated Dovecot pilot at present.

The opt-in collector understands both receipt versions. Legacy v1 history is
counted separately and is never automatically redelivered or reinterpreted as
canonical proof. A remote v2 receipt can trigger recovery of a missing local
original for fresh mailbox/journal verification; it does not authorize resending
when the matching journal is absent. Historical receipt-to-migration assignment
and consistent cutover still need a reviewed deployment plan.

Canonical screening supports explicit sender policies. `authenticated` requires
trusted gateway trace, aligned DKIM, SPF/DMARC, cutoff and MIME/source checks;
`cloudflare` trusts originals from the authenticated private KV archive and
enforces envelope, cutoff, recipient and MIME/source checks without requiring
SPF/DKIM/DMARC result headers. Neither policy uses `X-CF-SpamH-Score` as a
delivery gate. Both accept full MIME rather than legacy one-attachment/body
extraction. A failed delivery/verification saves the fixed
`canonical-delivery-needs-review` reason when its source digest is known. No private
exception text/body is logged into the reason. The status report recognizes the
canonical decision separately from legacy decisions and receipts.

## Caching and outcomes

An unchanged local canonical receipt is schema/account/source-hash checked and
reported as `recorded`, without a new remote value lookup, IMAP read or delivery.
This is recorded evidence, not proof of current mailbox visibility or current
upstream receipt existence. Explicit `refresh=True` rechecks journal/mailbox and
upstream evidence. Restore/cutover acceptance must use fresh verification; cached
records cannot certify a restore. Conflicting backend receipts require review.

Held-only caches bind raw digest, list metadata, configured policy/accounts,
ownership generation and implementation fingerprints. They expire under the
existing one-hour cache rule and never authorize delivery. Eligible work is
screened again against fresh evidence by the coordinator. Policy/list/source
changes, expiration or explicit refresh prevent stale hold reuse.

Counters distinguish recorded evidence, legacy history, eligible work, held work,
cached holds and errors. `delivered` means canonical work confirmed without a prior
upstream receipt; `verified` means revalidated work with one already present.
Neither counter is a count of transport attempts: a previously accepted journal
entry may complete acknowledgment without another LMTP send.

## Budgets and outstanding operations work

Enumeration is bounded to 20 pages, 10,000 entries and 8 MiB of serialized list
data; repeating cursors/invalid row shapes are refused. Collector value reads and
local original reads have separate 512 MiB budgets. The existing new-download
limit defaults to 100 per pass and can be set within its existing range. New or
unrecorded work is considered ahead of recorded/historical local receipts. Originals
and acknowledgments remain retained; no upstream mail is deleted.

Budget exhaustion can stop a pass, including after earlier records completed.
Durable receipts/journal prevent blindly repeating those deliveries. Large-backlog
fairness, progress continuation, whole-pass deadlines, storage quotas, provider
API costs and arrival-lag monitoring still require load testing and operational
decisions before public use. There is no new scheduler and no increase to live
polling frequency. Performance/cost of a fresh verification pass differs from
recorded-evidence reporting and must be measured with real usage.

## Validation

Nine synthetic dispatcher tests verify default dry-run behavior, account selection,
paused-owner refusal before remote fetch, unchanged recorded passes requiring only
one list request, explicit refresh without resend, lost-acknowledgment recovery,
v1 historical exclusion, held-cache safety, changed source detection and repeating
cursor refusal. The existing legacy polling/cache tests continue to pass.

`make test-canonical-ingress-pilot` now runs this dispatcher with generated gateway
assertions and an in-memory KV service but actual disposable Dovecot LMTP and
certificate-verified IMAP. It confirms screenshot-only/two-attachment preservation,
lost-response recovery, private v2 local receipts, account isolation, unread state
and exactly one LMTP delivery/receipt write across repeated passes. The full
`make test` suite also passed. No real message, gateway account or production
mailbox was used.

The reviewed launcher and generated paused restore/rollback rehearsal are now
implemented separately. Next: historical source assignment, remaining writer
controls, post-checkpoint arrival recovery and production deployment review, then
production
credentials/TLS and actual Apple Mail/Outlook acceptance.

The [post-checkpoint rehearsal](POST_CHECKPOINT_RECOVERY.md) now proves a controlled
older-versus-newer paired restore case with read-only per-receipt evidence. It does
not replace a full production source inventory or establish recovery without the
necessary retained newer backup.
