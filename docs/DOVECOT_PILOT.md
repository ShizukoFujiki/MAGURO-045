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
records the isolated staging paths and TLS name. The live private environment,
password, API token, Dovecot runtime, and systemd services are separate from the
existing pilot.

### Staging handoff checklist

The Claude staging instance was provisioned on November 19, 2026, in its own
runtime and user-level services. It listens on loopback IMAPS `127.0.0.1:19994`,
LMTP `127.0.0.1:2025` for synthetic delivery, and adapter HTTP `127.0.0.1:8790`.
Its certificate SAN is `localhost`. A separate random IMAP password and adapter
token are stored in mode-0600 files under `.runtime`; their contents are not
logged or included in this repository. The current pilot Dovecot and adapter
remain active and unchanged.

One synthetic message was delivered over LMTP, authenticated through
certificate-verified IMAPS, listed and read through the Mailbridge adapter, and
its attachment downloaded byte-for-byte. No external delivery or production
mail was involved. This confirms the basic staging API/IMAP path; it does not
change the production inbound backend or establish public mail-client access.

The terminal-client acceptance also passed: inbox listing preserved an unread
message, opening it marked it read, and compose/download/attachment replacement
kept the message in `Drafts` without sending SMTP. Attachment upload and
replacement append new draft revisions; older revisions remain because this
pilot Dovecot build rejects the `Deleted` flag. The staging mailbox therefore
contains synthetic acceptance messages and draft revisions.

On Nov 25, the Claude staging acceptance was rerun after the adapter health,
custom-folder, and secret-file changes. It passed the Dovecot-backed health
check, unread/read state, repeatable Junk move, creation and listing of an empty
custom folder, draft creation, and attachment download/replacement. It sent no
Internet mail. The `mailbridge-imap-api-sidecar-claude.service` unit remained
active after the run. The check also leaves synthetic messages, drafts, and the
`Custom Projects 2026` folder in the disposable staging mailbox.

Client-triggered Junk handling is now implemented in the adapter and terminal
client. `junk` lists the Junk folder; `junk MESSAGE_ID` moves an Inbox message
there and can be retried safely. The route rejects drafts and sent items. The
synthetic staging check passed the move, repeat request, Junk/Inbox visibility,
and draft rejection cases.

The adapter and terminal client also support recoverable deletion through the
Trash folder. `trash` lists Trash; `trash MESSAGE_ID` moves the selected message
there with IMAP MOVE. This avoids relying on the pilot Dovecot build's
unsupported `\Deleted` flag. If a request times out, inspect Trash before
retrying: messages without a Mailbridge pilot ID use a folder-based identifier
that changes when moved. The normal `\Seen`, folder, and Junk capabilities
remain separate. On 2026-11-29, the isolated Claude staging acceptance verified
the feature advertisement, move from Inbox, Trash listing, disappearance from
Inbox, and a repeated request for a message with a stable Mailbridge pilot ID.
The check sent no Internet mail.

The adapter now exposes selectable IMAP folder names at `GET /v1/folders` and
advertises the `imap-folders` health feature. The terminal client adds `folders`
to list available names and `folder "NAME"` to list messages in one, including
empty-folder visibility in the folder list. The legacy C file-store API does
not advertise this feature; use the Dovecot adapter endpoint for these commands.

The adapter can also accept explicitly configured aliases through
`MAILBRIDGE_IMAP_ALIASES`. An alias uses the primary mailbox's Dovecot account,
password, and API token; it does not create a separate inbox or login. The
Robinhood alias is assigned to `auroraixion@hymecymeyseh.fun`; its adapter must
set `MAILBRIDGE_IMAP_ACCOUNT=auroraixion@hymecymeyseh.fun` and
`MAILBRIDGE_IMAP_ALIASES=robinhood@hymecymeyseh.fun`. The inbound poller routes
the alias through the Auroraixion adapter and verifies the imported source
before acknowledging it. DevOps must apply that environment to the deployed
Auroraixion adapter; changing the project does not change the live `/opt`
poller or service configuration. The isolated Claude staging unit keeps its
separate test-only alias configuration.

The adapter's `/v1/health` response now authenticates to its configured IMAP
account, selects `INBOX`, and parses the selectable mailbox list before
returning `status: ok`. If Dovecot is unavailable, authentication or mailbox
selection fails, or the mailbox list is unsupported, the endpoint returns HTTP
503 instead of advertising a healthy mailbox connection. This checks the
adapter-to-Dovecot path; it does not validate external DNS, public TLS, SMTP
submission, or Internet delivery.

The staging settings are:

| Required value | Example or constraint |
|---|---|
| Staging mailbox address | `claude@hymecymeyseh.fun`; supported by the inbound importer. |
| IMAPS endpoint | `127.0.0.1:19994`. |
| TLS identity | SAN `localhost`; certificate at `.runtime/dovecot-claude-staging/certs/server.pem`. |
| Credential file path | `.runtime/dovecot-claude-staging/claude-password`, mode 0600. Do not disclose its contents. |
| Adapter paths and port | Token file `.runtime/imap-api-sidecar-claude.token`, mode 0600; runtime `.runtime/dovecot-claude-staging`; loopback API port `8790`. |
| Account scope | Separate disposable Dovecot runtime. Synthetic LMTP only; no public SMTP listener. |
| Outbound adapter setting | `MAILBRIDGE_ENABLE_OUTBOUND=0` by default. The optional send path requires an explicit `1` and an absolute executable `MAILBRIDGE_SENDMAIL_PATH`; the persistent staging unit stays disabled. |

At startup and on use, the adapter opens the API token and IMAP password without
following symlinks, then checks that each is a regular file owned by the service
user with mode `0400` or `0600`. The values are never included in errors or
logs.

The staging units are `mailbridge-dovecot-claude-staging.service` and
`mailbridge-imap-api-sidecar-claude.service`. A retry acceptance check against a
synthetic in-process archive and private spool verified that a receipt-write
failure leaves the item pending, retrying reuses the same Mailbridge message,
the receipt is written only after full verification, and a missing local receipt
can be recovered without duplication. This did not contact Cloudflare. Keep the
poller's `import_backend` at `c-api`; production cutover still requires a
separately authorized rollout. Do not expose these loopback services publicly
or change the current pilot.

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
rejection. A pilot-only visible-From Milter and its local policy/Unix-socket
tests are now present at `scripts/submission_from_filter.py` and
`tests/submission_from_filter.py`. It captures and discards accepted synthetic
messages; it has no delivery mode. DATA remains blocked in the staged Postfix
configuration until the filter is integrated and runtime-tested in a
disposable instance.

1. **Administrator installation remains pending.** Follow the planning-only
   [installation and rollback plan](MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md)
   before preparing an administrator installer. maildev does not have sudo
   access. Package/service impact and the existing Postfix baseline must be
   reviewed so installation cannot unintentionally replace configuration or
   start public listeners before authentication/TLS are ready.
2. **Standard SMTP submission remains pending.** Integrate Postfix submission
   with Dovecot authentication, encrypted client access, explicit sender
   ownership, and the existing authenticated outgoing relay. The staged
   Postfix policy still rejects message DATA; it is not an active listener. Test
   unauthenticated relay denial and unauthorized sender rejection before any
   external sends. The Dovecot API's opt-in sendmail handoff below does not
   provide an SMTP submission service for iOS or desktop mail apps.
3. **Inbound adapter and client behavior are verified in isolation.** The
   optional poller raw-message backend passed synthetic archive tests for
   original-message readback, source-key idempotency, acknowledgment ordering,
   and retry recovery. Terminal-client read state, Junk handling, and explicit
   alias routing also passed isolated staging acceptance. The live poller still
   uses `c-api`; no production inbound consumer or cutover was enabled.
4. **Shared authoritative storage remains pending.** Connect the C API to the
   same Dovecot mailbox store. Do not activate a second unrelated live mailbox
   view. Reconcile preserved historical originals and internal messages before
   cutover.
5. **The adapter's sendmail handoff is implemented and fake-tested.** It moves a
   draft to
   `Outbox` before invoking sendmail, records queue acceptance by moving it to
   `Sent`, and refuses retries once an attempt is recorded. A failed or timed-out
   send remains `Outbox` and requires operator review because queue acceptance
   may be uncertain. The persistent Claude staging unit does not enable this
   feature. On 2026-11-19, `tests/claude_staging_outbound_acceptance.py` passed
   against the isolated Claude Maildir with a blocking fake sendmail executable:
   the test observed `attempted` before fake queue acceptance, `queued` after
   acceptance, verified the message and attachment, and confirmed a retry did
   not invoke sendmail again. It made no Internet send. This does not configure
   public SMTP submission or prove recipient delivery.
6. **Public phone/desktop access remains blocked on infrastructure.** Install the
   replacement router and repeat LAN/WAN checks. Provision public hostname DNS,
   a trusted renewing certificate, and narrowly scoped forwarding for 993/587.
   Verify from outside the LAN with actual desktop and phone clients.
7. Pilot one actual mailbox, confirm external sending/receiving, multiple
   attachment fidelity and usable HTML links, then migrate other accounts and
   verify restart/reboot and backup restoration.

References: [Dovecot rootless testing](https://doc.dovecot.org/2.4.2/core/config/rootless.html),
[Dovecot/Postfix integration](https://doc.dovecot.org/2.4.2/howto/virtual/postfix.html),
[Postfix SASL](https://www.postfix.org/SASL_README.html).
Authentication socket test: [Dovecot auth protocol](https://doc.dovecot.org/2.4.2/developers/design/auth_protocol.html).
