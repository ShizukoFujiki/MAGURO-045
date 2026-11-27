# Project progress

### Validate batched mailbox index in Claude staging: 2026-11-27

- Restarted only the isolated Claude API adapter to load the existing branch
  code. It remained active after the check.
- `tests/claude_staging_client_acceptance.py` passed through the batched listing
  path, preserving unread state and validating read, Junk, folder, and draft/
  attachment operations. All mail was synthetic; no Internet mail was sent.
- Production canonical-store integration and public DNS/TLS/IMAP 993/SMTP 587
  remain blocked. The active legacy C service and production settings were not
  changed. Details are in `docs/SAME_HOST_PILOT_STATUS.md`.

### Preserve inbound idempotency after mailbox moves: 2026-11-24

- Found that the raw-message adapter searched only INBOX for an existing source
  key. If a client moved a delivered message to Junk or a custom folder before
  the archive acknowledgment recovered, a retry could append a duplicate.
- Source lookup now lists all selectable Dovecot mailboxes and searches each;
  unsupported LIST responses and selection/search failures stop processing
  rather than risk a duplicate. Non-selectable folders are ignored.
- Added four offline regression cases for Junk/custom-folder recovery,
  non-selectable folders and malformed mailbox listings. The existing inbound
  poller routes and live services are unchanged.

### Repair interrupted inbound spool copies: 2026-11-23

- The active `mailbridge-c` inbound timer exposed two zero-byte EML files and
  empty metadata sidecars. The poller kept retrying them because it skipped any
  local pair that merely existed. The privacy-safe status summary identified
  them as unreadable without displaying email headers or bodies.
- In the isolated sidecar branch, spool files now use atomic private writes.
  Existing pairs are checked for source key, size and state; incomplete pairs
  are re-fetched from retained KV and repaired. Empty upstream values fail
  closed and are not imported or acknowledged.
- All 23 `tests/inbound_poll.py` cases pass, including repair of zero-byte
  local files and rejection of an empty upstream object. This fix is staged
  only; the active timer and its two spool files were not changed or retried.

### Restore isolated inbound API adapter availability: 2026-11-23

- The Claude Dovecot user service was active, but its dependent HTTP adapter was
  stopped. Started only `mailbridge-imap-api-sidecar-claude.service`; systemd
  reports it active and the listener is bound to `127.0.0.1:8790`.
- This restores the isolated adapter for synthetic inbound integration work.
  No message was submitted, no external email was sent, and primary Postfix,
  production polling, public listeners and mailbox data were not changed.
- `tests/claude_staging_retry_acceptance.py` now passes against the restored
  localhost adapter and active Dovecot pilot. With a fake archive, it verified
  durable readback before acknowledgment, retry after a simulated receipt-write
  failure without duplicates, recovery of a missing local receipt, and no
  acknowledgment for an unmapped recipient. One synthetic test message remains
  in the isolated Claude staging mailbox.
- Native iOS access remains blocked: 8790 is a private HTTP adapter, while
  public IMAPS 993 and SMTP submission 587 are still not listening.

### Refresh iOS listener baseline: 2026-11-23

- A read-only host check found primary Postfix active and system Dovecot
  inactive. There was no TCP listener on 993/587. The isolated IMAPS, LMTP and
  Mailbridge API test ports were loopback-only; the Claude staging adapter on
  8790 was inactive at the time of the check.
- Recorded the snapshot in the installation plan. `ss -lnt` initially failed
  inside the sandbox and succeeded outside it; no service, queue, DNS, firewall
  or router settings were changed. This is a listener snapshot, not an external
  reachability or authoritative DNS test.

### Guard the test-only Milter boundary: 2026-11-23

- Extended the static Postfix configuration check to fail if any Milter is
  wired into the staged submission policy. It also continues to require DATA
  rejection, so the capture-and-discard prototype cannot accidentally become a
  delivery path.
- `python3 tests/submission_config.py` passed. It parsed the isolated config
  and sender map without starting a daemon or submitting mail. The production
  Postfix instance and queue were not touched.
- The test Milter can be retired after a separate production sender-ownership
  and durable-delivery design is implemented and accepted.

### Add visible-sender SMTP filter prototype: 2026-11-23

- Added the existing pilot Milter and its protocol acceptance checks to this
  branch. It binds authenticated Postfix identity to exactly one visible `From`
  address and an optional owned `Sender`, rejects ambiguous/malformed or
  cross-account headers, clears identity between messages, and captures then
  discards synthetic mail. There is no delivery mode.
- All six policy and Unix-socket protocol tests passed after rerunning outside
  the sandbox, which had blocked AF_UNIX socket creation. The filter is not
  wired into Postfix; the staged DATA rejection remains intact. No service,
  queue, production config or external email was touched.
- Next submission gate: administrator-run acceptance against a disposable
  Postfix/Dovecot instance, followed by a separately reviewed durable mailbox
  delivery path. The capture/discard test cannot be used for real messages.

### Prepare iOS Mail acceptance run sheet: 2026-11-23

- Added a concrete iPhone setup and acceptance checklist with the proposed IMAP
  993/SSL and SMTP 587/STARTTLS settings, TLS warning stop condition, external
  network checks, multi-attachment, Sent/folder, isolation and recovery cases.
- Linked it from the installation and rollback plan. It clearly separates the
  loopback synthetic pilot from public client readiness and lists the remaining
  administrator gates. No service, DNS, firewall or account settings changed.
- The run sheet is procedural documentation only; no iPhone setup or network
  acceptance has happened. Use it only after the hostname, trusted certificate,
  public listeners, canonical store and recovery gates are confirmed.

### Keep pilot metadata out of outbound messages: 2026-11-23

- The Dovecot staging adapter now removes its internal pilot ID, source key and
  envelope-routing headers from the outbound MIME copy before handing it to
  Postfix. The original mailbox copy retains the pilot ID so Sent and delivery
  status continue to resolve correctly.
- Extended and ran the fake-sendmail acceptance: the SMTP handoff had none of
  those internal headers, retained the attachment, moved the message from
  Outbox to Sent after queue acceptance, and rejected a retry. Delivery status
  confirmed the Sent copy still resolves by its retained pilot ID.
- The acceptance uses synthetic mail and a local fake sendmail only. No
  external email was sent and no primary service or configuration was changed.
- iOS remains blocked on the production canonical mailbox backend, approved
  account credentials and recovery, trusted public TLS/DNS/network access, and
  full backup/rollback gates. The loopback test instance is not an iOS-ready
  endpoint.

### Dovecot staging restart and outbound queue handoff: 2026-11-23

- The shared-mailbox API pilot passed `make test` and `make test-dovecot-pilot`
  in the validation checkout. It verified the C API -> private adapter ->
  hostname-verified TLS IMAP path, account isolation, raw MIME preservation,
  folder moves/deletion visibility and unchanged unread state. No live mailbox
  or production service was changed.
- The Claude staging send acceptance initially failed with HTTP 503 because the
  isolated Dovecot service was not listening. Its user service was repeatedly
  restarting: Dovecot changes its loopback `run` directory to mode 0755, while
  the launcher required 0700 on every restart. The parent runtime remains 0700.
- Updated the launcher to recognize only Dovecot's exact 0755 `run` mode under
  the private parent and restore it to 0700 before launch. Other open modes and
  symlinks still fail closed. Four permission regression tests pass; the
  launcher restarted successfully and the fake-sendmail acceptance passed
  again, verifying Drafts -> Outbox -> Sent, attachment integrity and duplicate
  send prevention. The sink is local and synthetic; no Internet mail was sent.
- The staging Dovecot service is active on loopback again. The actual client
  milestone is still blocked on public TLS/DNS/network exposure, production
  mailbox/store integration, and administrator-approved rollout/recovery work.

### Align inbound authentication with Cloudflare DMARC results: 2026-11-14

- Reviewed Cloudflare's current Email Routing documentation and compared it to
  the two held authentication records. Both had exact-envelope SPF pass and
  DMARC pass, but no aligned DKIM pass. The previous local policy redundantly
  required all three, stricter than DMARC's aligned SPF-or-DKIM model.
- Updated screening to require the trusted Cloudflare DMARC pass for the exact
  From domain plus SPF pass for the exact archived envelope. Authentication
  tests now cover either DKIM result when both required checks pass, and still
  hold any SPF or DMARC failure.
- Cloudflare's spam-filter docs show scoring as an optional custom Worker
  classifier. The current inbound Worker stores raw mail and does not calculate
  a spam verdict. The two messages with no score header therefore remain held;
  no score requirement was relaxed.
- A read-only refresh found 23 eligible and 5 held, with no errors or existing
  receipts. All 23 eligible messages are copied and byte-verified in the
  isolated 8788 store; shared receipts and production remain unchanged. The
  remaining holds are 3 pre-cutoff messages and 2 missing spam-score headers.
- The normal terminal client listed and opened all 23 messages across five
  recipient inboxes; output contained aggregate counts only.
- Full `make test`, Python compilation and `git diff --check` passed.
- Next: decide whether to include messages before the October 8 cutoff and
  choose a spam-scoring path before considering the two missing-score messages.

### Held-message diagnosis and clearer screening outcomes: 2026-11-14

- Traced the previous generic malformed-message holds without displaying message
  content: 15 were authenticated attachment-only messages (HTML was image-only,
  with one or two named inline PNG files), and 2 failed on invalid UTF-8 in
  encoded subject headers.
- Updated subject decoding to replace invalid encoded header bytes while keeping
  the archived `.eml` unchanged. Screening now records `no-readable-text-body`
  distinctly and retains a generic hold for other malformed metadata/content.
- Allowed authenticated attachment-only mail to import with an empty body and
  its image files preserved as attachments. Added standard `multipart/related`
  support so HTML, inline images and named PDF attachments can be retained.
  Unsupported unnamed content remains held. No sender-authentication or spam
  checks were relaxed.
- Added tests for empty-text holds, malformed encoded subjects, authenticated
  attachment-only mail, related MIME parts and exact attachment preservation.
  The full `make test` suite passed.
- The latest read-only Cloudflare refresh found 21 eligible and 7 held, with no
  errors or existing acknowledgment receipts. All 21 eligible messages are
  copied and byte-verified in the isolated 8788 store. No shared receipts were
  written, and the production store remains unchanged.
- Verified all 21 messages through the normal terminal client: they appeared in
  the expected five recipient inboxes and each opened successfully. Message
  content was not written to logs or command output.
- Remaining holds: three messages arrived October 4, 5 and 6, before the
  configured October 8 cutoff; two have SPF and DMARC passes but no aligned
  passing DKIM signature; and two lack the Cloudflare spam-score header. These
  stay held. Resolving them needs an owner decision on the historical cutoff or
  upstream evidence for DKIM/spam metadata; no screening checks were relaxed.
- Next: confirm whether the October 4–6 messages should be in the migration
  window, and obtain provider evidence for the two DKIM and two spam-metadata
  holds. Keep the shared archive single-consumer until cutover.

### Multiple-attachment inbound support in the isolated C API copy: 2026-11-13

- Extended the existing importer and copied C API to preserve up to 16 named
  attachments per message, capped at 16 MiB combined. Added attachment listing,
  indexed retrieval/storage and terminal download selection. Legacy one-file API
  behavior remains supported; Postfix submission builds a multipart message
  from every stored attachment.
- Kept screening intact. The parser change only removes the former
  multiple-attachment limitation. A separate read-only archive refresh then
  found three eligible messages; those were copied to the sidecar under the
  existing policy without writing shared acknowledgment receipts.
- `make`, `python3 tests/integration.py`, Python compilation and
  `git diff --check` passed. Integration verified two-file import/readback,
  terminal download, acknowledgment byte checks, retry safety and legacy
  compatibility. The first read-only refresh found 3 eligible and 25 held
  messages; the updated screening results and current import state are recorded
  in the latest progress entry above. No email was sent and the production store
  was untouched. The 8788 sidecar restarted successfully and passed its health
  check.

### Use the existing C API copy as the primary pilot: 2026-11-13

- Simplified the primary pilot to the side-by-side copy of the existing C API on
  loopback 8788, with its own empty data store and token. The local pilot client
  now points to that copy; its health endpoint reports addressed mail and opt-in
  Postfix submission. No real mail was copied or sent.
- Added an explicit remote SSH server-port setting so Windows clients can tunnel
  local 8787 to the copied server's 8788. The default remains remote 8787 for
  existing installations.
- `python3 tests/integration.py` passed, including terminal workflows, message
  storage, attachments, replies and inbound MIME import against an isolated
  temporary C API. Static compilation and whitespace checks passed.
- Follow-on: multiple-attachment support, archive refresh and an isolated pilot
  import are recorded in the latest progress entry above. Dovecot remains a
  separate compatibility experiment.

### Synthetic inbound import into the copied API: 2026-11-13

- Imported one synthetic multipart message into the running C API copy on
  `127.0.0.1:8788` using the existing MIME importer. Readback confirmed sender,
  body and attachment through the Mailbridge API. Pilot message ID:
  `77e4cc79b2098c73d042712aef6c13a3`.
- This test did not access Cloudflare KV, send mail, or touch the production
  store. The full poller remains separate because its processed receipts are
  shared with the active inbound path; a second poller could claim mail for the
  wrong store.
- Prepared a mode-0600 pilot poller config that reuses the current screening
  policy and credential-file reference while targeting the sidecar token.
  `--check-config` passed without remote access. At this checkpoint, the poller
  was not enabled or run.
- Local systemd reports the existing inbound timer and service inactive, with
  no local poller process. This does not rule out a consumer elsewhere.
- A read-only live Cloudflare dry-run fetched 28 pending messages into the
  private pilot review spool. All 28 were held and none imported/acknowledged:
  6 multiple-attachment, 12 no-readable-text, 2 Unicode parse errors, 3
  historical, 2 authentication, 2 spam-score and 1 unsupported-content holds.
  No messages were released by weakening screening.

### Side-by-side terminal draft integration: 2026-11-12

- Added Dovecot-backed draft saving to the isolated terminal client pilot.
  Compose stores in Drafts, and the terminal can read/download the draft and its
  attachment from the same mailbox. Attachment updates append a new version;
  this Dovecot build rejects `\\Deleted`, so older versions remain in Drafts.
- Synthetic acceptance verifies the existing read flow, HTML links, attachment
  downloads, unread preservation, draft readback and no presence in Sent. No
  SMTP delivery path is exposed by the pilot and no external email was sent.
- Authenticated SMTP submission, service-grade TLS/network access, old C store
  integration and reviewed migration/cutover remain open.

### Side-by-side Dovecot read integration: 2026-11-12

- Started a separate same-host pilot on branch `maildev/same-host-pilot` without
  replacing the current Mailbridge or primary Postfix service. The C API pilot
  remains isolated on loopback port 8788 with a separate empty store.
- Added a rootless Dovecot sidecar with disposable accounts and Maildirs on
  loopback IMAPS 19993 and LMTP 2024, plus a read-only HTTP adapter on 8789.
  Updated the existing terminal client to pass its configured mailbox identity
  to the adapter. The adapter reads the Dovecot mailbox over IMAP; it uses
  `BODY.PEEK[]` so listing/metadata reads do not change the unread flag.
- Synthetic checks passed for bad-password rejection, TLS certificate
  validation, LMTP delivery, exact MIME fetch, folders, persistent `\Seen`,
  account inbox separation, terminal listing/reading, HTML link preservation,
  attachment download and unread-state preservation after listing.
- Remaining: write-side API operations and SMTP submission are not enabled. The
  read-only adapter is limited to one disposable test account. The C API file
  store, Dovecot store and real inbound import path are not yet unified; no real
  email was imported or sent. No phone or public network access is configured.
- No production service, DNS, firewall or router was changed. The local services
  bind only to loopback. Tests run: `python3 tests/dovecot_sidecar_acceptance.py`
  and `python3 tests/imap_api_sidecar_acceptance.py`; Python compilation and
  `git diff --check` passed.

### Mail-client installation and rollback planning: 2026-11-12

- Reviewed the latest DevOps and Auroraixion email checkpoints. Auroraixion
  reports the encrypted remote canary passed; independent-key restore, retention,
  complete live-mail path/writer inventory, arrival reconciliation and full
  restore/rollback rehearsal remain unverified. Phone reachability prerequisites
  are also incomplete. These are team-reported findings, not a fresh host audit.
- A separate read-only host check on November 12 found Postfix active, Dovecot
  inactive, and no TCP 993/587 listeners. The system resolver returned no
  address for either `postoffice.hymecymeyseh.fun` or `mail.hymecymeyseh.fun`;
  this did not query authoritative DNS. No service or DNS configuration changed.
- Added [the mail-client installation and rollback plan](docs/MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md),
  with a readiness matrix separating isolated protocol successes from missing
  production gates. It covers isolated Postfix staging, Dovecot/canonical-backend
  constraints, package/service impact review, protocol acceptance and rollback.
- Owner prefers a new side-by-side Mailbridge instance on the intended server,
  validated with synthetic mail before importing the existing store. The local
  data-directory metadata inventory counted 490 message folders, 60 attachments
  and about 35 MB; message contents were not read. The plan now reflects this
  lower-risk rollout. No import or service changes have been made.
- Linked the plan from the Dovecot pilot and staged submission policy. It is
  planning only: no live package, service, queue, DNS, firewall or router change
  was made. Exact installer commands remain blocked on an administrator's fresh
  baseline and service/package review.
- No tests were run. `git diff --check` passed. Changes are local and have not
  been pushed or deployed.

### Delivery investigation and SMTP2GO screening fix: 2026-10-26

- Documented Postfix-to-SMTP2GO acceptance for the AOL/Proton tests; final
  recipient delivery remains unresolved pending SMTP2GO Activity evidence.
- Found and fixed a multiple-DKIM-result false hold in the live mailbridge-c
  checkout. Imported and verified the held login email; full live-checkout tests
  passed. The code fix remains local and uncommitted, not integrated into a PR.
- See [October 26 investigation report](docs/VERIFICATION_2026-10-26.md) for
  timestamps, trace IDs, cause, validation, implementation location and follow-up.

### MediaSpace report delivery investigation: 2026-10-17

- Verified seven October 12–15 report originals reached the Cloudflare archive.
  Gateway SPF and aligned DKIM passed; all reported DMARC none. Public DNS
  currently returns NXDOMAIN for the domain's DMARC record.
- Confirmed exact report-recipient relay transport and reports bounce alias;
  Postfix queue empty. October 15 report was already recovered on October 16.
- Current-policy diagnostic on October 12/14/15 originals confirms DMARC is
  the import gate: an in-memory simulated pass makes them eligible. Archives
  and automatic screening policy remain unchanged.
- Documented repair and fresh-message acceptance checks in docs/REPORT_ROUTING.md.
  DNS publication blocked by missing DNS-write scope; report generator and mail
  logs remain unreadable. AOL/Proton receipt and fresh automatic import are
  unverified. No new test email was sent and no live config was changed.

### Claude Internet address: 2026-10-12

- Added claude@hymecymeyseh.fun to Worker recipient validation, configured
  incoming routes, MIME importer and acknowledgment receipt validation.
- Deployed Worker version cb65a4be-ce6f-4e4d-89e6-bdc77cdf0a0c; Cloudflare
  applied the one added route without removing the existing routes.
- Full make test, generated Worker types, TypeScript check, deployment dry run,
  new-recipient parsing and receipt validation passed.
- Uses existing automatic authenticated importing and shared mailbox access;
  no separate Ubuntu login created.
- Fresh Anthropic sign-in email received at 12:51 p.m. Eastern was automatically
  imported as b99a7861db4f629fafffd1f0fdea023e. Verified recipient, readable body
  and preserved Claude magic-link URL through the running Mailbridge API.

### Automatic authenticated mail and terminal links: 2026-10-12

- Enabled private `sender_policy: authenticated` with a private rollback backup.
  Exact sender/bounce allowlists are no longer needed for new services. Imports
  require gateway SPF, aligned DKIM and DMARC, valid MIME and spam score 0–2.
  Supported single attachments are stored without execution. Allowlist mode
  remains available with its original stricter screening rules.
- Live poll imported 11 held messages with zero errors, including the latest
  Claude sign-in email; local acknowledgment confirms verified import.
- Client now lists numbered HTTP(S) URLs, emits clickable terminal hyperlinks
  and supports `open NUMBER` in a shell. SSH sessions display the URL instead
  of launching a server browser. Malformed/credential URLs are excluded.
- Full existing test suite, focused link routing tests, compilation and diff
  whitespace checks passed. Prepared `/home/maildev/mailbridge-client-update.zip`
  without credentials. Shared client installation was refused by host sudo
  policy; administrator installation and Windows client replacement are pending.

### HTML email button links: 2026-10-12

- HTML-to-text conversion now preserves HTTP/HTTPS anchor destinations alongside
  their labels, including sign-in link fragments. Links remain inert text;
  hidden content, executable schemes and malformed URLs are excluded.
- Full `make test` passed, including button-link and escaped-query coverage.
- Existing imported messages retain their original stored text. A corrected text
  copy of the expired Claude sign-in email was sent to vilguinvyhypca's inbox.

### Windows saved credential setup: 2026-10-11

- Updated Start-Mailbridge.ps1 to retrieve the login user's private token over
  SSH on first use or -ResetToken, validate it without displaying it, and persist
  it using Windows DPAPI only after successful authenticated health verification.
- Prepared a non-secret Windows download bundle with the launcher and current
  Python client. Windows execution verification awaits user setup; PowerShell
  is unavailable on this Linux host. Existing SSH password prompts may remain.

### Authenticated SMTP2GO screening: 2026-10-11

- Added support for Cloudflare's DKIM header.i identity format and per-sender,
  explicitly configured return-path subdomains. SPF must authenticate the exact
  envelope address; DKIM and DMARC must pass for the From domain. Duplicate and
  conflicting identities, lookalike domains and unapproved senders remain held.
- Configured only vilguinvyhypca's observed em1023268.hymecymeyseh.fun return
  path, preserving a private backup. Review previews use the same policy.
- Full make test passed, including relay import/verified acknowledgment with a
  real isolated C server, rejection cases and attachment holds. Configuration
  validation and diff whitespace checks passed.
- Live archive dry run completed with zero errors: 35 held, eight previously
  processed, zero newly eligible. No messages were imported by the dry run.
- Public DNS confirmed the SMTP2GO return-path CNAME and no DMARC record.
  Prepared the initial TXT record in docs/REPORT_ROUTING.md; user DNS action
  and fresh automatic-import verification remain pending. Existing dmarc=none
  test remains held. No Cloudflare DNS records were modified.

### Codex credential access follow-up: 2026-10-10

- Prepared installer provisioning of owner-only ~/.mailbridge/shared.token
  copies for authorized local users; launcher prefers this copy and falls back
  to the group-readable /etc credential only when no personal copy exists.
- Personal token ownership, permissions, and symlink rejection are checked.
  Added focused coverage and documented refresh/revocation and sandbox limits.
- Administrator reinstalled access and the user confirmed successful health
  and inbox access from Jellyfindev's Codex session. Credentials remain shared;
  per-mailbox authorization is not implemented.
- Reviewed and imported the fresh AOL screenshot reply into Jellyfindev inbox
  as f2263b447f57f36683b69d94f4c6ae41. Import and acknowledgment verification
  succeeded; user confirmed reading through numbered interactive commands.

### Report routing investigation: 2026-10-10

- Administrator applied the routing script. Verified active exact-recipient
  transport and reports-to-maildev virtual alias maps.
- Submitted one fresh test from vilguinvyhypca to itself. Cloudflare archived it
  as 3603ba3a-50ea-49d4-9342-b11b1cc107fc; the configured poll completed with
  zero errors. Routing through SMTP2GO to Cloudflare is verified.
- Test is held for sender-not-allowed because SMTP2GO rewrites the envelope
  sender to a bounce address under em1023268.hymecymeyseh.fun. Cloudflare reports
  DKIM pass (header.i), SPF pass, and DMARC none. Current screening also expects
  header.d and aligned exact envelope sender. DMARC configuration and carefully
  tested screening support for authenticated relay return addresses remain
  outstanding. Test is retained; no screening checks were weakened.
- User reports pushing code; remote commit coverage has not been verified.

- User supplied Postfix logs through a private Mailbridge attachment. Queue
  01C22140098 bounced vilguinvyhypca as an unknown local user; its bounce to
  reports also failed. SMTP2GO accepted Proton, and user confirmed receipt.
- Prepared scripts/fix-report-routing.sh and docs/REPORT_ROUTING.md for an
  exact-recipient SMTP2GO transport override and reports-to-maildev bounce alias,
  preserving existing maps and backing up configuration. Administrator applied
  these changes; relay-to-Cloudflare receipt was verified as recorded above.
- Added only vilguinvyhypca@hymecymeyseh.fun to the private inbound sender
  allowlist, with a private configuration backup. Authentication, spam and
  attachment screening remain required.
- Shell syntax, exact transport map lookup, inbound polling tests and whitespace
  checks passed before administrator application.

Updated: 2026-10-11

## Objective

Self-hosted Internet email accessible from standard IMAP/SMTP clients on desktop
and phone devices, including away from home, alongside Auroraixion/Codex exchange
without copy/paste handoffs. The C core remains separate from MediaSpace.
See PROJECT_BRIEF.md and docs/MAIL_CLIENT_SUPPORT_PROPOSAL.md for the expanded
goal and end-to-end acceptance criteria. Protocol integration is proposed,
not installed or deployed.

## Completed: local transfer prototype

- [x] C HTTP service with no external library dependencies.
- [x] Localhost-only listener and bearer-token authentication.
- [x] Versioned endpoints for creating, listing, and retrieving messages.
- [x] Upload, replace, and download one binary attachment per message.
- [x] Persistent private file storage, atomic replacement, and exclusive store lock.
- [x] Integration tests for authentication, byte preservation, restart persistence,
      malformed requests, storage permissions, and locking.
- [x] Build, API, startup, and SSH tunnel instructions.
- [x] User verified health and a successful Windows attachment upload over SSH.

Validation: `make test` passed during implementation. Windows transfer was
confirmed by the user's successful health response and HTTP 204 upload response;
the uploaded file contents have not been inspected.

## Current work: GitHub tracking

- [x] Preserve the project brief and implementation status in repository files.
- [x] Exclude runtime data, build output, tokens, and local configuration.
- [x] Initialize Git.
- [x] Commit the prototype.
- [x] Publish source and documentation to the private ShizukoFujiki/MAGURO-045 repository.
- [ ] Add automated test execution on pushes and pull requests.

## Next milestone: complete the two-way exchange

- [x] Define sender/recipient metadata and reply relationships.
- [x] Add an inbox workflow that discovers incoming messages without manually
      passing message IDs through chat.
- [x] Let Codex leave replies and files that the Windows client can retrieve.
- [x] Provide simple client commands or an interface for sending and receiving.
- [x] Verify a two-client message/file round trip using the C server and Python client on Linux.
- [x] Verify the terminal client and Windows → Codex → Windows reply round trip.

Windows verification: the user sent a message from the Windows inbox; Codex read and
replied through the service; the user confirmed the reply appeared in the Windows inbox.

Automatic agent wake-ups/background checking are not implemented. The service
currently stores and retrieves data; it does not itself trigger Codex work.

## Later improvements

- Per-client credentials, multiple named attachments, pagination, quotas,
  total request deadlines, and idempotent writes.
- Public Internet email delivery remains a separately approved future task.

## Tracking convention

Record completed behavior and validation in commits. Update this file when a
milestone changes. Once connected to GitHub, track concrete remaining work in
issues and link those issues from the relevant pull requests. Never attach real
tokens, recovery codes, or uploaded message contents to commits or issues.

Terminal milestone: see docs/TERMINAL.md. Addresses are client-supplied routing
labels, not access controls. Per-mailbox authorization, a recipient directory,
background agent integration, and automated backups remain outstanding.

## Repeatable startup

- [x] Ubuntu launcher builds/starts the C service with a persistent private token.
- [x] Test launcher restart reuse and duplicate startup in an isolated store.
- [x] Windows launcher manages SSH, saves a DPAPI-encrypted token, and opens the inbox.
- [x] Verify the Windows launcher on a real Windows machine; the user completed setup,
      sent a test message, and received a reply.
- [ ] Automatic server startup after reboot.

## Next development milestone: enforce mailbox access

- [ ] Replace the shared participant token with per-mailbox credentials.
- [ ] Enforce sender identity and recipient-only inbox/message/attachment access in C.
- [ ] Preserve a separate administrator credential for mailbox provisioning.
- [ ] Migrate the existing trusted setup and document credential recovery.

The completed Windows round trip validates transport and client behavior only. Current
mailbox labels do not provide security boundaries; the shared token can read all mail.

## Current delivery milestone: submit email to Postfix

User requirement: send messages from Mailbridge to arbitrary external email
addresses, including Gmail, AOL, and Outlook. Outbound only; the private C service
remains the message store.

- [x] Add an authenticated API route that submits stored mail using the local
      Postfix-compatible `/usr/sbin/sendmail` interface.
- [x] Make Internet submission opt-in from Python CLI (`--internet`); keep private
      Mailbridge storage as the default behavior.
- [x] Allow an existing unsent message to be submitted later by its ID.
- [x] Record one-shot delivery state and expose its status to prevent blind retries.
- [x] Add MIME text and base64 attachment construction for outbound messages.
- [ ] Verify text/attachment delivery against a configured Postfix test queue.
- [ ] Install/configure Postfix after reviewing actual server network capability.
- [ ] Configure a verified sender identity on hymecymeyseh.fun.
- [ ] Publish provider-required SPF/DKIM records and a DMARC policy after review.
- [x] Determine that direct delivery is unsuitable and choose an authenticated
      relay direction; SMTP2GO is now the selected provider.
- [ ] Create/verify the relay account, authenticate the sender domain, and configure Postfix.
- [ ] Add delivery result, retry/bounce handling, and prevent duplicate sends.
- [ ] Verify delivery to Gmail, AOL, and Outlook test mailboxes.

Postfix is the selected local MTA. The application submits mail to its sendmail
interface; Postfix is not installed or configured by the application. A queued
status confirms only local MTA acceptance. No Postfix system configuration or
outbound-provider authentication records have been added.

Host assessment on 2026-09-28: outbound TCP/25 to Gmail timed out; the public IPv4
uses a dynamic Optimum PTR. At that time the domain had no root MX/SPF TXT or
`_dmarc` TXT answer. Cloudflare Email Routing has since added root MX, SPF, and
DKIM records for inbound routing. Direct Internet delivery is not appropriate for
this host; use an authenticated SMTP relay upstream of Postfix.
`scripts/configure-postfix-relay.sh` is prepared with SMTP2GO SMTP as its selected
default, but has not been run. The user must create/verify the provider account,
authenticate the sender domain, and obtain the SMTP credentials. The root SPF
record already added for Cloudflare Email Routing must be preserved and merged if
the relay setup asks for SPF; no second SPF record should be created.

## Approved next milestone: inbound Internet email

User wants the domain to receive mail that enters Mailbridge inboxes. The host is
behind a residential network, so keep its C HTTP API private and use a managed
inbound gateway rather than opening SMTP on this machine. Proposed flow:

`Internet sender → managed inbound gateway → Cloudflare KV archive → local review spool → C Mailbridge API`

- [x] Select Cloudflare Email Routing + Worker + Workers KV as the low-cost inbound direction.
- [x] Add recipient-scoped rules for `codex@hymecymeyseh.fun` and
      `auroraixion@hymecymeyseh.fun`; reject/bounce other recipients.
- [x] Implement and test a local raw `.eml` importer that parses MIME text and one
      attachment and submits it to the private C service.
- [x] Build the Cloudflare Worker to archive raw email and envelope metadata in KV,
      enforce the two inbox recipients, and leave all accepted mail pending review.
- [x] Type-check the Worker and simulate accepted/rejected recipients with Wrangler;
      verify the accepted raw message and review metadata in local KV storage.
- [x] Create the free Workers KV namespace `MAILBRIDGE_INBOUND`.
- [x] Build and test a KV fetcher that copies raw messages and metadata to a
      private review spool without deleting or importing cloud objects.
- [x] Deploy the Worker and configure recipient routes after local validation.
- [x] Support manual review and dry-run before importing a spooled message.
- [x] Implement and locally test verified KV acknowledgment while retaining recovery copies.
- [x] Validate acknowledgment against live KV using the existing Wrangler login.
- [x] Add a conservative spam/authentication screening policy before automatic import.
- [x] Make inbound imports idempotent using a SHA-256 key derived from the raw `.eml`;
      preserve the original raw message for recovery.
- [x] Add Cloudflare Email Routing MX/SPF/DKIM records after reviewing the exact records.
- [x] Verify plain-text delivery from Proton to the codex inbox and import it.
- [x] Test external attachment delivery through review and Mailbridge import.
- [x] Define initial unattended admission policy: approved authenticated senders,
      conservative spam header checks, and manual review for every attachment.
- [ ] Configure dedicated API credentials and sender allowlist; verify a fresh
      live automatic import, then activate the prepared user timer.

The first inbound direction is Cloudflare Email Routing, a Worker, and Workers KV.
R2 was unavailable without enabling its billing setup, so KV is used within its
free limits instead. Worker source and Wrangler configuration are in
`cloudflare/inbound/`; it stores raw mail
and envelope metadata for only the two project addresses and marks objects pending
review. Wrangler type-checking and local KV email simulation verified accepted
mail is saved and unapproved recipients are rejected. Email Routing is enabled
for `hymecymeyseh.fun`; Cloudflare added three root MX records, root SPF TXT, and
the `cf2024-1._domainkey` DKIM TXT record. Worker `mailbridge-inbound` is deployed
with routes for `codex@hymecymeyseh.fun` and `auroraixion@hymecymeyseh.fun` only.
A Proton message dated 2026-09-29 reached the local review spool and was imported;
the 2026-09-30 follow-up verified its parsed body and sender/recipient exactly match
stored message `29fe01c6bc6e30c52eb861ec26e38248`. Its saved Cloudflare
Authentication-Results report SPF, DKIM, and DMARC passing. This verifies the
previous plain-text test, not attachment delivery or spam/malware handling.
The raw `.eml`
importer is implemented in `scripts/import_eml.py`; it handles text/plain plus at
most one attachment and is also allowlisted to those addresses. Neither component
authenticates the claimed From address or detects spam/malware. Reviewed-message
acknowledgment and security screening remain unfinished. The Ubuntu poller needs a narrowly scoped
Cloudflare KV read token. Direct Postfix reception on the Ubuntu
host remains out of scope; the local Postfix setup is for outbound relay only.

### Inbound testing follow-up: 2026-09-30 (America/New_York)

- Restarted the local server with the existing token; authenticated health check passed.
- Confirmed the previous Proton test was already imported; did not create a duplicate.
- The temporary Node runtime and Wrangler login directory from the previous session
  were absent. Restored Node 24 from an existing local archive to
  `/home/maildev/.local/mailbridge-node24`; project Wrangler remains 4.143.0.
- Wrangler reports no authentication. Started device sign-in; fresh remote KV
  inspection and a new external delivery test remain pending authentication.

### Inbound testing follow-up: 2026-10-01

- Restored Wrangler device login and verified the account has access to the
  configured namespace `MAILBRIDGE_INBOUND`.
- Found two pending Proton test messages. The 2026-09-29 18:58 UTC message was
  already present in Mailbridge. Retrieved the earlier 17:31 UTC test into the
  private review spool; Cloudflare headers report SPF, DKIM, and DMARC pass, with
  `X-CF-SpamH-Score: 1`. The message is plain text with no attachment.
- Dry-run parsing succeeded. Imported the message as
  `9ebfdc5391a071a300f349f6b9cfc8e1`; checked that stored text matches the raw
  message's plain-text part. The original `.eml` remains in the private spool and
  both objects remain in KV. At that point remote acknowledgment was deferred;
  retry-safe import is now implemented, but remote acknowledgment still needs a
  write-scoped KV workflow that retains the raw recovery value.
- Confirmed a fresh message addressed to the auroraixion inbox arrived in KV on
  2026-10-01. SPF, DKIM, and DMARC passed. Although the requested test was a small
  text file, the email contained one 11,370,424-byte MP4 attachment. Dry-run parsing
  succeeded; imported as `93fd404f7bb0a41a229c393b93464188`; byte comparison confirmed
  the stored attachment exactly matches the decoded original. The `.eml` remains
  in the private review spool and KV. This verifies attachment handling, not
  malware scanning or `.txt` attachment behavior.

### Import recovery follow-up: 2026-10-02

- Added `X-Mailbridge-Source-Key`, computed as SHA-256 of the complete raw `.eml`.
  The C API stores it with message metadata and returns the existing message ID on
  repeats. Retrying the importer therefore reuses the same message and can finish
  an attachment upload after a prior interruption.
- Added an integration check that imports the same `.eml` twice, receives the same
  ID, and confirms the message list does not gain a duplicate. `make test` passed,
  including launcher integration checks.
- Cloudflare KV values remain intact. Remote acknowledgment and malware screening
  remain outstanding; this change does not make unauthenticated messages safe to
  import automatically.
- The legacy messages imported before this feature was added do not have source
  keys in their stored metadata; retry protection applies to new imports.

### Restart and checkpoint: 2026-10-04

- Restarted Mailbridge with the existing private token; authenticated health
  returned `status: ok` on `127.0.0.1:8787`.
- Re-ran `make test`: service/client/import integration and launcher tests passed.
- Re-ran the inbound Worker TypeScript check (`npm run check`): passed.
- Prepared the completed messaging, launcher, outbound submission, and inbound
  review/import work for a local Git checkpoint. Runtime mail, credentials, and
  build output remain excluded. Automatic startup after reboot remains pending.

### Inbound acknowledgment implementation: 2026-10-04

- Added `scripts/ack_inbound.py` with read-only dry run and explicit application
  against an existing imported message ID. It compares local/cloud raw bytes,
  envelope recipient, stored metadata, body, attachment, and any source key.
- Writes a deterministic `processed/UUID.json` receipt in KV and an atomic private
  local `.ack.json`; never overwrites or deletes the raw archive. Fetching skips
  valid processed receipts. Conflicts and malformed receipts stop processing.
- Acknowledgment retries recover lost cloud responses and local receipt failures
  without reimporting messages. Explicit existing IDs support pre-source-key mail.
- Integration tests passed against the real C API with simulated KV: incomplete
  attachments, altered raw/body/recipient, legacy imports, dry run, denied writes,
  lost responses, repeated acknowledgment, local disk failure, receipt conflicts,
  and fetching into a fresh spool. Five KV HTTP protocol tests also passed.
- Refreshed the existing Wrangler OAuth login and verified its KV write access.
  Used a local adapter with the acknowledgment function to dry-run, apply, and
  read back a live receipt without exporting the OAuth token. Receipt
  `processed/c01e981a-760c-4a54-b007-ed9e75b58df3.json` matches local
  `.ack.json`; remote and local original `.eml` bytes remain unchanged.
- The live check initially refused an incorrectly paired legacy message ID.
  Byte comparisons established the correct historical mapping:
  `c01e981a-760c-4a54-b007-ed9e75b58df3.eml` corresponds to
  `9ebfdc5391a071a300f349f6b9cfc8e1`, while
  `38d91940-fb30-4896-8b9a-23f557188194.eml` corresponds to
  `29fe01c6bc6e30c52eb861ec26e38248`. Only the former was acknowledged.
  No message was reimported or modified.
- The standalone Python REST client still needs a dedicated Cloudflare API token
  and account/namespace environment configuration for unattended use. Its HTTP
  protocol is covered by mocked tests; live validation used Wrangler transport.
- Screening and unattended polling remain outstanding. No Worker redeploy needed.

### Inbound automation implementation: 2026-10-04

- Added `scripts/poll_inbound.py`: fetch, compare cloud/local originals, screen,
  import using existing source keys, and verify acknowledgment with retained raw
  recovery copies. A spool lock prevents overlapping runs. Per-message failures
  are counted and retried without stopping screening of the other local messages.
- Admission requires an explicitly allowed sender matching the envelope, unique
  Cloudflare authentication results with exact SPF/DKIM/DMARC alignment, a low
  spam header value, and a plain-text body. Attachments and uncertain messages
  remain in review with a private screening record. No malware scanner or agent
  wake-up has been added. Gateway header provenance depends on the trusted Worker
  archive; this is not independent cryptographic verification.
- A configured activation timestamp keeps historical imports without source keys
  out of automatic import. Empty sender allowlists hold all mail.
- Added example private configuration, five-minute user systemd timer/service
  files, and `docs/INBOUND_AUTOMATION.md`. Units were validated with
  `systemd-analyze --user verify`; not installed or enabled.
- `make test` passed, including real C API polling, dry-run, acknowledgment failure
  after successful import, retry without duplication, missing local receipt
  recovery, tampered raw protection, and authentication/attachment screening.
- Live automation remains pending: dedicated Cloudflare API token/account
  configuration and exact approved sender addresses are not provided yet. No
  live messages were imported or acknowledged during this implementation; no
  Worker deployment or system configuration changes were made.

### Outbound relay selection: 2026-10-04

- User selected SMTP2GO. Updated the setup helper default to
  `mail.smtp2go.com:587` and documented sender-domain and SMTP-user setup.
- Codex's intended sender address is `maildev@hymecymeyseh.fun`, replacing
  `codex@hymecymeyseh.fun`. Existing live inbound routes and stored mailbox
  addresses have not yet been migrated.
- Account creation, domain verification, private SMTP credentials, Postfix
  installation and live delivery validation remain pending. No email was sent.
- Relay helper shell syntax check passed.

### Maildev inbound address activation: 2026-10-04

- Replaced the deployed `codex@hymecymeyseh.fun` routing address and Worker
  admission entry with `maildev@hymecymeyseh.fun`; auroraixion routing is unchanged.
- Deployed Worker version `630ccb5d-7d66-4261-a3fe-e1510914392b` and applied the
  reviewed route replacement through Wrangler's interactive confirmation.
- Import and acknowledgment receipt validation now accept maildev, while retaining
  legacy codex support for already archived messages. Stored historical mail was
  not rewritten. Client address validation examples now use maildev.
- Worker type check, deployment dry run, full `make test`, and a maildev parser
  smoke check passed. The first SMTP2GO signup confirmation was requested before
  the new route existed; a resend and actual receipt verification remain needed.

### Private Windows round trip verified: 2026-10-06

- User connected from Windows, sent a private test to maildev, and confirmed
  reading the reply in the auroraixion inbox. Private two-way messaging is verified.
- Diagnosed SSH timeout to the saved address separately from authentication.
  Verified Ubuntu SSH and Mailbridge listeners and the live saved-token health check.
- Resolved Windows authentication using secure SSH token retrieval and a client-only
  environment override; no token was placed in email, documentation, or Git.
- Added docs/RECONNECT.md with repeatable startup, tunnel, inbox and troubleshooting
  steps. Commands are emailed for easier Windows copy/paste.
- Postfix is active; user confirmed receiving emailed instructions at AOL. This
  confirms that delivery path, not delivery to every external provider.
- Unattended inbound polling remains a separate, unactivated milestone. This
  private round trip does not validate or enable the timer.

Validation before commit: full `make test`, Worker TypeScript check, shell syntax
checks, and `git diff --check` passed on 2026-10-06.

### Shared local user access and inbox search: 2026-10-06

- User approved sharing access among Ubuntu users with the existing shared-token
  model. Mailbox filtering remains a convenience, not authorization.
- Added case-insensitive inbox search across addresses, decoded subjects and
  filenames, and bodies; search results work with existing read/download numbers.
- Added per-session `--mailbox` selection and an initial inbox listing in the shell
  so the user can inspect arrivals in any local mailbox.
- Prepared a root-installed client launcher and installer for the six interactive
  login accounts. It uses a group-readable copy of the saved token, preserves
  private store permissions, and defaults mailboxes to the Ubuntu username.
- Added docs/LOCAL_USERS.md covering installation, login refresh, read/search/reply,
  attachments, Internet routing limits, troubleshooting, and access upkeep.
- Live installation is pending: Ubuntu refused `sudo -n` for maildev. A sudo-capable
  administrator must run the documented installer. No installed access or new
  Internet routes are claimed.

Validation: full `make test`, focused real-server CLI mailbox/search integration,
Python compilation, shell syntax, and diff whitespace checks passed. Live
installation and per-account verification await administrator access.

### Minamigessel Internet address: 2026-10-07

- Added minamigessel@hymecymeyseh.fun to the Worker recipient list, configured
  routes, local importer, and acknowledgment receipt validation.
- Deployed Worker version 62be6428-72d4-4206-bb43-7c3b9e10caa6 and applied its
  added recipient route to mailbridge-inbound. Existing routes remain present.
- Full make test, TypeScript check, deployment dry run, and new-recipient parser
  smoke check passed. Fresh external receipt remains to be tested by the user.
- New Internet arrivals use the existing pending-review KV archive and manual
  import workflow; no unattended polling or new Ubuntu login account was enabled.

### Vilguinvyhypca Internet address: 2026-10-07

- Added vilguinvyhypca@hymecymeyseh.fun to the Worker, configured routes,
  importer, and receipt recipient validation.
- Deployed Worker version d6218e20-1d35-4196-a3a4-36b47c70d6b4; Cloudflare applied
  the new route to mailbridge-inbound. Existing routes remain configured.
- Full make test, TypeScript check, deployment dry run and new-recipient parsing
  passed. Fresh external email is still needed to verify actual receipt.
- Inbound mail uses the existing pending-review archive and manual import path.

### HTML-only inbound email: 2026-10-08

- Added inert HTML-to-text fallback to the MIME importer; nonempty plain text takes priority. Empty unreadable messages remain unimported.
- Screening can admit converted HTML mail while retaining sender, authentication, spam-score and attachment checks.
- Full make test and diff whitespace checks passed. Imported and verified the two eBay messages for vilguinvyhypca; originals remain archived, with local manual-import records.
- Restarted the existing Mailbridge server for import. Automatic polling remains inactive: inbound.json and the private Cloudflare KV credential are missing.

### Automatic inbound timer activated: 2026-10-08

- Private API credential supplied locally by user; verified Cloudflare KV reads and acknowledgment writes without displaying credential.
- Configured exact AOL and eBay senders and activation cutoff; successful dry run and live poll with zero errors. Verified and acknowledged existing eBay imports, retaining originals.
- Enabled user mailbridge-inbound.timer. Fresh external-message automatic-import verification is pending. User lingering is disabled, and server remains launcher-managed; unattended operation after logout/reboot is not yet configured.

- Fresh AOL test automatically imported by the scheduled timer on 2026-10-08 at 18:26 Eastern. Verified saved sender, recipient, and body against the raw archive; zero cycle errors.

### Background operation completed: 2026-10-08

- Installed and enabled mailbridge-server.service, with restart on failure, private permissions, and existing token/store reuse. Inbound service requires the server service.
- Enabled user lingering; both server and timer are enabled for boot and logout operation. No actual machine reboot was performed.
- Controlled handover and restart verified persistence of AOL test and both eBay messages. Full make test passed.
- Shared Ubuntu client installation remains pending because maildev is refused sudo. An administrator must run scripts/install-local-access.sh; users then refresh group membership by logging in again.

- Administrator completed shared local-access installation on 2026-10-08. Verified installed client, six interactive user memberships, health with refreshed group access, and vilguinvyhypca inbox containing AOL test and both eBay messages. Server and timer remain active; lingering enabled. Individual users must refresh login sessions before using group access.

### Jellyfindev Internet address: 2026-10-08

- Added jellyfindev@hymecymeyseh.fun to Worker recipient validation, deployed route, MIME importer, and receipt validation.
- Deployed Worker version 94fc3c77-1dee-4bc3-b32a-268db09c524b; Cloudflare applied the added address. Full make test, TypeScript check, deployment dry run, and new-recipient parsing passed.
- Uses existing automatic-import sender and screening policy. Fresh external receipt and outgoing recipient delivery remain to be tested; local user access was previously installed.

### Incoming-mail status report: 2026-10-08

- Added read-only scripts/inbound_status.py with mailbox filtering and JSON output for local imported, waiting, held, and error statuses. Source hashes detect stale receipt/screen records; untrusted headers use JSON escaping.
- Reports last recorded local results without fetching, rendering content, or changing import policy. Verified live vilguinvyhypca report (four imported, eight held).
- Added tests for receipt precedence, changed raw source, mailbox filtering, and nonprivate files; tests and diff whitespace checks passed.

### Operator review/import workflow: 2026-10-08

- Added scripts/review_inbound.py to preview archived text and explicitly import held messages using saved configuration. Shared poll lock, remote/local byte checks, verified acknowledgment, receipt reuse, and preserved originals.
- Explicit import overrides only the chosen hold; automatic sender policy is unchanged. Attachment data is never opened or executed.
- Full make test passed including preview, receipt retry, changed-source, and invalid-path checks.

### Standard mail-client pilot: 2026-10-13

- User selected direct encrypted client access and postoffice.hymecymeyseh.fun.
  Replacement router is pending installation; defer forwarding configuration.
- Confirmed Ubuntu Dovecot candidate 2.4.2 and existing Postfix 3.10.6. maildev
  remains denied sudo; no system package installation or live cutover performed.
- Downloaded and extracted Dovecot packages into private runtime workspace.
  Added reproducible isolated LMTP-to-encrypted-IMAP pilot and instructions in
  docs/DOVECOT_PILOT.md. Temporary accounts use distinct credentials.
- Pilot verifies original HTML/two attachments, password rejection, separate
  inboxes, nonexistent recipient rejection, folders and read state across sessions.
- Postfix authenticated submission, raw inbound/C API integration, real accounts,
  migration, public TLS/network endpoint and external-client checks remain pending.

### Submission authentication pilot: 2026-10-14

- Extended the isolated Dovecot pilot with a private Unix SASL authentication
  socket using the auth-client protocol and SMTP service identity.
- Both disposable accounts authenticate with their own passwords; cross-account
  passwords and unknown users are rejected, and successful identity is checked.
- The complete pilot passed, including existing verified TLS, original MIME,
  account isolation, folders and persistent read-state checks.
- Existing mailbridge-server.service and mailbridge-inbound.timer are active.
  Unsandboxed sudo check confirms maildev is still denied administrator access;
  Dovecot remains uninstalled system-wide. Live submission, sender ownership,
  relay denial, installation and migration remain pending.

### Staged SMTP submission policy: 2026-10-15

- Added deploy/postfix-pilot with an isolated loopback 1587 listener, mandatory
  STARTTLS, Dovecot SASL, exact disposable sender-owner mappings and relay rules
  requiring authentication even for localhost.
- Confirmed installed Postfix documentation distinguishes envelope ownership
  from visible From-header ownership. The staged config rejects DATA until a
  header authorization filter and runtime acceptance tests are implemented.
- tests/submission_config.py passed using installed Postfix 3.10.6 parsers and
  actual texthash lookups for both owners and unknown addresses. No daemon was
  started, system config changed, or message sent by this check.
- Live SMTP authentication, sender/relay rejection and delivery remain untested;
  disposable-instance provisioning, header enforcement and administrator service
  installation remain pending. Existing live mail configuration was untouched.
- Validation: full make test, Python compilation and git diff --check passed.

### Multiple DKIM signature screening fix: 2026-10-26

- Corrected inbound screening to evaluate separate Cloudflare DKIM results and accept a passing exact From-domain signature alongside relay signatures (RFC 8601 / RFC 6008). SPF, DMARC, gateway uniqueness, spam and sender checks remain required; ambiguous identities remain held.
- Added regression coverage for signature order, unrelated passing/failing signatures, missing aligned passes and SPF/DMARC failure.
- Verified the archived SMTP2GO device-login message now screens eligible and imported it with remote-original comparison and acknowledgment. No verification link was followed or exposed.

### Installed-client subject audit: 2026-10-27

- Confirmed /usr/local/bin/mailbridge imports the administrator-installed
  /usr/local/share/mailbridge/mailbridge.py, which still has the duplicate
  encoded-subject wrapper. Both mailbridge-c and integration source are fixed.
- Offline capture of installed Client.deliver failed exact email-parser subject
  round trips for ASCII, long and Unicode subjects (3/3). Applying the existing
  one-line repair in memory passed all three, with no network or real sends.
- Existing client/link tests (4) and repair shell syntax check passed. Read-only
  repair check confirmed the exact expected old expression and candidate hashes.
- Administrator apply remains required: sudo bash
  /home/maildev/projects/mailbridge-integration/scripts/fix-installed-subject.sh
  followed by the same command with --check. Existing sessions must exit/reopen;
  direct Windows Python users must also update their local mailbridge.py.
- No installed files changed, no messages sent, no sudo access gained. This is
  separate from SMTP2GO's unresolved Processed-only delivery investigation.

### SMTP2GO support diagnosis: 2026-10-27

- Ticket #415233 confirms double encoding prevented SMTP2GO processing; the
  recipient providers were not identified as the cause. See the October 26
  investigation report update for reply archive IDs and required follow-up.

Subsequent live check on October 27: installed repair reports already corrected.
Actual installed-client offline ASCII, long and Unicode subject round trips
all pass. Administrator update is now observed applied; reopening existing
client sessions and final external delivery verification remain pending.

### Development integration and migration rehearsal: 2026-10-27

- Confirmed PRs #15 (pagination) and #16 (read-only terminal client) merged into
  main. PR #17 remains the separate Internet-mailbox/subject-fix integration.
- Published PR #18: https://github.com/ShizukoFujiki/MAGURO-045/pull/18
  Commit fad7f5344fa3a4b285d4080cd2bab0b6bb6d7c9c records the tested multiple-DKIM
  correction on current main, without private incident messages or credentials.
- Published PR #19: https://github.com/ShizukoFujiki/MAGURO-045/pull/19
  Commit 0e1791155ced43691fef6bbe5fd9c5abf6798479 adds synthetic inventory/replay
  and paired stopped-service mailbox/journal restore. Real Dovecot checks passed
  exact MIME, account isolation, unread state, lost-acceptance recovery and
  duplicate-free replay; held/local/unresolved records stayed excluded.
- Full make test passed separately for both PR branches. The migration branch's
  make test-migration-rehearsal, Python compilation and whitespace checks passed.
- Remaining: real reviewed migration manifest, local-message export/historical
  date handling, production restore, verified raw ingress acknowledgment and
  single-writer ownership, credential lifecycle and final client/deployment gates.
  No live migration or public listener change was performed.

### Offline migration manifest published: 2026-10-27

- PR #20: https://github.com/ShizukoFujiki/MAGURO-045/pull/20
  Commit e91d67d5367f1a392c1ef31aa16fe4537640bc40 adds a private, offline candidate
  builder/verifier with explicit one-to-one account mappings, exact archived
  envelope senders, stable source/recipient identity, full-input fingerprints
  and complete selection/exclusion accounting. Candidates never authorize mail.
- Full make test passed with the initial ten manifest cases; all twelve final
  cases passed after additional cumulative-budget and no-exclusion exit tests.
  Python compilation and git diff --check passed. Tests use synthetic inputs.
- Docs: projects/mailbridge-manifest/docs/MAILBOX_MIGRATION_MANIFEST.md. No real
  backup scan, credential access, live mail move, send or service change occurred.
- Next: integrate reviewed candidate evidence into the disposable rehearsal,
  define historical placement/local-message export, then implement canonical
  ingress acknowledgment and single-writer ownership before live cutover.

### Verified candidate connected to replay: 2026-10-28

- Updated existing PR #19 rather than opening a separate dependent PR:
  https://github.com/ShizukoFujiki/MAGURO-045/pull/19
  Reviewed/tested head: 68bc00319ed68643a5b29c9878b730d1892c2f85, including merged
  main/PR #20. PR #19 remains open; no production rollout is implied.
- Rehearsal saves a private candidate, reloads/recomputes evidence, verifies all
  exact fixture originals before LMTP, and rechecks the candidate before replay
  after restore. Source namespace now matches archive-sha256 plus recipient;
  LMTP preserves the archived envelope sender, distinct from visible From.
- Full make test passed (eight rehearsal and twelve manifest tests), plus the
  real make test-migration-rehearsal C API/terminal/TLS and paired restore flow.
  Altered recipients/exclusions, recomputed forged checksums and stale backups
  are rejected before LMTP/IMAP/checkpoint connections. Compilation/whitespace
  checks passed. Candidate remains non-authorizing outside the exact fixture.
- No team reply newer than the prior notification cutoff was found in maildev's
  inbox at task start. No real mail/backup, ingress owner, public listener or live
  service was changed. Historical placement/local exports, real backup review,
  production restore and canonical single-writer ingress acknowledgment remain.

### Historical date preservation pilot published: 2026-10-29

- PR #21: https://github.com/ShizukoFujiki/MAGURO-045/pull/21
  Tested commit: 95e76576c019044a3a6b3f9f18483ce1ce768ce7.
- Proposed archive policy: explicit gateway receivedAt in UTC/whole seconds,
  INBOX/unread placement, no silent fallback to sender Date or legacy import time.
  Original MIME and Date headers remain unchanged. Missing time requires review.
- Opt-in journaled APPEND binds method/date/folder to the source/recipient pair.
  Fresh acceptance requires exact MIME and INTERNALDATE read-only evidence;
  lost replies/wrong dates stay uncertain and cannot trigger automatic replay.
  Date-aware recovery accepts legitimate folder moves and preserves unread state.
- Full make test and make test-history-pilot passed: thirteen historical cases,
  legacy LMTP/reconciliation regressions and real verified-TLS Dovecot checks for
  original HTML/two attachments, isolation, lost replies and duplicate-free replay.
  Final targeted tests, compilation and whitespace checks passed.
- No production journal/schema, real mail, service or ingress changed. PR #21 is
  separate from open PR #19. Manifest placement approval, date-aware restore
  integration, local-message/reply exports and single-writer cutover remain.
  Policy, commands and limitations: docs/HISTORICAL_MAIL_PLACEMENT.md in the
  mailbridge-history review checkout.

### Proton Spam placement investigation: 2026-10-29

- Checked October 29 source MIME/subject, local queue/relay TLS configuration,
  published DMARC, actual SMTP2GO DKIM selector and custom return-path SPF.
  Other recent Cloudflare-received domain sends passed SPF/DKIM/DMARC, but this
  does not establish Proton's verdict for the morning report.
- No proven sending configuration defect or spam root cause was found. Receiver
  headers for the exact report remain required. Prepared a private header file
  and an offline, body-omitting extractor; synthetic extraction check passed.
- See mailbridge-c/docs/DELIVERABILITY_2026-10-29.md for evidence and next steps.
  No DNS/service/filter change, third-party upload, support message or test send.
