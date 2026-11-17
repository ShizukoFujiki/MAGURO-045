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

## Pointing the HTTP adapter at another isolated mailbox

The adapter still serves one Dovecot account per process, but its account and
connection details can be set through the service environment instead of editing
the script. Supported settings are:

| Variable | Default | Purpose |
|---|---|---|
| `MAILBRIDGE_IMAP_ACCOUNT` | `pilot-test@hymecymeyseh.fun` | Exact login and API mailbox identity |
| `MAILBRIDGE_IMAP_HOST` | `127.0.0.1` | Dovecot IMAPS address; must be loopback |
| `MAILBRIDGE_IMAPS_PORT` | `19993` | Local IMAPS listener port; standard port 993 is also accepted |
| `MAILBRIDGE_IMAP_TLS_NAME` | `localhost` | Name checked against the Dovecot certificate |
| `MAILBRIDGE_IMAP_PASSWORD_FILE` | `.runtime/dovecot-sidecar/pilot-password` | Private Dovecot account password file |
| `MAILBRIDGE_IMAP_CA_FILE` | `.runtime/dovecot-sidecar/certs/server.pem` | CA or certificate used to verify Dovecot TLS |
| `MAILBRIDGE_API_TOKEN_FILE` | `.runtime/server.token` | Private token used by the Mailbridge HTTP client |
| `MAILBRIDGE_IMAP_API_PORT` | `8789` | HTTP adapter port; it always binds to loopback |
| `MAILBRIDGE_DOVECOT_RUNTIME` | `.runtime/dovecot-sidecar` | Base used for default password and certificate paths |

The API token and password files must be regular files owned by the service user
with no group or other permissions. The HTTP API and IMAPS connection remain
loopback-only. A separate process and private token are needed for each mailbox;
this does not provision Dovecot accounts or create an account directory. Keep
the default disposable account for the acceptance experiment until another
isolated account has been provisioned and verified.

Secret-free starting templates for a user-service override are tracked at
[`deploy/systemd/mailbridge-imap-api-sidecar.env.example`](../deploy/systemd/mailbridge-imap-api-sidecar.env.example)
and
[`deploy/systemd/mailbridge-imap-api-sidecar.service.d/20-local-account.conf.example`](../deploy/systemd/mailbridge-imap-api-sidecar.service.d/20-local-account.conf.example).
For another mailbox, the uninstalled per-account unit template is tracked at
[`deploy/systemd/mailbridge-imap-api-sidecar@.service`](../deploy/systemd/mailbridge-imap-api-sidecar@.service).
It reads a separate private file named
`.runtime/imap-api-sidecar-<instance>.env` and starts only the API adapter; it
does not require, restart, or replace the existing pilot Dovecot or adapter
units. Start an instance only after its mailbox, TLS files, secret files, and
free loopback API port have been confirmed.
The secret-free [`claude` staging environment example](../deploy/systemd/mailbridge-imap-api-sidecar-claude.env.example)
contains only values reported on Nov 16; unresolved TLS identity and file
locations remain placeholders. It is not an active configuration.
The server administrator should fill the environment file with confirmed
staging paths and account settings, keep it private, and create the password
file and CA file on the server. Do not send passwords or copy a production
credential into the pilot. The example drop-in is not installed, and the
running service has not been restarted or reconfigured.

### Staging handoff checklist

Before runtime verification, the administrator should provision one disposable
mailbox and provide these non-secret values in the change record:

| Required value | Example or constraint |
|---|---|
| Staging mailbox address | Exact address to configure as `MAILBRIDGE_IMAP_ACCOUNT`; it must be one of the poller's supported recipients. |
| IMAPS endpoint | Host must resolve to loopback from the adapter; provide the local IMAPS port. |
| TLS identity | Certificate hostname plus the on-host CA/certificate file path used to validate it. Certificate verification stays enabled. |
| Credential file path | On-host path for the disposable account password file; provide no password in email, chat, or Git. |
| Adapter paths and port | Private API-token file path, Dovecot runtime directory, and an unused loopback API port. No token value is shared. |
| Account scope | Confirm the account is isolated, can receive synthetic mail only, and has no production credentials or data. |

After those values are recorded, configure a separate adapter process and
private token for that mailbox. Keep the poller's `import_backend` at `c-api`
until a controlled test uses an isolated archive and spool. Runtime acceptance
must verify TLS, authenticated mailbox access, original MIME and attachment
readback, retry idempotency, and acknowledgment ordering. A successful adapter
health response alone does not verify message delivery. Do not restart the
current pilot or change any live poller as part of this handoff.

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
rejection. DATA is blocked until visible From-header ownership enforcement and
the disposable runtime test are ready.

1. Follow the planning-only [installation and rollback plan](MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md)
   before preparing an administrator installer. maildev does not have sudo
   access. Package/service impact and the existing Postfix baseline must be
   reviewed so installation cannot unintentionally replace configuration or
   start public listeners before authentication/TLS are ready.
2. Integrate Postfix submission with Dovecot authentication, encrypted port 587,
   explicit sender ownership, and the existing authenticated outgoing relay.
   Test unauthenticated relay denial and unauthorized sender rejection before
   any external sends. This pilot does not test Postfix or actual AOL delivery.
3. Runtime-verify the optional poller raw-message backend against an isolated
   Dovecot account. Confirm original MIME delivery, source-key idempotency,
   readback/ack ordering and retry recovery before considering any live archive
   consumer. Then add client-visible Junk handling and account/alias routing.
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
