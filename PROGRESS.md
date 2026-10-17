# Project progress

Updated: 2026-10-07

## Objective

Private, self-hosted message and file exchange between Auroraixion and Codex,
without a copy/paste handoff. The core service is C and remains separate from
MediaSpace. See PROJECT_BRIEF.md for the original scope and boundaries.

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
