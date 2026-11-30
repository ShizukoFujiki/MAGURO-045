# iOS Mail acceptance

Status: the checklist is prepared; public client readiness is not established.

## Before configuring the iPhone

Do not enter mailbox credentials until the owner-approved hostname has public
DNS, a trusted and renewable certificate, reachable IMAPS on TCP 993 and SMTP
submission on TCP 587, and an individual mailbox credential. The server must
use the same canonical mailbox store for IMAP, Mailbridge API and delivery.
Backup restore, retention, arrival reconciliation and rollback must also pass.

Once the endpoint is provisioned, run this read-only preflight from a computer
on a network outside the server's LAN:

```sh
python3 scripts/check_mail_client_endpoint.py postoffice.hymecymeyseh.fun --json
```

It checks globally routable DNS, hostname-verified IMAPS TLS, SMTP STARTTLS,
whether both services advertise PLAIN or LOGIN password authentication, and
that SMTP AUTH is not advertised before STARTTLS. It does not use credentials,
read a mailbox, send mail, or change server settings. A pass
is only a network and TLS preflight; it does not prove login, delivery, or
successful sending. Do not use the temporary `localhost` certificate or a
loopback-only listener as public readiness evidence.

## iPhone account settings

In **Settings → Apps → Mail → Mail Accounts → Add Account → Other → Add Mail
Account → IMAP** (labels vary by iOS version), enter:

| Setting | Value |
|---|---|
| Name | Owner's display name |
| Email | Full provisioned Mailbridge address |
| Username | Full email address unless the administrator documents otherwise |
| Password | Individual mailbox credential, entered on the iPhone |
| Incoming host | Confirmed public mail hostname |
| Incoming security | IMAP over SSL/TLS, port 993 |
| Outgoing host | Same confirmed public mail hostname |
| Outgoing security | STARTTLS, port 587, authentication required |
| Outgoing username/password | Full email address and its credential |

Never bypass certificate warnings or switch to plaintext to make setup pass.

## Acceptance checks

Perform these on cellular or another network outside the server LAN, using the
owner-approved pilot mailbox and controlled Proton/AOL recipients:

- Account setup completes with normal certificate validation.
- New plain-text and HTML messages reach the correct Inbox automatically.
- Reading a message updates read state across Mailbridge clients.
- Multiple attachments keep their original filenames and bytes.
- Sending and replying work; verify actual receipt and one Sent copy.
- Inbox, Sent, Drafts and Junk behave consistently across clients.
- Restart, reboot and a rehearsed restore do not lose or duplicate mail.
- Unauthorized sender use and unauthenticated relay are rejected.

Record date, iOS version, network type, hostname, message IDs, results and
sanitized errors. Do not record passwords, message bodies, login links or keys.
