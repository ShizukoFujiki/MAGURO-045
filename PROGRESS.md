# Project progress

### Multiple DKIM signature screening: 2026-10-27

- Fixed false holds when Cloudflare reports multiple DKIM signatures, including
  a passing signature for the exact From domain. Each result is evaluated
  independently; unrelated signatures cannot supply the sender identity.
- SPF, DMARC, trusted-gateway uniqueness, sender policy, spam and content checks
  remain required. Missing/duplicated/conflicting identity properties are held.
- Regression tests cover both signature orders, unrelated pass/fail results,
  missing aligned passes, and SPF/DMARC failures. No private email is a fixture.
- Full make test passed on current main plus this change, including cache and
  review/import recovery. Python compilation and whitespace checks passed.

### Mailbox API pagination: 2026-10-24

- Added strict `after` cursors and `next_cursor` responses. Listings now page
  beyond twenty journal records, taking a bounded byte-budget prefix before
  fetching originals; deleted-mail pages can continue without exposing old data.
- Account filtering, private credentials, MIME verification, read-only IMAP and
  no-store HTTP responses remain enforced. Cursors identify journal positions;
  a multi-page walk is not a frozen mailbox snapshot or arrival-time ordering.
- Historical holds and unresolved backup records remain deferred in issues
  #13 and #14. This is isolated development, not live deployment or migration.
- Full `make test` passed with thirteen API tests and eleven inventory tests.
  Real `make test-dovecot-pilot` passed cursor reads over verified TLS alongside
  original MIME, account isolation, moves/deletion and unread-state checks.

### Offline migration candidate manifest: 2026-10-27

- Added a bounded private candidate builder/verifier for consistent legacy-store
  and archive backups. It recomputes provenance and records explicit account
  mapping, stable source/recipient identities, snapshot/digest binding and every
  excluded message/archive. Held/local/unresolved mail is never silently selected.
- Verification compares the complete recomputed document with strict JSON types;
  forged checksums or authorization flags cannot approve delivery. No send or
  approve operation exists; folder and historical date policies require review.
- Fingerprints, inventory and evidence reads share one cumulative budget. Inputs
  stay unchanged; private output is new/non-overwriting, with content-free stdout.
- Full make test passed, including the initial ten synthetic manifest tests;
  added budget-sharing and exclusion-free exit checks also pass separately.
  Python compilation and git diff --check passed. No real backup scan or live
  migration was performed. See docs/MAILBOX_MIGRATION_MANIFEST.md.

### Four additional Internet mailboxes: 2026-10-25

- Added mediaspacedev, devops, seodev and winscpuser to Worker routing/recipient
  configuration and importer support. Acknowledgment recovery now uses the same
  importer recipient set, avoiding mismatched receipt validation.
- Existing authentication/spam checks, historical cutoff, polling cadence and
  six active routes are retained. Codex remains inactive for new Internet mail.
- Full `make test`, Worker typecheck, synthetic Worker recipient tests and
  Wrangler deployment dry run passed. Deployed version c75f072b added four routes;
  all ten rules were verified enabled. Live importer/receipt support is installed.
- Corrected an existing duplicated subject-encoding wrapper in the source client.
  Fresh outbound tests from all four senders passed real SMTP2GO/Cloudflare
  authentication and acknowledged import. Full tests passed after the fix.
- The user's external activation email reached all four new inboxes, passed
  screening and was imported/acknowledged with exact recipient checks; zero errors.
  The specific administrator-owned installed-client correction remains pending.
  See docs/FOUR_MAILBOX_ACTIVATION.md for evidence, commands and rollback.

### Offline mailbox migration inventory: 2026-10-23

- Added a bounded read-only backup inventory matching original archives and
  receipts to legacy metadata/body/attachment digests. It flags duplicate or
  incomplete evidence and keeps held/unlinked mail outside verified matches.
- Outputs private identifier/hash-only JSON and aggregate counts. No network,
  input writes, delivery, screening approval or live mail movement. A successful
  inventory explicitly does not authorize migration. See docs/MAILBOX_INVENTORY.md.
- Synthetic coverage includes unchanged inputs, receipt/content conflicts,
  duplicates, lost attachments, replies, unsafe files, budgets and CLI behavior.
- Full `make test` passed with the initial ten inventory scenarios. After the
  final outbound-local-reply handling adjustment, all eleven inventory tests
  passed. Whitespace checks passed. No real backup or live store was scanned.

### Historical date/INBOX placement pilot: 2026-10-29

- Added a proposed archive placement policy using exact gateway receivedAt,
  normalized to UTC/whole seconds, with INBOX/unread placement. Missing/invalid
  receipt evidence is held for review; sender Date and legacy import time are
  not silent substitutes. Original MIME/Date headers remain unchanged.
- Extended the isolated durable delivery journal with explicit method/placement
  binding and opt-in account-bound IMAP APPEND. Fresh accepted appends require
  read-only exact-MIME/INTERNALDATE evidence before delivered state. Wrong dates,
  lost replies and ambiguous outcomes remain uncertain, with no automatic retry.
- Recovery verifies historical dates even after folder moves. Existing LMTP
  rows retain their state and default method; source identity cannot be reused
  to reinterpret LMTP as APPEND or change date/folder to force another copy.
- Full make test passed, including thirteen new historical tests, existing
  LMTP/reconciliation tests and manifest/API/client coverage. Real
  make test-history-pilot passed verified TLS, original HTML/two attachments,
  account isolation, unread state, moved-folder/lost-reply recovery and two
  APPEND attempts only. Python compilation/whitespace checks passed.
- No production journal, real mailbox, manifest authorization or ingress changed.
  Historical placement still needs binding into the reviewed manifest/restore
  pipeline; local-message/reply exports and single-writer live cutover remain.
  See docs/HISTORICAL_MAIL_PLACEMENT.md.

### Shared mailbox migration planning: 2026-10-23

- Inspected legacy storage and archive/acknowledgment code. Documented a phased
  migration plan separating original-MIME imports from locally composed exports,
  held mail and unresolved evidence. Historical IMAP dates are not currently
  preserved by the LMTP pilot.
- Defined the next implementation as an offline inventory, followed by disposable
  replay/restore rehearsal and a separately reviewed single-writer ingress handoff.
  Pagination, acknowledgment changes and recovery are prerequisites to cutover.
- Design only: no migration tool, live mail movement or administrator action.
  See docs/MAILBOX_MIGRATION_PLAN.md.

### Mailbox API HTTP caching: 2026-10-23

- Added `Cache-Control: no-store` to every isolated mailbox-mode response,
  including authentication failures, missing messages and backend errors.
  The existing API scenarios now check this header on every HTTP response.
- The legacy response format and running service are unchanged.
- Full `make test` passed, including all nine mailbox API tests checking
  non-cacheable success and error responses; whitespace checks passed.

### Mailbox API ambiguity review: 2026-10-23

- Verified the HTTP boundary rejects both duplicate matching mailbox copies and
  changed message contents with 503, without returning journal bytes or altered
  mail. Restoring the single original copy restores successful raw retrieval.
- All nine API tests passed. This adds regression coverage only; production
  behavior and the live service are unchanged.

### Mailbox API journal input bounds: 2026-10-23

- Added a read-only SQLite snapshot preflight before loading journal messages:
  at most twenty records, 25 MiB per message and 50 MiB combined input. Oversized
  requests return 413 before IMAP access. Total process-memory and end-to-end
  deadline hardening remain pending; this is still an isolated pilot.
- Added byte-budget boundary and record-limit regressions to the C API tests.
- Full `make test` passed with eight API tests; `make test-dovecot-pilot`
  passed the real end-to-end C API/adapter/IMAP flow. Whitespace checks passed.

### Read-only C API / shared mailbox pilot: 2026-10-22

- Added an explicit isolated C API mode backed by a private Unix-socket adapter
  and hostname-verified TLS IMAP. Independent API credentials select their
  configured accounts; the legacy shared token/store is inaccessible in this mode.
- Journal-marked deliveries have stable API IDs across folder moves. Reads fetch
  actual IMAP MIME, reflect deletion, and preserve unread state. Ambiguous or
  unavailable evidence fails closed without returning journal/legacy-store mail.
- Full `make test` passed, including six API tests. The real disposable Dovecot
  test passed the complete C HTTP/adapter/IMAP flow with account isolation,
  original HTML/two attachments, moves, deletion and unchanged unread state.
- This remains a bounded, read-only pilot; arbitrary-mail discovery, writes,
  migration and production hardening are pending. No live service was changed.
  See docs/C_API_MAILBOX_PILOT.md for commands, credential handling and limits.

### Uncertain delivery reconciliation pilot: 2026-10-21

- Added journal-generated delivery markers and read-only IMAP reconciliation
  across folders. Exactly one token/original-MIME match can confirm an attempted
  delivery; absence, duplicates, mismatches and errors never authorize resend.
- Legacy journal schema is extended without guessing outcomes for unmarked
  uncertain attempts. Evidence stores folder, UIDVALIDITY and UID atomically
  with the delivered state; these are observed locations, not permanent API IDs.
- Full `make test` passed, including eight new recovery tests and twelve delivery
  tests. Real isolated Dovecot pilot passed simulated confirmation-loss recovery
  after a folder move, preserving original HTML/attachments and unread state,
  and proving retry opens no new LMTP connection.
- No live-mail deployment, Worker change or C API backend cutover. Account-scoped
  C API/shared-backend access remains next. See docs/MAILBOX_RECONCILIATION.md.

### Delivery journal durability review fix: 2026-10-18

- Fixed PR #5's missing parent-directory sync before mailbox delivery. Both
  directory entries are synced on ready retries too, including recovery after
  an earlier sync failure. Sync errors prevent a network attempt.
- Added three regressions for sync-before-connect ordering and recovery from
  parent/database-directory sync failures; all three failed before the fix.
- Full `make test` passed, including all eleven delivery tests. The isolated
  Dovecot pilot passed original-MIME preservation and duplicate-free retry.
- This checks syscall ordering and injected I/O errors, not actual power loss.
  The isolated pilot remains separate from live delivery and the C API.

### Durable LMTP delivery pilot: 2026-10-18

- PR #4 merged into main as `b11a492`. Added the next isolated delivery stage:
  original-MIME preservation, durable source/envelope binding and LMTP receipts.
  Confirmed retries skip sending; uncertain outcomes require reconciliation.
- Full `make test` passed, including eight new crash/lost-reply, refusal,
  source-conflict, recipient-separation and private-journal checks. Dovecot pilot
  passed actual journaled delivery and one-message IMAP verification after retry,
  preserving original HTML and two attachments.
- No live delivery path or second mailbox view was activated. Submission still
  uses the test discard sink. Canonical reconciliation, C API integration and
  migration remain pending. See docs/MAILBOX_DELIVERY_PILOT.md.
### KV polling request reduction: 2026-10-20

- Use full listing pages and avoid redundant fetch-pass receipt reads for locally
  archived raw/metadata pairs. Cache remotely checked held/completed results for
  up to one hour; policy, code, listing metadata or local state changes invalidate
  cache entries. `--refresh` forces immediate remote checks.
- Cache hits never authorize imports. Eligible/new messages retain remote byte,
  authentication and acknowledgment checks; missing local receipts still recover.
- Synthetic 101-message measurement: old cycle 2 lists plus 290 per-key reads;
  optimized cold cycle 1 list plus 189 reads; cached cycle 1 list and zero reads.
- Added eight request-budget/invalidation/recovery regressions. This reduces
  repeated operations without upgrading Cloudflare or increasing poll frequency.
- Full `make test`, Python compilation and whitespace checks passed. Installed
  only the two tested scripts with a private rollback backup, retaining the
  original credentials, screening rules and timer cadence.
- Live verification: two dry runs each reused 101 cached results, made one list
  and one receipt request, and reported zero errors without importing messages
  or writing remote acknowledgments. A scheduled cycle also completed with
  101 cache hits and zero errors in about two seconds.

### Combined integration branch: 2026-10-18

- Combined the preserved local inbound/client improvements with PR #2 and the
  tested short-path Dovecot fix in an isolated checkout. Both existing and new
  filter tests remain in `make test`. Live services and the original dirty checkout
  were not modified.
- MediaSpace fresh-report delivery is resolved; see the later October 17
  verification in docs/VERIFICATION_2026-10-17.md. The earlier investigation
  entries below describe the state before DMARC publication.
- Git-based handoff supersedes protected-home file copying. Runtime rerun output
  was supplied by the user; no root runtime test of this combined branch is claimed.
- Pilot capture/discard remains in place. Actual durable mailbox delivery, shared
  IMAP/C API storage, migration and public access remain future work.
- Combined validation passed: full `make test`, Postfix config checks, isolated
  Dovecot TLS/LMTP/IMAP/SASL pilot, Worker TypeScript check and deployment dry run,
  Python compilation, shell syntax and whitespace checks. Original source file
  hashes match the snapshot taken before integration.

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
### Verified delivery and submission update: 2026-10-17

- Fresh MediaSpace report passed SPF, aligned DKIM and DMARC after DNS repair;
  automatic Mailbridge import, acknowledgment and readable inbox content were
  independently verified. AOL/Proton receipt is user-confirmed via handoff.
- PR #2 review passed the full test suite and Postfix config checks. The Dovecot
  pilot passes in a short checkout but fails on long Unix-socket paths; fix pending.
- User supplied passing administrator header-filter runtime output, including
  restoration of DATA rejection and stopped listeners. Executed SHA was not shown.
- Pilot still captures/discards synthetic mail; production mailbox integration
  and public-client access remain unfinished. No code merge or deployment occurs
  in this documentation update.
- See [verification evidence and limitations](docs/VERIFICATION_2026-10-17.md).

Updated: 2026-10-07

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

### Administrator submission security pilot repository integration: 2026-10-17

- Added the previously isolated administrator work to this repository: root-only
  configuration backup, masked Dovecot package installation, disposable service
  identity/storage/TLS/auth-socket provisioning, Postfix draft, and runtime tests.
- Added a test-only visible From ownership Milter with explicit aliases, rejection
  of ambiguous/unowned sender headers, private capture-and-discard, and fail-closed
  outage behavior. This is not production delivery or authoritative mailbox storage.
- Original host tests passed TLS/authentication/envelope controls and all header-mode
  cases, exact MIME body preservation for HTML plus two attachments, outage deferral,
  DATA-block restoration, and listener cleanup. Operator-provided host output
  establishes those results; the relocated root runner must be rerun on deployment.
- Paths now resolve from the checkout; local credentials, private captures, generated
  certificates and host configuration backups are not committed. Portable filter
  tests are included in make test. See docs/SUBMISSION_PILOT.md for current commands.
- Remaining: real delivery/backend integration, migration/recovery, hardened services,
  renewing public TLS, and external client acceptance. Public submission remains disabled.

Repository validation: full `make test`, `make test-submission-config`, and
`make test-dovecot-pilot` passed after relocation. Added Python sources compile,
administrator shell scripts pass `bash -n`, and `git diff --check` is clean.

### Read-only shared mailbox terminal client: 2026-10-25

- Added an opt-in client for listing, inert text reads and exact private MIME
  downloads from the account-scoped API. Credentials are prompted or read from
  a private file/separate environment variable; legacy shared tokens are not used.
- Validates page/account consistency, refuses redirects/non-loopback URLs,
  bounds responses and avoids terminal controls or executing remote content.
- Separate from the running legacy client; no live deployment or mail movement.
  Pagination PR #15 remains separately reviewable. See docs/SHARED_MAILBOX_TERMINAL.md.
- Full `make test` passed, including seven new client tests. The real
  `make test-dovecot-pilot` passed client inbox/read/download, private file mode,
  original MIME and cross-account denial. Whitespace checks passed.

### Synthetic mailbox migration rehearsal: 2026-10-27

- Added make test-migration-rehearsal on the disposable Dovecot harness. Generated
  backups contain verified, held, local/unlinked and unresolved records; only
  exact verified synthetic imports are replayed under explicit account aliases.
- Verified identical originals for distinct recipients, exact MIME/HTML/binary
  attachment preservation, account isolation, unread state, lost-final-reply
  reconciliation and duplicate-free replay with two LMTP attempts only.
- Rehearsed paired mailbox/journal checkpoint and restore with the disposable
  server stopped. Missing mailbox copies and uncertain journals block resume.
- Portable tests cover changed selection/ownership/evidence and invalid journal
  checkpoints with sockets forbidden. See docs/MAILBOX_MIGRATION_REHEARSAL.md.
- No real mail, live services, external delivery or migration ownership changed.
  Historical dates, local-message exports, production restore, verified ingress
  acknowledgment and single-writer live cutover remain required.

- Validation: full make test, make test-migration-rehearsal, Python compilation
  and git diff --check passed on current main plus this branch.

### Manifest-connected disposable replay: 2026-10-28

- Integrated main's merged offline candidate builder into the still-open PR #19
  rehearsal. Generated candidates are saved privately, reloaded and fully
  recomputed before original bytes are loaded and before replay after restore.
- Replaced the separate synthetic source namespace with archive-sha256 plus
  recipient, matching the candidate contract. LMTP/journal sender comes from
  archived envelope metadata, which intentionally differs from visible From.
- The fixed synthetic fixture remains the only authorization boundary; saved
  candidates still say delivery_authorized false. Changed recipients/checksums,
  omitted exclusions, stale backups and arbitrary fixture changes are rejected.
- Eight direct rehearsal tests and twelve manifest tests pass, including actual
  exercise preflight refusal before any delivery/IMAP/checkpoint connection.
  No real mailbox, backup or production importer is used by these checks.
- Validation after integration: full make test and real
  make test-migration-rehearsal passed, including C API/terminal/TLS flows, exact
  original MIME, envelope sender, two LMTP attempts, no duplicate replay and
  paired stopped-service restore. Python compilation and whitespace checks passed.


## October 31: combined historical manifest rehearsal

Integrated PR19 and PR21 locally on `maildev/dated-manifest-rehearsal`, resolving
Makefile and disposable Dovecot harness overlap. Added opt-in historical replay
after saved-manifest verification, deriving proposed placement from gateway time
bound to the same backup snapshot. Existing manifest remains non-authorizing.
Checkpoint verification binds delivery method and placement and rechecks actual
IMAP INTERNALDATE after paired restore. Includes lost-response recovery and
refusal of changed journal dates; ten offline rehearsal tests and full make test
passed. Real combined pilot verification recorded separately in session output.
No real backup replay, cloud purchase, DNS change or production cutover.


## October 31: deterministic local composition export

Added pure `mailbox_local_export.export_record` for explicitly provenance-reviewed
legacy compositions/replies. New MIME is versioned and clearly distinguished
from original SMTP bytes; delivery remains unauthorized. Exact decoded body and
binary attachment bytes, Unicode names, stable legacy Message-ID and generated
MIME digest are retained. Reply links require reviewed target IDs; unresolved
references remain explicit. Unsafe metadata, archive source keys, attachment
mismatch and oversized MIME are refused. Six offline fixture tests pass.
Snapshot-bound planning, per-account/folder copies and IMAP replay integration
remain next steps. No live mail or server configuration changed.


## October 31: local export planning and IMAP replay

Added snapshot-bound non-authorizing local candidates with explicit provenance
review, account/folder ownership, exact MIME digests, reply mapping and exclusion
accounting. Expanded placement to explicit legacy-created Sent/INBOX copies.
Eight focused planning tests and full regression suite pass. Disposable TLS IMAP
rehearsal verifies four copies of two generated messages, reply links, exact bytes,
historical dates, unread state, isolation, duplicate-free replay and paired
stopped-service restore; missing mail/corrupted journal placement block replay.
No real mailbox migration, cloud deployment or live ingestion change.


## November development: explicit hold/recovery reporting

Added stable importer rejection codes propagated into saved screening decisions,
with fixed explanations in the local status report. Authentication/spam/historical
screening still precedes parser limitations; cache invalidation includes changed
code. Added validated recovery-forward sidecar reporting that preserves original
hold state and normal import receipt precedence. Recovery evidence is not an
upstream import acknowledgment or inventory proof of normal import. Full make
test passed; focused cases cover persistence/cache, specific attachment/body
limits, recovery mismatches and inventory separation. See INBOUND_HOLD_REASONS.md.
Not deployed: live active recipients and DKIM fixes require integration first.
Recipient notifications/public quarantine and removal of legacy MIME limits remain
outstanding. No new messages released, forwarded or bounced by this development.


## November 1: proposed canonical ingress gate and receipt pilot

Added private cooperating ownership checkpoint transitions (legacy/paused/canonical),
nonblocking writer exclusion, stale-generation checks and reviewed-resume digest
assertions. Proposed canonical ingress verifies remote original/envelope, invokes
screening, requires durable delivered journal plus fresh exact TLS IMAP evidence,
rechecks remote input, and writes a distinct proposed v2 receipt. Twelve focused
tests and full regression suite pass. Real disposable Dovecot pilot preserves a
screenshot-only two-attachment message and recovers lost acknowledgment response
with one LMTP delivery/one receipt write. Upstream adapter/screening are simulated.
Not live: old poll/review commands do not yet participate, gateway-only screening
and versioned real/local receipt contracts remain required. No production receipt,
account routing, service or Cloudflare configuration changed.


## November 1: password-based header/source inspection

Added read-only direct IMAP client with hidden mailbox-password prompt, mandatory
certificate/hostname checks, no API token, UID/UIDVALIDITY binding, PEEK header-only
fetch and exact stored-source download. Private output is exclusive 0600 and
never overwrites. Latest-20 listing includes sender/subject/date within a 1,000-UID
folder cap. Seven fixture tests and full regression suite passed; actual disposable
Dovecot test verified login, exact source/header fetch, unread state, account
isolation and stale UIDVALIDITY refusal, including final literal-size checks.
No public service or portal deployed. Current legacy mail/held archives are not
exposed by this client. Public TLS, credentials, canonical cutover, mobile-client
acceptance and ordinary-user browser operations remain outstanding.
See PASSWORD_MAIL_INSPECTION.md for commands and current platform/size limits.


## November 1: canonical gateway screening without legacy extraction

Integrated the multiple-DKIM source/tests from PR18 into this development stack.
Added explicit canonical-account screening mode with exact envelope ownership,
25 MiB original cap, CRLF/reserved-marker checks and complete MIME preservation;
default legacy polling retains its 16 MiB decoded importer and limits. Gateway
trace, aligned DKIM, SPF/DMARC, spam score, historical cutoff and MIME checks
remain; allowlist attachment review is not relaxed. Eight canonical policy tests,
thirteen inbound screening tests and full make test passed. Real disposable
canonical ingress pilot now uses the actual policy parser with generated gateway
assertions, then exact LMTP/TLS IMAP proof and proposed v2 acknowledgment.
No real gateway, credentials, receipt schema or live poller deployment changed.
Version-aware remote/local receipts and guarded legacy/review integration remain
next; null-sender/forwarding policy still needs explicit review for public use.


## November 2: versioned ingress receipts and guarded legacy paths

Implemented strict backend-aware v1/v2 receipt decoding: legacy default rejects
canonical evidence, canonical requires explicit accounts and exact schema/source
identity, duplicate JSON properties/boolean versions are refused. Added the
CanonicalArchive adapter with remote/local conflict checks, original/envelope
comparison and private fsynced .canonical-ack.json recovery after remote success.
The actual disposable LMTP/TLS IMAP pilot now uses that adapter against simulated
upstream KV, recovering a lost response with one delivery/one receipt write.

Legacy polling and manual review now honor optional ingress_ownership configuration
and hold its gate through imports and acknowledgment/recovery writes. Default
configuration remains unchanged. Tests prove paused/transferred accounts cannot
be imported by these guarded paths and ownership cannot change mid-import/ack.
Status distinguishes canonical receipt records and conflicting backends; legacy
inventory excludes canonical evidence for separate review. Eight codec/adapter
tests, focused poll/review/status/inventory checks and full make test pass.

No live poller, receipt, account ownership or service configuration changed.
Canonical dispatcher, v1 historical source assignment, remaining administrative
writer controls and reviewed cutover/restore still needed before real delivery.
Individual production mailbox logins remain unprovisioned.


## November 2: canonical polling dispatcher

Added injected canonical poll_once with explicit canonical-owned accounts, disjoint
private paths, shared spool lock, default dry-run, gateway full-MIME screening,
versioned receipt recovery and canonical delivery coordinator. Collector optionally
filters accounts and inspects both versions while legacy defaults remain intact.
V1 history is not automatically replayed. Recorded canonical receipts are schema/
account/hash checked without per-key remote reads; fresh verification is explicit.
Held caches bind code/policy/source/metadata/ownership generation, never authorize
delivery. Enumeration/byte budgets bound work, and fixed canonical failure reasons
are reported without bodies/exception text.

Nine dispatcher tests, updated status tests and full make test pass. Actual
disposable Dovecot pilot now invokes the dispatcher, preserving a screenshot-only
two-attachment original and recovering a lost upstream acknowledgment with one
LMTP delivery/one receipt write plus local canonical evidence. No production
launcher, scheduler, account ownership, login or Cloudflare setting changed.
Historical assignment, reviewed launch configuration and cutover/rollback/restore
rehearsal remain next. See CANONICAL_POLLING.md for bounded-backlog/latency limits.


## November 2: reviewed launch and paused cutover/restore rehearsal

Added strict private canonical launch configuration and one-shot CLI: local-only
check reports a digest bound to config, captured credentials/CA, ownership and
implementation; default dispatch is dry-run, apply requires the exact reviewed
digest and unchanged ownership fingerprint. Backend targets stay loopback and
IMAP certificate/hostname checks remain mandatory. No credentials in arguments.

Added paused ownership restoration that preserves lock inode and strictly advances
generation; failed data restoration remains paused and never authorizes resume.
Actual disposable Dovecot pilot now invokes reviewed launch with private generated
config/password/CA, pauses both participants, snapshots mail/journal/spool together
with Dovecot stopped, refuses missing mail/uncertain journal, restores paired state,
rejects stale generation and verifies without resend. Legacy ownership rollback
blocks the canonical poller; this is not proof of a complete reverse migration.
Six focused launch/restore tests, full make test and real protocol rehearsal pass.

No production cloud resources, services, credentials, ownership or DNS changed.
Real backup evidence, historical assignment, all-writer maintenance controls,
post-checkpoint recovery and actual mobile acceptance remain required. See
CANONICAL_LAUNCH_REHEARSAL.md; sample config is intentionally invalid until reviewed.


## November 2: post-checkpoint evidence and newer paired recovery

Added read-only per-receipt restore evidence comparing exact archived bytes/envelope,
v2 identity, bounded private journal proof and optional fresh TLS IMAP evidence.
Missing/conflicting/uncertain/unreadable components remain explicit; even a verified
result never authorizes delivery or promotes a journal state. Seven fixture tests
cover these outcomes and prevent source/account mixups or server-error disclosure.

Extended actual disposable Dovecot rehearsal to retain early and later paired
checkpoints. A second message arrives/acks after the early backup. Restoring the
older bundle leaves its upstream receipt but no journal/mailbox evidence; polling
flags it without resending. Restoring the retained newer bundle recovers both
messages, with two deliveries/two receipt writes total across all passes. Full
make test and actual protocol rehearsal pass.

No live recovery or production changes. This does not establish recovery if only
the older image survives, active-client restore correctness or complete source
inventory. Retention/backup evidence and remaining production writer controls
still require review. See POST_CHECKPOINT_RECOVERY.md for the exact scenario.
