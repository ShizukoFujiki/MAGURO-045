# Objective and scope

Build Mailbridge into a reliable email service with administrator-managed accounts that work on a home network, cellular, and other external networks. The first release milestone is two independent accounts that can be created, updated, disabled, recovered, and—after a defined retention period—deleted through a repeatable administrator workflow.

This is a draft for review, not authorization to deploy or delete accounts. The eventual product can include a public landing page, webmail, controlled signup, and iOS and Android applications. Decisions about end-to-end encryption, public signup, and production hosting remain open.

# Current baseline: evidence and uncertainties

- One pilot account sent a text email to Proton Mail and received a reply on cellular with Wi-Fi and Tailscale off. The reply was delayed; its cause is unverified.

- Public IMAP 993 and SMTP submission 587 connected through the Linode relay with a verified certificate. The home server maintains a WireGuard tunnel to the relay.

- IMAP, inbound adapters, the visible-sender filter, Postfix, and WireGuard were running at the last check. Running services do not establish end-to-end delivery for every account.

- The two submission listeners had a 1,048,576-byte whole-message limit; a 2.5 MB photo was rejected. The general Postfix limit was 10,240,000 bytes. Other limits need inventory.

- Pnahty's encrypted Restic repository was opened and contained four snapshots, including a scoped November 15 checkpoint. No fresh production-mail checkpoint has been confirmed.

- The nightly Restic job to yhtuney reported success and covers selected configuration and project directories. It is not evidence of complete live-mailbox coverage.

- GitHub main and the MailDev pilot branch have diverged. Draft PR #39 contains a narrow production acknowledgment fix and four synthetic tests; its full suite and integration with current main remain open. MailDev reported additional uncommitted work; preserve it.

# Stage 0: make a system map

Owner: DevOps coordinates with MailDev; owner reviews the result.

1. Record each component's host, process or service, configuration owner, startup method, code revision or file hash, and role. Include DNS and incoming-mail provider, inbound poller and receipt archive, C API store, Dovecot/mailboxes, Postfix submission and outbound relay, Linode proxy, WireGuard, client-facing endpoints, and monitoring.

2. Trace an external incoming message from provider to gateway, pending archive, screening, import, mailbox readback, and acknowledgment. Record retention and retry behavior at every handoff.

3. Trace outgoing mail from client authentication to sender authorization, queue, relay, and delivery or bounce. Record which component determines the account's allowed From and envelope addresses.

4. List every store and writer for the legacy C API and each pilot Maildir, including queues, attachments, aliases, configuration, receipt markers, and any migration or sidecar data. Identify shared versus per-user stores.

5. Inventory administrator interfaces, account records, password sources, external DNS routes, and dependencies. Record file paths and modes, never credential values.

6. Compare live deployed files against exact GitHub revisions and note production-only changes and pending developer work.

Exit evidence: a reviewed diagram, source and writer inventory, component owners, a known-unknowns list, and a reproducible read-only status check. No production files are changed during inventory.

# Stage 1: backup and recovery

Owner: DevOps prepares the procedure; administrator performs privileged steps; MailDev reviews mail consistency.

1. Preserve all existing Restic snapshots and confirm Pnahty identity, repository ID, destination capacity, and access using the existing backup account.

2. Verify that a repository password and SSH recovery key can be obtained independently of the source server. Do not place secrets in Git or reports.

3. Review the old checkpoint script before execution. Its scope predates current pilot services; identify required changes for current Maildirs, legacy data, configuration, receipt and queue state, source code and deployment files.

4. Choose a consistent capture mechanism after identifying writers. If quiescing is necessary, define a maintenance window, how new mail remains recoverable upstream, how existing work finishes, what is stopped, and a timed recovery path. Preserve initial service states.

5. Make a new, separately tagged snapshot. Record start/end times, exact scope and exclusions, errors, snapshot ID, size, and verification results. Keep prior snapshots; do not prune.

6. Perform an isolated restore into a private test environment with outbound delivery and production credentials disabled. Check representative message bodies, attachments, mailbox ownership, folder and read state where applicable, and receipt/retry behavior. Compare counts and hashes where feasible.

7. Test restoration of at least one message received after the older checkpoint. Record what can and cannot be recovered, recovery time, and how arrivals during capture are reconciled.

8. Choose a retention schedule, offsite copy, alerting method, and periodic restore-test frequency. Confirm these choices before claiming full disaster recovery.

Exit evidence: a new verified snapshot and isolated restore report, known exclusions, independently accessible recovery materials, and a documented rollback. A successful backup email alone is insufficient.

# Stage 2: define the account lifecycle

Owner: product owner decides policy; MailDev proposes implementation; DevOps reviews deployment and recovery.

Account record: stable internal ID, primary address, account state, allowed aliases, credential reference, mailbox location or ID, quota, creation/update timestamps, and audit events. Avoid making a filesystem path or display name the only identity. State examples: provisioning, active, disabled, pending deletion, deleted, and failed/requires repair.

Create:

1. Validate the requested address and ownership of the domain; reject reserved, duplicate, malformed, and previously protected names according to policy.

2. Create the account and mailbox in a recoverable order; provision authentication, inbound route and outbound sender ownership. Use a provisioning state until all mandatory steps are checked.

3. Verify that the mailbox exists, the account can authenticate, only approved sender addresses are permitted, and inbound routing points to the intended mailbox.

4. On partial failure, leave a visible, retryable state and record which steps completed. Repeating a request must not create a second mailbox or route.

Update:

- Separate profile/display-name changes from credential changes, aliases, primary-address changes, and quotas. Each has different routing and recovery effects.

- For password changes, use a secure interactive or protected channel; do not place passwords in shell history, logs, reports, Git, or command arguments. Verify old and new login behavior without revealing credentials.

- Treat an address or alias change as a planned migration: validate ownership, add and verify the new route, decide old-address retention, then update sender permissions and audit records. Preserve the mailbox and document rollback.

Disable and delete:

- Disable should block new login and sending, handle existing sessions according to policy, and retain mail for a defined period.

- Specify how incoming mail for disabled accounts is rejected, held, or routed; verify no silent loss or misdelivery.

- Define deletion approval, retention and recovery window, backup implications, address reuse, legal/owner requirements, and irreversible purge separately. Start with reversible disable; do not implement live permanent deletion until policy and restore tests are approved.

Exit evidence: a lifecycle specification with state transitions, permissions, error handling, audit events, and a test for every operation.

# Stage 3: implement a shared management service

1. Select the account store and existing production components after Stage 0; avoid inventing a second source of truth for mailbox state.

2. Define an API contract for create, inspect, update, disable, recovery, and deletion planning. Describe request/response fields, validation, authorization, idempotency, error codes, and audit records.

3. Run privileged operations through a narrowly scoped server-side service. The web app and CLI call that same service; neither receives general root access or direct production secrets.

4. Build an administrator CLI first or alongside the service: inspect status, preview an operation, perform it, and report completed/failed steps. Support safe retries and structured output.

5. Use a development or disposable staging environment with synthetic domains, accounts, and messages. Block outbound delivery to real recipients, production queues, real credentials, and production acknowledgment endpoints.

6. Implement account creation and reversible disable first. Add update operations in small pieces. Keep deletion as a separately reviewed operation.

7. Document configuration and versioned deployment scripts without committing passwords, tokens, private keys, real messages, or backups.

8. Prepare a reviewed deployment, rollback, and state reconciliation procedure. A successful API response must not imply a mailbox is usable until verification passes.

Exit evidence: CLI and API exercise the same operations; partial failure, retries, unauthorized requests, and rollback pass in staging; all required production settings are reviewed.

# Stage 4: two-account external pilot

Use two specifically approved pilot accounts with separate credentials and mailbox stores. Confirm that each account is provisioned through the new workflow or document any manual steps.

For each account:

1. Verify a new client setup using the public hostname, IMAP 993 with TLS, and SMTP submission 587 with STARTTLS and authentication.

2. From cellular or a separate network with Tailscale off, sign in, send a unique synthetic text message to an external test mailbox, and confirm arrival and sender identity.

3. Reply externally and verify arrival, recipient, message content, attachment, and expected folder/read behavior. Record timing and message identifiers without logging private content.

4. Test a supported-size photo, an oversized attachment, and a rejected send. Confirm clear errors and that failures do not silently delete the original.

5. Prove isolation: account A cannot read B's mail or send as B; B cannot access A. Check rejected authentication and unauthorized aliases.

6. Simulate retry or temporary downstream failure in staging. Verify no duplicate delivery, premature acknowledgment, missing attachment, or lost receipt.

7. Disable one test account and verify login, send, incoming-mail policy, and preserved data. Re-enable or recover according to the agreed policy.

8. Repeat a subset after a controlled service restart; inspect queues and ensure accepted messages remain recoverable.

Record device, network, time, expected and observed outcomes, latency, and pass/fail evidence. Do not declare general availability based on one successful message.

Exit evidence: both accounts pass the matrix independently; no cross-account access; retry and rollback checks pass; open issues have owners and acceptable mitigations.

# Stage 5: fix delivery limits and operational gaps

- Inventory whole-message and attachment limits across client, SMTP listener, milter, queue, outbound relay, inbound gateway, API, importer, storage, and recipient systems. Distinguish encoded message size from original file size.

- Choose a target after measuring relay/provider limits and capacity. Make consistent changes in staging first; test below, at, and above the boundary. Ensure a clear rejection and preserve the user's unsent message.

- Investigate inbound delay with timestamps at each hop: external send, gateway receipt, poll start/end, import, acknowledgment, and IMAP visibility. Measure repeated trials before proposing a fix.

- Verify queues and backpressure, disk-space monitoring, service restarts, certificate renewal, DNS and relay reachability, and alert delivery. Alerts must distinguish a failed backup from a missed report.

- Test interruption during backup, mail import, and acknowledgment. Define detection, retry, duplicate prevention, and an operator runbook for each.

Exit evidence: documented limits, measured timing, alert behavior and recovery tests. Do not assume a successful connection is proof of message delivery.

# Stage 6: automated test environment

Continue adding small tests while implementing earlier stages; build the broader environment before the front-end application.

- Unit tests: validation, state transitions, route selection, sender ownership, authorization, attachment limits, and failure behavior.

- Integration tests: disposable C API, Postfix/Dovecot or appropriate test doubles, synthetic mailboxes, and temporary storage; no production credentials, recipients, or real user mail.

- Recovery tests: interrupted import, retries, duplicate prevention, receipt persistence, restore of current messages, and service restart.

- Account tests: create/update/disable/recover, account isolation, unauthorized alias and sender rejection, partial failures, and idempotent retries.

- Front-end tests later: login, setup, compose, attachment errors, account administration, and accessibility against the test environment.

- GitHub Actions: first confirm dependencies and run the existing suite in an authorized checkout. Then add a least-privilege workflow for safe synthetic checks on pull requests. Do not grant production access or automatic deployment. Check private-repository usage and billing limits.

- Keep a test matrix with owner, command, fixtures, expected result, duration, and whether it is safe for automated execution. Include regression cases for every production incident fixed.

Exit evidence: reproducible test commands, a passing clean run, known environment constraints, and a visible result for each proposed change.

# Stage 7: product surfaces and public launch

1. Create a landing page explaining what the service offers, current pilot status, support contact, privacy and limitations. A public page need not expose live signup.

2. Build administrator dashboard and webmail on the same reviewed service contracts as the CLI. Include login/session management, account recovery, inbox, folders, compose, attachments, search, and useful error states.

3. Design and validate mobile APIs and authentication, then build iOS and Android clients using the same mailbox and account behavior.

4. Decide whether the privacy goal includes Tuta-style end-to-end encryption. Current TLS protects connections; it does not prove server operators cannot read mailbox contents. If end-to-end encryption is required, resolve compatibility, key recovery, search, and external-recipient behavior before promising it publicly.

5. Before broader signup and LinkedIn promotion, validate monitoring, recovery, capacity, deliverability, account support, anti-abuse and rate limits, privacy terms, and an incident response process.

Exit evidence: owner-approved pilot launch checklist and clear, accurate claims. Keep registration invitation-only until operational readiness is demonstrated.

# Change control and day-by-day rhythm

For each working session: choose a small outcome; confirm current status; work in an isolated branch or test environment; record commands and results without secrets; review changes; then update the handoff. Protect existing production-only changes, MailDev's pending work, live mail, receipts, and all older backup snapshots.

Suggested first sessions:

1. Finish the read-only system map and review the existing checkpoint script.

2. Close backup source, identity, and recovery-material gaps; prepare a safe checkpoint and rollback.

3. Capture and verify a fresh backup, followed by an isolated restore.

4. Specify account lifecycle and agree on the first two pilot identities and deletion policy.

5. Reconcile the relevant source branches and establish a reproducible development test run.

6. Implement and test one account-creation operation in staging; proceed to disable, update, and outside-network tests in later sessions.

These are sequencing suggestions, not calendar promises. A stage can take multiple sessions and should not be skipped if its evidence is incomplete.

# Decisions for the owner

- Will account creation initially be administrator-only or invitation-based?

- Which two pilot accounts should be used, and should they be new test addresses?

- How long should disabled accounts and their mail be retained? May deleted addresses ever be reused?

- What is the desired attachment size and acceptable incoming-mail delay?

- Is a Tuta-like user experience sufficient initially, or is end-to-end encryption a required future property?

- What backup retention and offsite destination are acceptable, and who has access to recovery materials?

- What maintenance window is acceptable if a consistent capture requires temporarily pausing mail writers?

Do not treat unanswered decisions as already approved.