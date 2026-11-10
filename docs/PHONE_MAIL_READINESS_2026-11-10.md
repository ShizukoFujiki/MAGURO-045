# Phone mail readiness — November 10, 2026

The goal is a one-mailbox pilot on the existing Ubuntu server with ordinary
phone access that does not require a VPN for ongoing use. No new paid hosting or
provider is planned. A Tailscale-only connection may be used for a short private
staging check, but is not the target service experience. Merging PR #25 did not
deploy it; Auroraixion
reports its isolated queue acceptance passed on merged commit
`9500cf341ae8041750cec6ef025583c920793350` (see
[queue staging](SUBMISSION_QUEUE_STAGING.md)).

## Current evidence

- Latest read-only live check from Jellyfindev: Postfix active with SMTP only at
  `127.0.0.1:25`; Dovecot masked and inactive; no listeners on 993 or 587.
- November 10 public DNS checks returned no A/AAAA records for
  `mail.hymecymeyseh.fun` or `postoffice.hymecymeyseh.fun`; the domain MX records
  point to Cloudflare. The server is `192.168.1.46` behind gateway `192.168.1.1`
  and has globally scoped IPv6 addresses. The current public egress IPv4 is
  `68.192.241.140`, matching Auroraixion's independent observation. The gateway
  responds with a Linksys Smart Wi-Fi page, but its WAN status requires login.
  Router forwarding, firewall policy, ISP inbound reachability and IPv6
  reachability from an external network have not been verified. Tailscale
  `100.75.180.84` is available only for temporary private staging; public client
  access needs verified DNS and an inbound path.
- Auroraixion's isolated queue test passed authentication/TLS, relay and sender
  ownership, MIME preservation, queue ID retention across orderly restart, and
  temporary failure when the filter was offline. No live service or mailbox was
  changed. Power-loss recovery and phone acceptance remain untested.
- Owner phones are reported enrolled in Tailscale, although current online state
  varies. This does not establish a mail endpoint or live account configuration.
- DevOps backup coverage and a maintenance window are not yet confirmed in the
  available mail.
- `maildev` cannot run sudo or read root-only logs/results. Administrator
  installation and evidence handoff are required.
- Readable `/var/backups` entries are operating-system package metadata. Maildev
  cannot inspect root-only backup folders; no mailbox backup or restore has been
  verified from this account.

## Decisions needed before live deployment

1. The owner selected `auroraixion@hymecymeyseh.fun` as the first phone pilot
   mailbox. Confirm this account is provisioned in the reviewed mailbox backend
   and map its incoming imports before configuring a phone.
2. Public access without Tailscale needs a reachable hostname, trusted renewing
   certificate and verified inbound port forwarding/ISP support. Confirm the
   selected phone and Apple Mail or Outlook before the acceptance test. A
   temporary Tailscale check can validate mailbox behavior sooner, but does not
   complete the public-access goal.
3. DevOps confirms what backs up the selected mailbox, imported originals,
   delivery journal/receipts, configuration and credentials; off-server copy,
   retention and an isolated tested restore, including mail accepted after a
   checkpoint.
4. Auroraixion provides the reviewed live Dovecot/Postfix entrypoint, paths/units,
   credential enrollment/recovery process, exact rollback, and a maintenance
   window. Keep Dovecot masked and public ports closed until this review.

## Acceptance sequence

1. Review the actual installed Dovecot/Postfix versions and prepared mail-team
   configuration. Preserve the working loopback signup relay and existing store.
2. Stage one private mailbox with durable storage, inbound import mapping, TLS,
   password authentication and exact sender ownership. No shared or guessed
   password in chat, email or Git.
3. From the selected access route, verify hostname/certificate, IMAP 993, SMTP 587
   STARTTLS and AUTH ordering, wrong-password rejection, relay denial and
   cross-account sender rejection.
4. Verify an authorized synthetic message survives restart with attachments,
   test filter outage deferral, then deliver one owner-approved in/out message.
   Confirm provider status and receipt in the chosen phone app, Sent placement,
   read/move synchronization, reconnect, restore and rollback.

No public listener, DNS/certificate change, Dovecot unmask, mailbox migration,
password reset or live service restart has been performed for this readiness
review. Successful isolated tests are not a production deployment.
