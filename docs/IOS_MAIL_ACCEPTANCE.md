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

DevOps's later December 2 network check supersedes the earlier global-IPv6
observation: the Linksys showed private IPv6 on WAN and LAN, while Ubuntu
selected a private source address and its public IPv6 addresses were deprecated.
Direct inbound IPv6 on the current connection is therefore not established.
No public relay, DNS, router firewall, or mail-service change has been made.

The current candidate is an always-on computer on a separate internet
connection, after its public reachability and router access are verified, with a
WireGuard tunnel back to `hymecymeyseh`. That topology has not yet been set up or
tested. Before public cellular testing, confirm the tunnel and narrowly scoped
routing for IMAPS 993 and SMTP submission 587, review host and router firewall
rules, verify listener bindings and the trusted certificate for the mail
hostname, then publish matching DNS. Run the read-only preflight below from
outside the server LAN and complete iPhone acceptance with Tailscale disabled.
Keep the working Tailscale pilot until those checks pass.

## Current listener check — December 9, 2026

A read-only socket check found SMTP submission on TCP 587 bound to the
Tailscale address only. IMAPS on TCP 993 was bound to the Tailscale address
and loopback. Neither service was observed listening on the server's physical
network interface, so these listeners do not provide a no-Tailscale client
path. This is a point-in-time observation, not proof of public reachability.
Before changing bindings, identify the process that owns each listener and
confirm the verified external-host/WireGuard route and firewall plan with
DevOps. Keep the current pilot configuration until that work is approved and
tested.

## Relay handoff status — December 10, 2026

Auroraixion's follow-up verification confirms the dedicated Dovecot IMAP and
Postfix services are active, but the listener bindings remain Tailscale-only
for TCP 993 and TCP 587; IMAPS also listens on loopback. No WireGuard interface
is present on the server, and `postoffice.hymecymeyseh.fun` has no public A or
AAAA record. No live settings were changed.

DevOps is confirming the candidate relay host, router WAN/public IPv4 match,
external reachability, and intended WireGuard peer and route. After that is
verified, the proposed path is for the relay to forward only TCP 993 and 587
through WireGuard to the server's tunnel address. The origin firewall should
allow those ports from the relay only, while retaining the working Tailscale
listeners. Preserve TLS to the mail hostname and use a dedicated submission
listener that retains sender ownership and relay restrictions. These steps
remain pending; they are not evidence of a configured or tested public path.

## Before configuring the iPhone

Do not enter mailbox credentials until the owner-approved hostname has public
DNS, a trusted and renewable certificate, reachable IMAPS on TCP 993 and SMTP
submission on TCP 587, and an individual mailbox credential. The server must
use the same canonical mailbox store for IMAP, Mailbridge API and delivery.
Backup restore, retention, arrival reconciliation and rollback must also pass.

Once the endpoint is provisioned, run this read-only preflight from a computer
on a network outside the server's LAN, such as a Windows laptop connected to a
phone hotspot. Running it on the server or on the server's home Wi-Fi does not
verify outside reachability.

```sh
python3 scripts/check_mail_client_endpoint.py postoffice.hymecymeyseh.fun --json
```

In Windows PowerShell, from the repository directory:

```powershell
python .\scripts\check_mail_client_endpoint.py postoffice.hymecymeyseh.fun --json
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
