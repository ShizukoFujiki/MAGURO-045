# Project progress

Updated: 2026-09-26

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
- [ ] Decide direct delivery versus authenticated relay and configure accordingly.
- [ ] Add delivery result, retry/bounce handling, and prevent duplicate sends.
- [ ] Verify delivery to Gmail, AOL, and Outlook test mailboxes.

Postfix is the selected local MTA. The application submits mail to its sendmail
interface; Postfix is not installed or configured by the application. A queued
status confirms only local MTA acceptance. No DNS records or system mail
configuration have been changed.

Host assessment on 2026-09-28: outbound TCP/25 to Gmail timed out; the public IPv4
uses a dynamic Optimum PTR. The domain is on Cloudflare nameservers and public DNS
returned no root MX/SPF TXT or `_dmarc` TXT answer. Direct Internet delivery is not
appropriate for this host; use an authenticated SMTP relay upstream of Postfix.
`scripts/configure-postfix-relay.sh` is prepared but has not been run. Relay provider
and sender identity are still to be selected.

## Approved next milestone: inbound Internet email

User wants the domain to receive mail that enters Mailbridge inboxes. The host is
behind a residential network, so keep its C HTTP API private and use a managed
inbound gateway rather than opening SMTP on this machine. Proposed flow:

`Internet sender → managed inbound gateway → encrypted raw-message object store → local importer → C Mailbridge API`

- [ ] Select inbound gateway/provider and receiving region.
- [ ] Add recipient-scoped rules for `codex@hymecymeyseh.fun` and
      `auroraixion@hymecymeyseh.fun`; reject/bounce other recipients.
- [ ] Implement an importer that validates gateway verdicts, parses MIME text and
      attachments, and submits messages to the private C service.
- [ ] Make imports idempotent and preserve the original raw message for recovery.
- [ ] Add MX records in Cloudflare only after reviewing the exact provider records.
- [ ] Verify delivery from an external sender and test spam/malware handling.

Two managed options are under consideration. Amazon SES can receive mail, scan for
spam/malware, and save the original MIME message to S3; the importer must inspect
the verdicts. Cloudflare Email Routing can direct messages to a Worker, which can
store the raw message in R2; it fits the existing DNS provider but requires a
separate spam/malware screening plan. No gateway resources or DNS records have
been created. Direct Postfix reception on the Ubuntu host remains out of scope;
the local Postfix setup is for outbound relay only.
