# Mail service project brief

Build a self-hosted Internet email service with a C core and standard mail-client
access. Keep it completely separate from MediaSpace; do not read, edit, or deploy
MediaSpace files.

## Goal
Users must be able to configure their Mailbridge address in an ordinary mail
client and send and receive Internet email from computers and phones, including
away from the home network. Support standards-compatible IMAP/SMTP clients;
applications that only support their provider's proprietary accounts are not
automatically compatible.

Email must retain its original content, HTML buttons, links and attachments.
Inboxes, folders, read state and sent mail must synchronize between devices.
Routine receiving must not require Codex, manual importing, forwarding through
AOL or a custom terminal launcher. Internet senders do not need individual
allowlist approval. Suspicious mail should be visible in an appropriate Junk or
quarantine folder rather than disappearing into an operator-only archive.

Continue supporting Auroraixion/Codex message and file exchange without a
copy/paste handoff. The existing work is a useful foundation, but HTTP/terminal
access alone does not meet the standard mail-client goal. Outgoing relay use must
require authentication and enforce each account's permitted sender addresses;
this must never become an open relay.

## Direction
- Keep the C service and versioned API for agent and custom-client integration.
  Established protocol services and adapters may complement the core; the C core
  does not have to implement IMAP or SMTP from scratch.
- Provide IMAP mailbox access and authenticated SMTP submission with encrypted
  connections, separate account credentials and mailbox authorization.
- Own the message store and retrieval path; do not assume Gmail, Outlook, Hostinger, or any external mailbox provider.
- Keep the custom API private. Preserve managed inbound receiving and the
  existing authenticated outbound relay where suitable. Remote mail-client access
  is now a required capability. Select and document either direct encrypted
  access or VPN access before network deployment; direct inbound SMTP hosting is
  not required to achieve that capability.
- Attachments matter because this is intended to make Windows-to-Codex file handoff easy.
- Maintain one authoritative mailbox store and preserve original MIME messages.
  Agent access and ordinary mail clients must not develop different mailbox views.
- Deliver a complete, tested setup and migration path, not just protocol servers
  or a list of packages. See [the end-to-end proposal](docs/MAIL_CLIENT_SUPPORT_PROPOSAL.md)
  for architecture, rollout, acceptance criteria and outstanding decisions.

## Work safely
- This session runs as Linux user `maildev`; keep project files and service data under `/home/maildev`.
- Do not add `maildev` to the `mediaspacedev` group or grant it access to MediaSpace.
- Develop and verify configuration and migration in the isolated project workspace.
- This brief update approves planning the expanded goal; it does not install
  services, publish network endpoints or migrate live mail. Carry out deployment
  using the required administrator permissions and a reviewed concrete plan.
