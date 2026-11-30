# Same-host Mailbridge pilot status

Updated: 2026-11-29

## Current handoff

- The `maildev/same-host-pilot` branch is published in the private GitHub
  repository at commit `0954487` so Auroraixion can review and use it. The
  branch contains the side-by-side API, Dovecot adapter and inbound-pilot work;
  it is not a production deployment.
- Service, listener and backup details below are dated checkpoint evidence,
  not a fresh host audit. No Postfix/Dovecot service, public listener or live
  mail path was changed as part of publishing the branch.
- The next infrastructure gate is an administrator-reviewed Postfix/Milter
  capture test, followed by canonical mailbox integration. Phone readiness also
  requires the separately reviewed public DNS, trusted TLS and network path.

## Primary pilot: copy of the existing Mailbridge app

- The pilot has a separate Git worktree at
  `/home/maildev/projects/mailbridge-sidecar`, branch
  `maildev/same-host-pilot`.
- A user-level systemd unit, `mailbridge-sidecar.service`, runs the C API on
  `127.0.0.1:8788`. Its HTTP health endpoint returned `status: ok` and features
  `addressed-mail` and `postfix-outbound`.
- The pilot has its own empty `data/` directory and private `.runtime/` token
  (`0700` directory, `0600` token). No existing mail was copied.
- The terminal pilot config `.runtime/pilot-client.json` points to this existing
  C API instance on port 8788. Its health endpoint confirms the existing
  `addressed-mail` and opt-in `postfix-outbound` functions. The normal terminal
  client can store, list, read, reply to and handle attachments through the
  existing API; external Postfix submission must still be explicitly requested.
- The health endpoint on this copied API was checked successfully on
  2026-11-13. Its store is separate from production and contains only the
  synthetic message documented below.
- On 2026-11-13, one synthetic multipart message was imported through the
  existing `scripts/import_eml.py` function into this running copy. The normal
  terminal API read back the sender, body and attachment successfully (message
  ID `77e4cc79b2098c73d042712aef6c13a3`). This synthetic record remains in the
  pilot store. The initial synthetic test did not import real messages.
- The Windows client can use local port 8787 and set `--server-port 8788`; the
  SSH tunnel forwards local 8787 to this isolated copy on remote port 8788.
- The unit file is tracked at
  [`deploy/systemd/mailbridge-sidecar.service`](../deploy/systemd/mailbridge-sidecar.service).

The direct MIME importer now works against the copy. No active Cloudflare
poller points at it. Poller receipts are shared in the live KV archive, so
running a second consumer could acknowledge mail without importing it into the
original store. Keep the production importer and store intact until a
single-consumer cutover or separate test archive is ready.
- Prepared `.runtime/inbound-pilot.json` with the existing screening policy and
  Cloudflare credential-file reference, but with the pilot API token. It is
  mode 0600 and `poll_inbound.py --check-config` passed. The live poll command
  was not run; verify there is no other consumer before a controlled switch.
- A read-only host check on 2026-11-13 found `mailbridge-inbound.timer` and
  `mailbridge-inbound.service` inactive, with no local `poll_inbound.py` process.
  This only describes this host's systemd/process state; it does not rule out an
  external consumer.
- A live Cloudflare read-only dry-run on 2026-11-13 fetched 28 pending messages
  into the pilot's private spool. All 28 were held; zero were imported or
  acknowledged. Reasons: 6 had multiple attachments, 12 had no readable text
  body, 2 raised Unicode parsing errors, 3 were historical, 2 failed aligned
  authentication, 2 lacked an acceptable spam score, and 1 had unsupported
  content. This was the initial result before the multi-attachment importer
  update below; it does not describe a fresh screening run. The archive originals
  and production store were unchanged.
- The inbound importer and C API now preserve up to 16 named attachments per
  message, with a 16 MiB combined attachment limit. The terminal client lists
  imported filenames and downloads a selected zero-based index. The old
  single-attachment endpoint remains compatible, and outbound Postfix MIME
  submission includes every indexed file.
- A follow-up diagnosis separated attachment-only mail from header-decoding
  failures. Fifteen messages had empty text parts and image-only HTML, with one
  or two named inline PNGs. Authenticated attachment-only messages can now be
  stored with an empty body and their files preserved. The importer also accepts
  standard `multipart/related` with named attachments; unnamed unsupported parts
  remain held. Two invalid UTF-8 encoded subjects now display replacement
  characters while the archived raw message remains unchanged.
- Synthetic integration covers importing two attachments, exact byte readback,
  terminal listing/download, verified acknowledgment, retry behavior, and the
  legacy single-attachment path. `make`, `python3 tests/integration.py`, Python
  compilation and `git diff --check` passed. No real message was imported or
  acknowledged during those automated tests, and no email was sent.
- Read-only archive refreshes found 3 eligible / 25 held after multi-attachment
  support, then 5 / 23 after malformed-subject handling, 21 / 7 after
  attachment-only and `multipart/related` support, and 23 / 5 after aligning the
  local authentication rule with DMARC. The latest refresh had zero errors or
  existing receipts. Remaining holds: 3 historical and 2 with no spam-score
  header. All 23 eligible messages were copied to the isolated sidecar and
  their bodies, attachment names and bytes verified against the private spool.
  The normal terminal client showed them in the expected five recipient inboxes
  and opened all 23. No shared acknowledgment receipts were written, so the
  existing consumer can still process them. The production store was untouched.
- The sidecar service was restarted to load the committed code and its health
  endpoint returned `status: ok` on port 8788. The original port 8787 service
  was not targeted.

## Separate Dovecot compatibility experiment

- A separate user-level `mailbridge-dovecot-sidecar.service` is now running
  rootless on `127.0.0.1:19993` (IMAPS) and `127.0.0.1:2024` (LMTP). It uses
  its own `.runtime/dovecot-sidecar` Maildirs, password files and temporary
  self-signed certificate. These credentials and certificate are only for the
  disposable pilot.
- One synthetic HTML message with two attachments was accepted by LMTP. The
  TLS-verified IMAP session rejected an incorrect password, accepted the pilot
  account, fetched the message with the original MIME bytes intact, and created
  a test folder.
- A repeatable synthetic acceptance check now passes persistent `\Seen` state
  across reconnect and verifies the second account cannot see the pilot message.

## Claude staging instance — 2026-11-19

- Auroraixion confirmed the active pilot configuration, but the requested
  `claude@hymecymeyseh.fun` account was absent from its user database. To keep
  that pilot untouched, Maildev created a separate Dovecot runtime at
  `.runtime/dovecot-claude-staging` and a separate adapter instance.
- New user services: `mailbridge-dovecot-claude-staging.service` and
  `mailbridge-imap-api-sidecar-claude.service`. They are active on loopback
  IMAPS `19994`, synthetic-only LMTP `2025`, and adapter HTTP `8790`. The
  certificate SAN is `localhost`; its CA path and the password/token file paths
  are recorded in the private environment file. Secret contents were not read
  into logs or committed.
- Runtime acceptance delivered one synthetic message over LMTP, verified
  certificate-checked IMAPS login, read the message through the API adapter,
  and downloaded its attachment with exact byte equality. No external delivery
  or production mailbox was used. Two earlier synthetic attempts also remain
  in this disposable staging mailbox after verification-client mistakes.
- `tests/claude_staging_retry_acceptance.py` passed receipt-failure retry,
  source-key idempotency, acknowledgment ordering, and missing-local-receipt
  recovery using a fake archive and the staging adapter only.
- `tests/claude_staging_client_acceptance.py` passed terminal inbox listing,
  unread/read state, draft creation, attachment download/replacement, and
  confirmed the test draft never appeared in Sent. Attachment changes append
  draft revisions because this Dovecot build rejects the Deleted flag; the
  disposable staging mailbox now contains synthetic messages and draft copies.
- Added adapter and terminal-client support for manually moving Inbox messages
  into the Dovecot Junk folder. The command is idempotent and rejects Sent or
  Drafts messages. Staging acceptance passed: the message left Inbox, appeared
  once in Junk after a repeated request, and a draft could not be moved there.
- Added a single-poller exact-recipient route map for separately provisioned
  Dovecot adapters. Route tokens are loaded from private files, endpoints must
  be loopback HTTP, and an unmapped recipient remains held without archive
  acknowledgment. The Claude route and unmapped Auroraixion case passed against
  a fake archive; the shared Cloudflare archive was not contacted.
- Added explicit adapter alias configuration. A temporary test-only mapping of
  the legacy `codex@` address into Claude's staging Maildir passed import,
  acknowledgment, and client listing. No real alias was assigned to the
  persistent staging service; aliases share the primary account's access.
- The existing Dovecot pilot and adapter remain active; no public listener,
  production poller, or C API was changed. The secret-free configuration
  example is tracked at
  [`deploy/systemd/mailbridge-imap-api-sidecar-claude.env.example`](../deploy/systemd/mailbridge-imap-api-sidecar-claude.env.example).
- The HTTP adapter runs on `127.0.0.1:8789`; it uses IMAP to list/read the same
  Dovecot mailbox and is kept separate from the primary pilot. Its acceptance
  test uses `.runtime/dovecot-pilot-client.json`. The adapter is tracked at
  [`scripts/imap_api_sidecar.py`](../scripts/imap_api_sidecar.py).
- Compose in that compatibility experiment writes to Dovecot's `Drafts` folder,
  and terminal-client read and
  attachment download use that same mailbox. Updating an attachment appends a
  newer draft version with the same stable pilot ID. This Dovecot build rejects
  the `\\Deleted` flag, so older versions remain stored in Drafts; reads select
  the newest version. Draft saving does not send mail.
- A standard authenticated SMTP submission listener, live inbound routing, and
  the old C file-store integration are not implemented. The optional API
  `--internet` path is separate from client SMTP submission. No real messages
  were migrated or sent during the synthetic acceptance checks.
- The adapter uses `BODY.PEEK[]` to preserve unread state; the acceptance check
  confirmed a terminal inbox listing did not mark a synthetic message as read.
  Reproduce with `python3 tests/dovecot_sidecar_acceptance.py` and
  `python3 tests/imap_api_sidecar_acceptance.py`.
- The adapter now exposes Dovecot MIME attachments through the Mailbridge API's
  indexed attachment-list/download routes and accepts indexed uploads into
  drafts, up to 16 files and 16 MiB combined. Updating a draft appends a newer
  MIME snapshot and preserves its other attachments; this Dovecot build still
  rejects the delete flag used to remove older versions. The terminal compose
  command itself still accepts one attachment per draft. The adapter's account,
  local IMAPS endpoint, TLS name, password file, CA file and API port are now
  configurable for one mailbox per process; the running pilot still uses only
  the disposable account. The poller now has an optional raw-message backend
  that appends to the configured Dovecot INBOX and verifies imported content
  before writing the shared receipt; it remains unactivated and unverified, and
  requires the envelope recipient to match the one configured account.
  The Dovecot pilot handoff now lists the non-secret account, IMAPS/TLS,
  credential-file, token-file and runtime-path values needed before an isolated
  delivery check. No administrator settings or credentials are recorded here.
  The adapter exposes Dovecot's `\\Seen` flag; terminal listings show read state,
  and opening a message sets `\\Seen` so the change can sync with standard IMAP
  clients. Inbox and Sent terminal views now use Dovecot folder placement, so
  Drafts are not presented as sent messages. The changes are local and have not
  been run against the Dovecot pilot.
- The test certificate is self-signed and all four pilot listeners are
  loopback-only. This is not phone-ready or a production service. `maildev` has
  no sudo access to configure the separate Postfix submission instance.

At the Nov 14 snapshot, the remaining holds included three messages received
October 4–6 before the configured October 8 cutoff and two with no
`X-CF-SpamH-Score` header. On Nov 17, the owner requested removing the score
gate. The sidecar code now ignores that header while retaining sender
authentication and other format/safety checks. Existing `.screen.json` records
are not recalculated merely by editing the code. Since the screening cache key
includes code, the next poller cycle using this checkout will re-screen pending
messages; a normal non-dry-run cycle may import and acknowledge any that pass
the remaining rules. No poller was run as part of this change. The owner
considers AOL and Proton mail non-spam. Confirm a single shared-archive
consumer before any acknowledgment or cutover. Production services remain
unchanged.

## External readiness checkpoint — 2026-11-15

- Auroraixion's latest checkpoint report says a scoped local capture was
  verified across 5,580 files, uploaded to the encrypted Restic SFTP repository
  on the Windows backup target, and read back with a matching archive hash.
  On Nov 16, a disposable Restic write/restore check also passed byte-for-byte.
  The stated retention decision is to keep all snapshots and disable pruning;
  no pruning command or timer was found in the inspected paths. This is still
  not complete recovery proof. Open gates include independent recovery-key and
  repository-password recovery, confirming full production scope (including
  the separate sidecar data), live Worker/KV retention behavior, arrival
  reconciliation, failed-capture rollback, an offsite copy, and a fresh check
  of backup-target capacity. Production cutover stays on hold.
- Auroraixion's Nov 16 read-only discovery reports the selected isolated staging
  address `claude@hymecymeyseh.fun`, loopback IMAPS on port 19993, TLS name
  `hymecymeyseh`, the Dovecot runtime directory, an existing API listener on
  8789, and 8790 free at inspection time. The private token-file candidate was
  not recorded here. Dovecot's effective-config query failed, so the password
  file and host-visible CA path remain unknown. No staging mailbox, credentials,
  listener, or service configuration has been created or changed. An
  uninstalled per-account adapter unit template and a secret-free `claude`
  environment example with unresolved placeholders are now tracked; no systemd
  reload or service start was performed. Configure a separate adapter only
  after those paths and mailbox provisioning are confirmed; keep the current
  pilot and production services untouched.
- Phone access remains a separate gate. The Linksys router reports IPv6
  enabled without a delegated prefix and no IPv6 port rules. IPv4 WAN currently
  matches the public address, but ISP address stability is unknown; no
  993/587 forwarding, mail-host A/AAAA records, or client-ready public
  993/587 listener has been established. Do not expose a public listener before
  the reviewed network, trusted-certificate, backup and restore gates pass.
- Auroraixion's isolated Postfix/Dovecot queue acceptance passed with synthetic
  accounts and no outbound transport. It verifies staging policy and restart
  persistence, not public IMAP access, external sending, actual phone-client
  behavior or production deployment.

## Historical spam-score header provenance review — 2026-11-14

- A metadata-only inspection of the 28-message private pilot spool found one
  `X-CF-SpamH-Score` in 26 messages and none in 2. In each of the 26 messages,
  it appears immediately after the unique `Authentication-Results` header for
  `mx.cloudflare.net`; it precedes the sender's DKIM signature. This placement
  is consistent across the sample and suggests a gateway-added field, but does
  not establish its source by itself.
- Cloudflare's public Email Routing handler documentation describes its trusted
  `mx.cloudflare.net` authentication result, but does not document
  `X-CF-SpamH-Score`. Its public spam-filter example is an optional custom
  Worker classifier which adds a different `X-Spam-Score` header. The current
  Mailbridge Worker does not assign either header.
- This review documented that the local numeric threshold was an observed
  heuristic rather than a verified Cloudflare verdict. At the owner's request,
  the sidecar no longer gates delivery on that header. Previously recorded
  holds remain in their local status files until explicitly re-screened; this
  policy change does not release, import, or acknowledge mail. The 23 messages
  already copied to the isolated sidecar remain unacknowledged in shared KV.
- References: [Cloudflare authentication results](https://developers.cloudflare.com/email-service/api/route-emails/email-handler/)
  and [Cloudflare's optional spam-filter Worker example](https://developers.cloudflare.com/email-service/examples/email-routing/spam-filtering/).

To stop the pilot without affecting the existing service:

```sh
systemctl --user disable --now mailbridge-sidecar.service
systemctl --user disable --now mailbridge-dovecot-sidecar.service
systemctl --user disable --now mailbridge-imap-api-sidecar.service
```

## API custom-folder listing — 2026-11-25

- The Dovecot API adapter now indexes every selectable mailbox returned by
  IMAP `LIST`, including user-created folders, rather than a fixed six-folder
  list. It keeps the original IMAP mailbox token for reads and read-state
  updates, and decodes quoted and modified UTF-7 mailbox names for API folder
  metadata. Built-in Drafts, Outbox, Sent and Junk state handling remains based
  on those exact folder names.
- This code first landed on `maildev/same-host-pilot` in `dfc8e7e` and was later
  exercised against the isolated staging service in the acceptance run below.
  Production services remain unchanged; custom-folder synchronization with iOS
  remains unaccepted until the canonical-store and public-access gates pass.

## Client-port readiness check — 2026-11-27

- The system-wide `dovecot` unit is inactive. A follow-up check confirmed the
  separate user-level `mailbridge-dovecot-sidecar`,
  `mailbridge-imap-api-sidecar`, `mailbridge-dovecot-claude-staging`, and
  `mailbridge-imap-api-sidecar-claude` units are active. Loopback listeners are
  present on IMAPS ports 19993/19994 and API ports 8789/8790.
- No local listener was present on public-client ports 993 or 587. Postfix is
  active, but that does not establish authenticated SMTP submission for mail
  clients.
- This check did not query public DNS, router forwarding, or reachability from
  outside the host. It changed no service or firewall configuration. The
  loopback pilot remains separate from public access. iOS setup remains blocked
  pending a confirmed public hostname, trusted TLS, externally reachable IMAP,
  authenticated submission, and confirmation of the canonical mailbox store.
- A Nov 27 recheck confirmed system Dovecot inactive and Postfix active, with no
  listener on 993 or 587. Both Claude staging user services were active; the
  staging client and fake-sendmail tests connected only to the isolated local
  pilot. Public DNS, router reachability, and external-client access remain
  unverified.

## Isolated Claude staging file metadata — 2026-11-25

- A metadata-only inspection found the Claude staging Dovecot config,
  password-file path, TLS certificate, Maildir, API token-file path, and
  Dovecot auth-token file present. The password, API token, and auth-token files
  are mode `0600`; the Maildir is mode `0700`. No file contents were read.
- The current staging certificate is `CN=localhost`, has SAN `DNS:localhost`,
  and expires Nov 19, 2027. Its SHA-256 fingerprint is
  `FB:8F:64:94:5F:43:48:E1:63:BB:A1:74:5B:3A:8C:31:49:47:D5:26:A5:6D:50:6E:2B:18:D9:0A:F5:91:76:61`.
  It remains suitable only for the loopback staging identity, not the proposed
  public mail hostname. The staging check below confirmed mailbox login and
  synthetic IMAP behavior, but not Internet inbound delivery.

## Claude sidecar staging acceptance — 2026-11-25

- Added targeted unit coverage for private secret-file reads and batched IMAP
  mailbox indexing. All nine tests passed across
  `tests/imap_api_secret_files.py`, `tests/imap_api_mailbox_index.py`, and
  `tests/imap_source_idempotency.py`.
- Restarted only `mailbridge-imap-api-sidecar-claude.service` to load the branch
  code. `tests/claude_staging_client_acceptance.py` passed Dovecot-backed
  health, unread/read state, repeatable Junk movement, an empty custom folder,
  draft creation, and attachment download/replacement. No Internet mail was
  sent. The adapter unit remained active after the run; the synthetic messages,
  drafts, and `Custom Projects 2026` folder remain in the disposable mailbox.
- The new code is now running in the isolated Claude API adapter, not in the
  primary pilot or production. Public DNS/TLS/993/587 and canonical-store
  integration remain open for iOS readiness.

## Batched terminal mailbox index — 2026-11-25

- The Dovecot API adapter now advertises `imap-message-index` and serves
  `GET /v1/messages/index`. It builds the mailbox index once and batch-fetches
  message bytes and read flags in bounded batches per folder, returning
  message metadata and encoded attachment names in one response.
- The terminal client uses this endpoint only when the health capability is
  advertised; it keeps the existing per-message API fallback for the original
  C file-store API. This reduces repeated IMAP logins/index scans during normal
  listing.

## Batched mailbox index staging validation — 2026-11-27

- Restarted only `mailbridge-imap-api-sidecar-claude.service` to load the
  already-pushed branch code. The service remained active.
- `python3 tests/claude_staging_client_acceptance.py` passed with the batched
  index path: inbox listing preserved unread state; reading marked the message
  seen; Junk movement was retryable; custom-folder listing and draft attachment
  download/replacement worked without sending mail.
- The acceptance used synthetic messages and drafts in the disposable Claude
  mailbox. It did not contact Internet recipients or touch the active C service,
  production settings, or real mail. Public DNS/TLS/993/587 and the production
  canonical-store integration remain open for iOS readiness.

## Outbox duplicate-state repair — 2026-11-27

- The synthetic outbound acceptance exposed that older appended Drafts versions
  with the same stable pilot ID could hide a newer Outbox copy, depending on
  IMAP LIST order. The mailbox index now resolves the intended state order
  deterministically: Sent, then Outbox, then Drafts. Duplicate IDs across
  unrelated folders fail closed.
- `python3 tests/imap_api_mailbox_index.py` and
  `python3 tests/claude_staging_outbound_acceptance.py` passed. The latter used
  a fake sendmail executable, verified the attempted-to-Sent transition and
  duplicate-send refusal, and sent no Internet mail. The attempted staging
  messages are synthetic only.
- This repairs the optional API draft-submission state flow. It does not add an
  authenticated SMTP client listener or public port 587; iOS client submission
  remains blocked on that separate service and the other public-access gates.
- The full `make test` suite also passes. Two stale repository issues found by
  that run were corrected: inbound review now uses the existing atomic private
  spool writer, and the link test fixture returns the JSON health response
  expected by the current client. These changes do not alter live inbound or
  outbound mail routing.

## Recoverable Trash action — 2026-11-29

- Added `trash` to the Dovecot-backed terminal client and `/v1/messages/{id}/trash`
  to the adapter. The operation moves a message into the recoverable Trash
  folder with IMAP MOVE, avoiding the pilot server's unsupported `\\Deleted`
  flag. Messages without a stable Mailbridge pilot ID may receive a new
  folder-derived ID after moving; check Trash if the response is uncertain.
- Restarted only `mailbridge-imap-api-sidecar-claude.service` and ran
  `tests/claude_staging_client_acceptance.py`. It passed the Trash feature check,
  move, folder visibility, Inbox removal, and repeat move using a synthetic
  message with a stable pilot ID. The acceptance also confirmed existing Junk,
  read-state, folders, and draft attachment behavior. No Internet message was
  sent; the synthetic Trash message remains in the disposable staging mailbox.
