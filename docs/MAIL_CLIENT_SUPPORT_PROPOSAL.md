# Proposal: End-to-end standard mail-client support

Status: Proposed. This updates Mailbridge's intended outcome; it does not claim
that IMAP, SMTP submission, remote access or mailbox migration is implemented.

## User outcome

A user adds `claude@hymecymeyseh.fun`, or another provisioned Mailbridge account,
to an IMAP/SMTP-compatible mail app using documented server settings and their
own credentials. They can send, receive, reply, read HTML emails, click buttons,
download attachments and synchronize folders and read state across devices.
This must work away from home under the selected remote-access model.

The app itself displays the email. Clicking a Claude sign-in button opens Claude
in the user's browser; reading the message does not require a terminal command.
The service must not require manually importing or forwarding confirmation mail.

"Any mail client" means clients supporting standard IMAP and authenticated SMTP,
not apps restricted to a particular provider. Validate a concrete desktop client
and phone client before claiming compatibility. Standard client access is the
primary user interface; the C API and terminal client remain useful for agents
and administration.

## Existing foundation and gaps

| Existing capability | Required extension |
| --- | --- |
| C HTTP service, persistent messages and attachments | Consistent access to the authoritative standard mailbox store |
| Cloudflare routes and raw MIME archives | Automatic delivery of original MIME into that store |
| Authenticated Postfix outbound relay | Encrypted, authenticated client submission with sender authorization |
| Automatic import of selected authenticated messages | Normal incoming-mail delivery and client-visible Junk/quarantine handling |
| Shared token and selectable mailbox labels | Separate account credentials and enforced mailbox boundaries |
| Terminal client with extracted URLs | Native mail-client rendering of original HTML and links |
| User services and polling timer | Supervised services, operational monitoring and tested reboot recovery |

Currently the private archive retains original inbound email, but the custom
mailbox contains a text representation with limited attachment support. Merely
installing an IMAP server cannot expose that custom store as a complete mailbox.
The integration and migration are essential parts of this proposal.

## Proposed architecture

Use established mail protocol software instead of writing a new IMAP server:

- **Dovecot** provides IMAP access and account authentication. It is existing
  mail-server software, not a required change to the C implementation language.
- **Postfix** provides authenticated SMTP submission and uses the existing
  upstream relay for Internet delivery.
- **Inbound delivery adapter** takes the original message from the existing
  Cloudflare archive and delivers it to the standard mailbox backend, preferably
  through Dovecot's local delivery interface.
- **C API adapter** gives agents access to the same authoritative mailboxes,
  subject to the same account permissions. Keep the custom API private.

Select a supported storage layout, initially evaluating Maildir, and make it
authoritative for inboxes and folders. Let the mail protocol service manage its
indexes and message state. Do not maintain two unrelated authoritative stores or
modify mail-server indexes directly. A prototype must demonstrate how the C API
reads and writes the same messages without violating mailbox consistency.

Receiving path:

```text
Internet sender -> Cloudflare routing/archive -> delivery adapter
                -> canonical mailbox -> IMAP -> desktop/phone mail app
```

Sending path:

```text
Mail app -> encrypted authenticated SMTP submission -> Postfix
         -> configured outbound relay -> recipient provider
```

Clients normally save sent messages through IMAP. Define equivalent sent-folder
behavior for API submissions so agent-sent and client-sent mail appear consistently.

References: [Dovecot IMAP server](https://www.dovecot.org/),
[Dovecot/Postfix integration](https://doc.dovecot.org/2.4.2/howto/virtual/postfix.html),
[Postfix authentication](https://www.postfix.org/SASL_README.html).
Implementation must use documentation matching the installed software versions.

## Accounts and client settings

Maintain an explicit account/alias directory for the domain. An address need not
create an Ubuntu shell user. Decide which existing addresses are independent
accounts and which are aliases before migrating; `claude` and `auroraixion` must
be selectable without silently opening the wrong inbox.

Use separate credentials and authorized mailbox ownership. Validate the complete
SMTP sender identity against the authenticated account and its permitted aliases.
The current shared token grants broad access and cannot be the public login model.
Define password/app-password provisioning, rotation, revocation and recovery.
No secrets belong in Git, packages, logs or emailed setup instructions.

Document a stable server hostname, full email address as username where selected,
incoming/outgoing ports, encryption and authentication settings. The proposed
defaults are encrypted IMAP on 993 and SMTP submission on 587 with required
STARTTLS; verify the selected client compatibility before finalizing configuration.
Provide settings for both desktop and phone clients. Ordinary users should not
need SSH, Python, PowerShell policy changes or the custom launcher.

## Access away from home

Choose one explicit deployment model:

| Model | User experience | Operational requirement |
| --- | --- | --- |
| Direct Internet access | Compatible apps connect without a VPN | Stable public endpoint, suitable TCP routing, DNS, TLS certificates and controlled mail-service exposure |
| Tailscale/private access | Apps connect while the device is on the private network | Device enrollment, a reachable private endpoint and TLS/client compatibility |

Prefer direct access if the goal is no additional network app on each device,
provided the hosting/network requirements can be met. Evaluate an appropriate
public host or TCP forwarding design if residential connectivity cannot provide
reliable access. HTTP-only hosting is not sufficient for ordinary IMAP/SMTP apps.
The choice remains open; no public endpoint is authorized by this document alone.

The existing private C API need not be exposed, and inbound domain MX records can
continue using Cloudflare while clients connect separately to the mailbox server.
Verify both paths independently rather than assuming a working MX proves client
connectivity.

## Delivery, content and reliability

- Preserve original MIME, HTML buttons, complete URLs and all supported
  attachments. Do not replace the canonical email with its text extraction.
- Accept legitimate Internet senders without exact-address enrollment. Route
  suspicious mail to a client-visible Junk/quarantine folder with retained
  originals. Document handling of invalid authentication, malformed messages,
  unsupported sizes and attachments instead of requiring routine manual imports.
- Preserve the current originals and verified acknowledgment discipline. Mark
  upstream mail delivered only after durable mailbox delivery is confirmed.
  Use stable source identifiers to recover from retries without duplicates.
- Target incoming confirmation-email availability within 60 seconds of gateway
  acceptance under normal conditions. Measure the actual delivery path; the
  current five-minute timer and repeated archive scans are not sufficient proof.
- Define folder mappings, read flags, deletion/expunge behavior, threading,
  API-originated messages and sent-mail handling before integration is complete.
- Capture failures and alert on delivery age, queue growth, disk pressure, service
  health and certificate expiry. Distinguish relay acceptance from recipient
  inbox delivery. Back up mail, account configuration and necessary credentials
  with restricted access, and test restoration.

## Migration and rollout

1. Inventory current addresses, aliases, stored messages, originals, credentials,
   routing and relay configuration. Choose the remote-access model and supported
   server/client versions. Record dependencies and required administrator actions.
2. Build an isolated Dovecot/Postfix integration with test accounts and original
   sample MIME messages. Prove storage consistency, account separation and both
   sending and receiving before changing the live server.
3. Implement and test inbound delivery and C API adapters against that backend.
   Test retries, duplicates, Junk routing, HTML and multiple attachments.
4. Prepare a repeatable installation and migration procedure with backups,
   ownership checks, rollback and configuration validation. Coordinate this with
   the separate [APT packaging proposal](APT_PACKAGING_PROPOSAL.md).
5. Pilot one mailbox, using staged delivery that does not steal or acknowledge
   messages before the selected live destination has durably received them.
   Record the explicit cutover point and prevent two importers processing the
   same mailbox simultaneously.
6. Migrate historic mail using retained raw originals where available. For
   internally created messages without an original, construct a faithful MIME
   representation and document any unavailable original formatting. Reconcile
   message counts, attachments and source identifiers before retiring old paths.
7. Configure the selected remote endpoint and client credentials; validate from
   outside the home network. Publish exact account setup and recovery steps.
8. Test restart, reboot, outage recovery, upgrade and backup restoration, then
   roll out remaining mailboxes. Retain a documented rollback path and originals.

## Acceptance criteria

Completion requires evidence from the entire user flow:

- A desktop and a phone client connect using documented settings without the
  Mailbridge terminal client. Remote access works from outside the home LAN.
- External plain-text and HTML email reaches the correct mailbox automatically.
  A fresh account-verification message is usable within the latency target.
- Buttons and links appear naturally in the mail client; original attachments
  and multiple attachments can be downloaded and match the source bytes.
- A client sends to AOL and Proton, and actual receipt is confirmed. Replies
  return to the correct mailbox. Sent mail, folders and read state synchronize.
- One account cannot read another account's mail or send as an unauthorized
  address. Unauthenticated sending cannot relay email.
- API and normal client operations access the same mailbox state. Retries,
  recovery and migration do not create duplicate messages or lose originals.
- Existing mail survives restart, reboot, upgrade and a tested restore. Alerts
  identify a failed delivery path without needing a user to discover missing mail.

## Current blockers and decisions

Administrator access is required to install/configure protocol services and
system networking. The current `maildev` sudo policy refuses those operations.
Dovecot is not installed. Hosting, remote-access model, TLS provisioning and
account/alias ownership need decisions. Shared-token access and the custom store
must be replaced or adapted before public client access. The current single
attachment import and screening/archive workflow need integration work.

These are implementation tasks to resolve through a staged, testable plan. The
existing service remains useful during the transition; none of these tasks is
completed merely by updating this proposal or installing two server packages.
