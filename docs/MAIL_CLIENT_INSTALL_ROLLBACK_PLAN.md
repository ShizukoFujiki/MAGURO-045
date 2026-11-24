# Mail-client service installation and rollback plan

Status: planning only. No live service, package, firewall, router or DNS changes
are authorized by this document. An administrator must review the concrete
commands, paths and recovery procedure before any installation or cutover.

## Goal and present boundary

The goal is one user mailbox that works with ordinary IMAP/SMTP clients over
trusted TLS. The intended client endpoints are IMAPS on TCP 993 and SMTP
submission on TCP 587. The public hostname selected so far is
`postoffice.hymecymeyseh.fun`; confirm this with the owner before publishing it.

Auroraixion's November 14 email reports that the Linksys router has IPv6 set to
Automatic/Enabled but receives no IPv6 prefix and has no IPv6 port rules. The
router's IPv4 WAN address matched the current public IPv4 address; the ISP's
address stability is unknown. Single Port Forwarding is available, but there
are no 993/587 rules. Auroraixion's earlier read-only host and DNS checks found
no A/AAAA records for `postoffice.hymecymeyseh.fun` or
`mail.hymecymeyseh.fun`, Dovecot inactive, and no 993/587 listeners. The DNS
check used the system resolver, not an authoritative query. These are team
reported observations, not a fresh independent network audit. Public access
must stay closed until the gates below are verified.

An additional read-only host snapshot on November 23, 2026 found primary
Postfix active and system Dovecot inactive. `ss -lnt` showed no listener on
client ports 993 or 587. Separate tests were bound only to loopback: IMAPS
19993/19994, LMTP 2024/2025, and Mailbridge APIs 8787/8788/8789. The Claude
staging adapter on port 8790 was inactive and not listening at the time of the
check. This confirms local protocol experiments without establishing a
phone-reachable service; firewall, router, DNS and WAN state were not checked.

## Preferred rollout: side-by-side on the intended server

Run a new Mailbridge server instance on the same physical host, beside the
current service. Keep its checkout, token, config, mailbox data, Dovecot state,
Postfix queue and logs separate. Use a distinct loopback HTTP port for its C API
and loopback-only IMAP/SMTP staging ports selected after checking availability.
Keep the current Mailbridge API on `127.0.0.1:8787` and the primary Postfix
instance on its existing configuration and queue. Do not point the current
inbound importer or real user clients at the pilot.

First exercise the new instance with disposable accounts and synthetic mail.
Demonstrate incoming delivery, IMAP reading and flags, authenticated SMTP
submission, Sent behavior, attachment fidelity, account isolation, restart and
failure recovery. The pilot must use one canonical mailbox store for its own
IMAP and API operations. This verifies the new stack without moving or changing
current mail. Public client access still requires its own network/TLS approval.

Only after the pilot passes should a separately reviewed import copy the
existing store into the new instance. Reconcile counts, account ownership,
message content and attachments before directing one real mailbox to it. Keep
the original store intact and read-only through a one-mailbox cutover window so
rollback can direct the client back to the old service without deleting data.
The current local data directory is modest in size, but a content-aware import
and reconciliation is still required.

Same-host staging still needs administrator review: package installation or
service integration can affect the active Postfix/Dovecot configuration, and
the extra processes consume the same disk and memory. Postfix supports separate
instances with distinct configuration, queue and data directories, but shares
installed binaries and some system paths; the host package's service behavior
must be checked before creating one.

## Architecture constraints

- Preserve the current Postfix instance and its port 25 inbound/routing path.
  Never replace `/etc/postfix/main.cf` with `deploy/postfix-pilot/main.cf`.
- Test any SMTP listener as a separate Postfix instance with its own
  configuration, queue, data and log identity. Postfix documents secondary
  instances as separate configuration, queue and data directories; however,
  they share the installed Postfix binaries and some system paths. The
  administrator must verify the host package's instance support and service
  integration before using it.
- Keep the staging listener bound to loopback and a high port. Keep the staged
  DATA rejection guard until visible `From:` ownership enforcement and safe
  delivery to the authoritative mailbox store are implemented and accepted.
- Dovecot must expose the same canonical mailbox data used by Mailbridge. The
  current temporary Maildir pilot is disposable and is not the live mailbox
  backend. Do not create a second divergent mailbox view.
- Use an individual credential per mailbox; require TLS before SMTP AUTH; reject
  unauthenticated relay, invalid credentials, unknown senders and cross-account
  sender use. Validate the visible MIME `From:` separately from SMTP `MAIL FROM`.
- Do not expose ports publicly or publish DNS during staging. No shared
  passwords, private keys or recovery keys belong in this repository.

## Readiness matrix

This matrix reflects the November 11 team reports and November 12 read-only
checks, not a complete production audit.

| Area | Evidence so far | Remaining gate |
|---|---|---|
| IMAP | Disposable Dovecot pilot retrieved a synthetic message over encrypted IMAP; Dovecot auth checks distinguish disposable accounts. | Dovecot is currently inactive. Connect it to the canonical mailbox backend and verify real account provisioning, credentials, folders and read state. |
| SMTP submission | Auroraixion's Nov 14 email confirms the Nov 10 isolated Postfix/Dovecot queue test passed TLS, SMTP AUTH policy, relay-denial, account ownership, MIME preservation and queue-restart checks. The visible-From Milter now also passes local policy/protocol tests, but is capture-and-discard only. | No live 587 listener. Integrate and runtime-verify the Milter in a disposable Postfix instance, connect Dovecot SASL, then implement durable delivery into the authoritative store; retain relay-denial and queue-restart checks. |
| Trusted TLS and reachability | Local disposable certificate validation was exercised. Auroraixion reports IPv4 WAN matches the current public address, but the ISP address stability is unknown; router IPv6 is enabled without a delegated prefix. | No 993/587 listener or DNS address for the selected mail hostnames. Confirm stable addressing or select a hosted endpoint, provision and renew a trusted public certificate, and verify external reachability only after router, firewall, ISP and DNS review. |
| Account isolation | Synthetic multi-account IMAP and SMTP-auth identity checks passed in isolated tests. | Prove real mailbox-to-login mapping and cross-account authorization against the shared canonical backend. |
| Canonical storage and recovery | Encrypted remote listing/quota and one unique canary write/read/delete passed, per DevOps' November 10 gate report. | Independently retrieve the recovery key and restore; set/test retention; refresh full data/writer inventory; reconcile arrivals during capture; rehearse full restore and rollback. |
| Phone acceptance | No end-to-end phone client acceptance reported. Current router/host findings do not provide a usable remote endpoint. | Configure one owner-selected mailbox in iOS Mail or Android Outlook over cellular/external Wi-Fi; verify receive, send, folders, attachments, restart and restore. |

The detailed backup evidence is in the [sanitized DevOps gate report](https://github.com/ShizukoFujiki/disaster-recovery/blob/d4c487e427332c7586751bcfeaa333d26544f955/mail-backup-review/GATE-STATUS-2026-11-10.md).

## Staging installation sequence

The administrator should perform each step from a recorded change window and
stop at the first failed gate.

1. **Read-only baseline:** record package versions, enabled and active units,
   Postfix instance list and configuration hashes, listener addresses, queues,
   mailbox storage paths/writers, firewall policy, DNS answers and router WAN
   state. Save the output in a private, access-controlled change record. Redact
   credentials and message contents.
2. **Recovery point:** confirm a current server image and an independent
   encrypted mail backup. Prove the recovery key is stored separately. Before
   touching mail data, rehearse restoring a copy to an isolated path and
   reconciling messages that arrive during the capture. A successful remote
   canary alone does not pass this gate.
3. **Package and service impact review:** inspect package maintainer scripts and
   service activation behavior for the exact OS packages. Existing Postfix is
   active, so do not install or upgrade packages until the administrator has a
   tested method to prevent unintended restart or configuration replacement.
   Record exact package versions and a plan to restore the prior package set.
4. **Private staging layout:** create dedicated config, queue, data, runtime,
   certificate and log paths owned by the service identities with least
   privilege. Do not reuse the active Postfix queue or the temporary Dovecot
   pilot socket. Bind SMTP only to `127.0.0.1:1587`; use a temporary trusted test
   certificate matching the staging name and validate it without disabling
   certificate checks.
5. **Static validation:** run `python3 tests/submission_config.py`; review the
   rendered configuration and service definitions. This check parses the
   staged Postfix files and sender map but does not start a daemon or prove
   protocol behavior.
6. **Isolated runtime acceptance:** use disposable accounts and synthetic
   messages. Verify the actual TLS chain and hostname, no SMTP AUTH before TLS,
   valid and invalid credentials, recipient authorization, relay denial,
   sender-map ownership, visible-header ownership, MIME/attachment integrity,
   capture into an isolated sink, queue IDs, restart recovery, and filter outage
   failure behavior. Confirm the existing primary Postfix instance and its
   queue remain unchanged throughout. Do not send to external recipients from
   the staging instance.
7. **Review gate:** an administrator and a second reviewer compare baseline to
   post-test state, inspect permissions and logs, and sign off the rollback
   drill. If shared mailbox delivery or the C API still uses another store, stop
   here; the client pilot is not end-to-end.

## Future production prerequisites

Staging success does not authorize production. Before public service, require
all of the following:

- A canonical mailbox backend shared by Dovecot, Mailbridge's C service, and
  local/Internet delivery, with durable delivery acknowledgement, stable source
  identity, retries and arrival reconciliation.
- A successful isolated full-mail restore using the independently stored key,
  a defined and tested retention policy, a complete live path/writer inventory,
  and a rehearsed rollback.
- A user-approved hostname; working A or AAAA records; a trusted renewable
  certificate; verified ISP/WAN reachability; and a reviewed, narrow firewall
  and router policy for TCP 993/587. MX routing remains a separate decision.
- Account provisioning, credential recovery and revocation procedures, abuse
  controls, monitoring, disk/queue limits, alerting and a tested incident path.
- A real external-network desktop and phone acceptance for the selected
  mailbox, including inbound delivery, authenticated submission, sent-folder
  behavior, folders, HTML, multiple attachments, restart/reboot and recovery.
- Explicit owner approval of the change plan and change window.

## Rollback procedure

Until public cutover is separately approved, rollback is limited to the isolated
staging instance:

1. Stop and disable only the named pilot service and secondary Postfix instance.
   Do not stop, flush, delete or modify the primary Postfix queue.
2. Confirm the pilot ports are closed, the staging processes are gone, and the
   primary instance's prior listeners, active state, configuration hash and
   queue counts match the recorded baseline.
3. Preserve the pilot queue and logs under restricted permissions for review;
   do not silently discard accepted test messages. Reconcile any message IDs
   against the isolated capture sink.
4. Restore only files changed by the approved change record. Verify hashes and
   ownership, then repeat the read-only baseline comparison.
5. If a future production cutover has been approved, its separate rollback must
   first stop new client submissions, retain queued/in-flight messages, disable
   only the new 993/587 exposure, restore the previous DNS/firewall/service
   state, and reconcile every message accepted during the window. Never delete
   mailbox data as part of rollback.

Any mismatch in queues, message counts, configuration, ownership or service
state is a stop condition: keep the pilot isolated and have the administrator
reconcile it before resuming.

## Ownership and open evidence

- **DevOps:** fresh read-only DNS/listener/firewall/WAN/IPv6 checks; package and
  service impact review; independent-key restore; retention; source/writer
  inventory; arrival reconciliation; isolated restore/rollback rehearsal.
- **Maildev:** review and refine the staged protocol policy, document the shared
  canonical-backend requirements, and prepare test evidence. No live admin
  operation is performed by this role.
- **Owner:** confirm hostname, public-access intent, test mailbox, and explicit
  approval before any public cutover.

The step-by-step phone configuration and acceptance checklist is in
[`IOS_MAIL_ACCEPTANCE.md`](IOS_MAIL_ACCEPTANCE.md). It must be used only after
the production gates above pass; loopback staging is not an iPhone endpoint.

The exact commands for package/service provisioning are intentionally not
listed as ready-to-run: the host is missing verified recovery gates, and
package post-install behavior plus the active Postfix configuration must be
reviewed against a fresh baseline first.

## References

- [Postfix: Managing multiple instances](https://www.postfix.org/MULTI_INSTANCE_README.html)
- [Postfix `postmulti(1)` manual](https://www.postfix.org/postmulti.1.html)
- [Mail-client support proposal](MAIL_CLIENT_SUPPORT_PROPOSAL.md)
- [Staged Postfix submission policy](../deploy/postfix-pilot/README.md)
- [Dovecot local pilot](DOVECOT_PILOT.md)
