# Local Dovecot pilot

Implemented 2026-10-13 for the selected server hostname
`postoffice.hymecymeyseh.fun`. This is an isolated protocol test, not a live
mailbox installation or cutover.

## Verified flow

`scripts/dovecot_pilot.py` starts Ubuntu Dovecot 2.4.2 on temporary loopback
ports with disposable accounts and Maildir storage. It delivers a synthetic
original MIME message through LMTP, then retrieves it through encrypted IMAP.
The client verifies a temporary certificate including the selected hostname;
it does not disable certificate checks.

Checks cover HTML and two attachments preserved byte-for-byte after added
delivery headers, invalid password rejection, separate account inboxes,
unknown recipient rejection, folder creation, and read state retained across
client reconnection. Each account has a separate temporary password. Credentials,
mail, certificates and logs are removed after the test, and the server stops.

Extended 2026-10-14: the pilot also exposes a private Unix authentication socket
and exercises Dovecot's auth-client protocol with `service=smtp`, as used by
Postfix SASL. Both disposable accounts authenticate with their own passwords;
cross-account passwords and unknown users are rejected. The returned identity
must match the requested account. This verifies the authentication backend,
not an SMTP submission listener, sender ownership, or relay restrictions.

The test runs as maildev. Bubblewrap supplies a temporary filesystem view for
package paths; this is not the production process-isolation configuration. The
optional Pigeonhole settings module is masked in the test because Sieve is not
part of this pilot. System Postfix, Cloudflare routing, the C store and the active
inbound timer are untouched. No actual incoming email is delivered to the pilot.

## Reproduce on this Ubuntu 26.04 host

Dependencies: Python 3, OpenSSL, bubblewrap, dpkg-deb, and the extracted Ubuntu
packages. Download in `.runtime/dovecot-pilot/packages`:

```sh
apt download dovecot-core dovecot-imapd dovecot-lmtpd libpcre2-32-0 libexttextcat-2.0-0
```

From the project root, extract into the private runtime workspace:

```sh
python3 - <<'PY'
from pathlib import Path
import subprocess
root = Path('.runtime/dovecot-pilot/root')
root.mkdir(parents=True, exist_ok=True)
for package in Path('.runtime/dovecot-pilot/packages').glob('*.deb'):
    subprocess.run(['dpkg-deb', '-x', str(package), str(root)], check=True)
PY
python3 scripts/dovecot_pilot.py
```

Package versions used: Dovecot 2.4.2+dfsg1-3ubuntu2.1. Network download, local
sockets, and unprivileged namespaces require the execution permissions used in
this session. No sudo installation was performed.

## Next stages

Prepared 2026-10-15: [staged Postfix submission policy](../deploy/postfix-pilot/README.md)
with a loopback high-port listener, required STARTTLS, Dovecot SASL, exact
envelope sender ownership and authentication-only relay rules. Installed Postfix
parses the draft and verifies sender-map lookups via
`python3 tests/submission_config.py`. This does not start SMTP or prove runtime
rejection. An experimental, test-only Python Milter now checks that the
authenticated account owns exactly one valid visible From address. Its offline
protocol and authorization tests pass, including a local Unix-socket run with a
temporary capture sink. It is not wired into the staged Postfix config or
verified against a running SMTP instance. DATA remains blocked until an
isolated Postfix capture-sink runtime test is ready. The prototype is not
intended for production and must be removed or replaced before production.

Update 2026-11-28: the test-only Milter binds Postfix's `auth_authen` macro to
the corresponding `MAIL FROM` event and clears identity after end-of-message
and abort. A later SMTP transaction cannot inherit a previous identity when
its macro is missing or duplicated. Earlier offline Milter and Unix-socket
capture checks passed. This remains Milter protocol testing; Postfix
interoperability and client SMTP submission are still unverified.

Update 2026-11-29: the separate capture profile now includes Postfix's private
queue-processing services while exposing only its loopback SMTP listener. It
routes to a loopback `smtp-sink` capture endpoint and has a documented command
for storing synthetic messages with restrictive permissions. Neither the
profile nor the sink has been started; an administrator must still provision
the isolated paths and exercise the integrated SMTP/Milter flow.

1. Follow the planning-only [installation and rollback plan](MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md)
   before preparing an administrator installer. maildev does not have sudo
   access. Package/service impact and the existing Postfix baseline must be
   reviewed so installation cannot unintentionally replace configuration or
   start public listeners before authentication/TLS are ready.
2. Integrate Postfix submission with Dovecot authentication, encrypted port 587,
   explicit sender ownership, and the existing authenticated outgoing relay.
   Test unauthenticated relay denial and unauthorized sender rejection before
   any external sends. This pilot does not test Postfix or actual AOL delivery.
3. Implement raw-archive delivery into the authoritative mailbox backend with
   durable delivery confirmation, stable source identifiers, retry recovery and
   client-visible Junk handling. Replace the current one-attachment extraction
   path for migrated mailboxes.
4. Connect the C API to that same authoritative backend. Do not activate a second
   unrelated live mailbox view. Reconcile preserved historical originals and
   internal messages before cutover.
5. Install the replacement router and repeat LAN/WAN checks. Provision public
   hostname DNS, a trusted renewing certificate, and narrowly scoped forwarding
   for 993/587. Verify from outside the LAN with actual desktop and phone clients.
6. Pilot one actual mailbox, confirm external sending/receiving, multiple
   attachment fidelity and usable HTML links, then migrate other accounts and
   verify restart/reboot and backup restoration.

References: [Dovecot rootless testing](https://doc.dovecot.org/2.4.2/core/config/rootless.html),
[Dovecot/Postfix integration](https://doc.dovecot.org/2.4.2/howto/virtual/postfix.html),
[Postfix SASL](https://www.postfix.org/SASL_README.html).
Authentication socket test: [Dovecot auth protocol](https://doc.dovecot.org/2.4.2/developers/design/auth_protocol.html).
