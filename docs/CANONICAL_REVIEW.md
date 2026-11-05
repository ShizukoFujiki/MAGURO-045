# Canonical ingress integration review

This draft builds on the migration integration in PR #22 and carries the hold
reporting work from PR #23, plus the multiple-DKIM source/test correction from
PR #18. Coordinate overlapping reviews; it is not a deployment or a request to
merge older snapshots over the integrated implementation.

## Review outcomes

| Area | Implemented evidence | Still required for production |
| --- | --- | --- |
| Complete incoming MIME | Gateway screening separated from legacy extraction; screenshot-only/two-attachment mail through actual disposable LMTP/IMAP | Real account/source assignment and service rollout |
| Writer ownership | Explicit legacy/paused/canonical state, generation checks, guarded poll/review paths | All writers, clients and administrative paths controlled during maintenance |
| Delivery acknowledgment | Fresh journal and exact IMAP proof, backend-specific v1/v2 receipts, private local receipt recovery | Real gateway deployment and historical/v1 reconciliation |
| Polling | Explicit accounts, default dry-run, bounded enumeration/reads, held cache, recorded versus freshly verified outcomes | Load, latency, quotas, deadlines and API-cost acceptance |
| Operator launch | Private config/credentials, loopback backends, verified TLS, explicit reviewed apply | Service installation, operational monitoring, production credential lifecycle |
| Restore | Paired stopped-service mailbox/journal/spool restore, paused ownership, forward-only generations | Independently stored backups, real retention/recovery objectives, active-client correctness |
| Later arrivals | Missing post-checkpoint evidence blocks resend; newer paired checkpoint recovers both generated messages | Recovery when the necessary newer evidence is absent; complete source inventory |
| Header/source access | Password-based read-only IMAP inspection; private downloads and UIDVALIDITY checks | Public mailbox provisioning, Apple Mail/Outlook acceptance and ordinary-user interface |

All real protocol acceptance uses generated accounts/messages and disposable
Dovecot. Upstream KV/authentication assertions are simulated. Current production
mailboxes, listeners, credentials, DNS, ownership and polling configuration were
not changed. No standard-client login is issued by merging this code.

## Review checkout and tests

Use a separate checkout/worktree, not the live Mailbridge directory. From an
existing authorized repository clone:

```sh
git fetch https://github.com/ShizukoFujiki/MAGURO-045.git maildev/canonical-ingress-review
git worktree add --detach ../mailbridge-ingress-review FETCH_HEAD
cd ../mailbridge-ingress-review
make test
make test-canonical-ingress-pilot
```

The full suite needs the repository's normal compiler/Python dependencies and
local test sockets. The Dovecot pilot additionally needs the installed compatible
Dovecot packages, OpenSSL, bubblewrap and working user namespaces documented in
DOVECOT_PILOT.md. It starts/stops only its disposable processes. Do not substitute
real configuration, gateway credentials or mailbox backups into these fixtures.
No sudo service changes or public listener setup are part of these commands.

Review commands are repeatable tests, not migration approval. The existing logs
and commits record prior passing full-suite/protocol runs; tree equality is checked
when publishing. Additional reruns are warranted after code changes or failures.

## Suggested source reading order

1. `mailbox_ingress_owner.py`: scope of cooperating locks, ownership transitions,
   checkpoint assertions and paused restore semantics.
2. `poll_inbound.py`, `fetch_inbound.py`, `review_inbound.py`: retained gateway
   checks, legacy defaults, optional ownership integration and version separation.
3. `mailbox_canonical_ingress.py` and `canonical_archive.py`: journal/IMAP proof,
   upstream rechecks, conflicts and lost-response receipt recovery.
4. `canonical_poll.py` and `canonical_launch.py`: account selection, cache/refresh
   meanings, budgets, private settings and review binding.
5. `mailbox_restore_evidence.py`, `mailbox_ingress_pilot.py` and the fixed-path
   restore callback in `dovecot_pilot.py`: old/new checkpoint evidence and exactly
   two original deliveries for two distinct generated messages across repeated passes.
6. `clients/inspect_mail.py`: mailbox-password access without API tokens, mandatory
   TLS, read-only PEEK, stable folder identity and bounded private source downloads.

Detailed contracts/limitations are in CANONICAL_INGRESS_PILOT.md,
CANONICAL_POLLING.md, CANONICAL_LAUNCH_REHEARSAL.md,
POST_CHECKPOINT_RECOVERY.md and PASSWORD_MAIL_INSPECTION.md.

## Next integration gate

Before any live pilot, reconcile the active recipient configuration from PR #17,
confirm trusted gateway source and v1 historical assignment, finish remaining
writer/maintenance controls and verify real backup coverage. Then prepare a
reviewed single-account deployment with public TLS, individual credentials,
SMTP submission and measured arrival latency. Actual iPhone/Outlook acceptance
is a separate completion gate; these synthetic tests do not claim it is done.
