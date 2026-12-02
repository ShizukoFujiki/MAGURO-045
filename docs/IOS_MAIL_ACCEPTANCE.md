# iOS Mail acceptance

Status: the one-mailbox Apple Mail pilot works over Tailscale. Public client
readiness is not established.

## Verified private pilot and public-access status — December 2, 2026

Auroraixion reports the selected iPhone mailbox signed in over IMAPS on port
993 and sent through authenticated SMTP submission on port 587 while connected
to Tailscale. A controlled AOL message, including attachments, arrived in the
iPhone Inbox; pilot outbound mail reached AOL. Reconnecting Tailscale recovered
one transient DNS error. This verifies the private pilot path only.

New mail for the pilot address is routed to Dovecot. Historical mail remains in
the legacy store, and other recipients retain their existing routes. The pilot
does not establish a complete historical import or a publicly reachable service.

DevOps reports that the server has global IPv6 addresses and a default IPv6
route, but inbound IPv6 has not been verified. The Linksys reports a private
WAN IPv4 address; its IPv6 firewall controls were not exposed through UPnP.
DevOps is checking **Security → Firewall → IPv6 Port Services** in the router
dashboard. Public DNS, router firewall, and mail-service changes have not been
made. Keep using the working Tailscale pilot until the external path is
reviewed and accepted.

Before public cellular testing, confirm inbound IPv6 reachability and address
stability (or select an owner-approved TCP relay), review narrow router and host
firewall rules for only the required mail ports, verify the listener bindings
and trusted hostname certificate, and publish the matching DNS record only
after those gates pass. Then run the read-only preflight below from outside the
server LAN and complete the iPhone acceptance checks with Tailscale disabled.
Do not treat the server's global IPv6 address alone as proof of inbound access.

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
