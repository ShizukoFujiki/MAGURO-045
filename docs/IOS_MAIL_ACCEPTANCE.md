# iOS Mail acceptance run sheet

Status: ready for use after the service and network gates below pass. This is
an acceptance plan, not evidence that the current server is reachable from an
iPhone.

## Readiness gates

Do not enter credentials into iOS Mail until an administrator confirms all of
these for the owner-selected test mailbox:

- A stable, owner-approved mail hostname has working public DNS. The proposed
  hostname is `postoffice.hymecymeyseh.fun`; confirm it before using it.
- A trusted, unexpired certificate covers that exact hostname and renews
  automatically. The staging certificate for `localhost` is not suitable.
- The selected host has working public IMAPS on TCP 993 and authenticated SMTP
  submission on TCP 587. Both listeners require TLS; SMTP authentication must
  be disabled before STARTTLS.
- The mailbox has an individual login credential, a documented recovery and
  revocation path, and an authorized sender/alias mapping. Do not send passwords
  or recovery material in email or commit them to Git.
- IMAP, Mailbridge API, inbound delivery and SMTP submission operate on the
  same canonical mailbox store. The loopback Dovecot staging account is not the
  production store.
- Backup restore, retention, arrival reconciliation and rollback have passed
  the administrator's production gates.

## iPhone account settings

Before entering an account password, run this read-only preflight from a
computer on a network outside the server's LAN:

```sh
python3 scripts/check_mail_client_endpoint.py postoffice.hymecymeyseh.fun --json
```

It checks for a globally routable DNS address, a hostname-verified IMAPS TLS
connection, and SMTP STARTTLS with an advertised AUTH mechanism. It uses no
credentials and sends no email. A passing result is only a network/TLS
preflight; it does not prove account login, mailbox delivery, or sending. Do not
run the check against the temporary `localhost` certificate or treat a
loopback-only staging listener as public readiness.

Use **Settings → Apps → Mail → Mail Accounts → Add Account → Other → Add Mail
Account → IMAP**. The exact menu labels can vary by iOS version.

| Setting | Value |
|---|---|
| Name | Owner's display name |
| Email | Full provisioned Mailbridge address |
| Username | Full email address, unless the administrator documents otherwise |
| Password | Individual mailbox credential, entered directly on the device |
| Incoming host | Confirmed public mail hostname |
| Incoming port/security | 993, IMAP over SSL/TLS |
| Outgoing host | Same confirmed public mail hostname |
| Outgoing port/security | 587, STARTTLS; authentication required |
| Outgoing username | Full email address |
| Outgoing password | Same mailbox credential, unless separately provisioned |

Do not bypass a certificate warning or switch to plaintext to make setup pass.
Record the error and stop for the administrator to diagnose it.

## Acceptance checks

Run first on cellular or another network outside the server's LAN. Use only the
owner-approved pilot mailbox and controlled Proton/AOL test recipients.

- Account setup completes without a certificate override; server identity and
  TLS are verified for both protocols.
- A newly delivered plain-text and HTML message appears in Inbox automatically.
- Opening a message updates its read state, and that state is consistent in the
  other Mailbridge client.
- A message with multiple attachments downloads with the original filenames
  and byte contents.
- Sending to the controlled test recipients succeeds; verify actual receipt,
  inspect headers and confirm the message appears once in Sent.
- Reply from the external recipient returns to the same mailbox.
- Inbox, Sent, Drafts and Junk folder behavior is consistent across clients.
- Restart/reboot and a rehearsed restore do not lose or duplicate messages.
- Confirm unauthorized sender use and unauthenticated relay are rejected.

Record the test date, iOS version, network type, hostname, test message IDs,
observed results and sanitized error text. Do not place passwords, message
bodies, login links or private keys in the report.

## Current status

The loopback Dovecot/API pilots exercise synthetic IMAP, draft and queue-handoff
flows. Their temporary certificate, localhost names and loopback-only listeners
cannot be used by iOS Mail over the Internet. Public DNS/TLS/993/587, the
production canonical store, account recovery and full backup/rollback remain
unverified. See the [installation and rollback plan](MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md)
for ownership and change controls.
