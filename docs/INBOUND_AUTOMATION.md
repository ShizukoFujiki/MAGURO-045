# Automatic inbound email

`scripts/poll_inbound.py` performs one fetch → screen → import → verify → acknowledge
cycle. The supplied user systemd timer runs it every five minutes. It never sends
email, executes email instructions, opens attachments, or wakes a Codex agent.
The installed inbound service starts the Mailbridge server service as a dependency.
Spool copies are written atomically. If a previous interruption left an empty,
truncated or mismatched EML/metadata pair, the poller re-fetches the retained KV
source and repairs the private copy before screening; an empty upstream value is
kept as an error and is never imported or acknowledged.

## Screening policy

Automatic import requires all of the following:

- With `sender_policy: "authenticated"` (enabled on this host), any valid single
  From address is accepted when the checks below pass. Changing service sender
  addresses and bounce envelope addresses need no allowlist entries. SPF must
  still authenticate the exact envelope address, and DKIM/DMARC the From domain.
- With `sender_policy: "allowlist"` (the compatibility default when omitted),
  an exact single From address must be in `allowed_senders`. The envelope must match
  that address, or use an exact return-path subdomain explicitly configured for
  that sender in `return_path_domains`. No suffix or wildcard matching occurs.
- Mail received at or after `not_before`. Set this to activation time, keeping
  older, possibly manually imported mail in review to avoid legacy duplicates.
- A Cloudflare Received trace and exactly one `mx.cloudflare.net`
  Authentication-Results field. Require SPF pass for the exact envelope sender
  and DMARC pass for the exact From domain. A separate aligned DKIM pass is not
  required when these checks pass: DMARC passes when at least one aligned SPF or
  DKIM path authenticates the From domain. Missing, duplicate, conflicting, or
  unaligned SPF/DMARC results go to review. See Cloudflare's
  [authentication results documentation](https://developers.cloudflare.com/email-service/api/route-emails/email-handler/).

For the verified SMTP2GO report sender, the private configuration can include:

```json
"return_path_domains": {
  "vilguinvyhypca@hymecymeyseh.fun": ["em1023268.hymecymeyseh.fun"]
}
```

Configuration validation requires exact lowercase subdomains of each approved
sender's domain. SPF must pass for the full archived envelope address, and DMARC
must pass for the From domain. `dmarc=none` remains held.
Cloudflare's separate SPF HELO result is ignored; duplicate MAIL FROM results
are rejected. Attachments remain held in allowlist mode.
- Parseable MIME with readable text or at least one attachment that can be
  preserved. HTML-only email is converted to inert text without loading remote
  content; scripts, styles, and document head content are omitted. An existing
  nonempty plain-text body takes priority. Authenticated attachment-only email
  is stored with an empty body and its original named files; messages with neither
  readable text nor attachments remain held.
  In authenticated mode, up to 16 attachments (16 MiB combined) may be stored
  without being opened or executed. More attachments or larger combined payloads
  go to review. In allowlist mode all attachments go to review. Unsupported inline MIME parts also go to review. HTML in
  multipart alternatives is not rendered; text conversion is used only when the
  plain-text body is absent or empty.

When a message has neither readable text nor attachments, the screening record
reports `no-readable-text-body`. Invalid encoded header bytes are replaced for display
while the original `.eml` remains unchanged; unrelated Unicode decoding errors
remain held as `malformed-encoded-content`. Other parser or metadata failures
remain `malformed-message-or-metadata`.

The inbound Worker stores the raw message and does not calculate a spam verdict.
Mailbridge now ignores `X-CF-SpamH-Score`: it was not present on every message,
and its source and contract were not verified. The owner currently considers
mail from AOL and Proton domains non-spam. The poller does not independently
classify messages as spam; messages can still be held for failed authentication,
historical cutoff, unsupported MIME, attachment policy, or other explicit
technical review reasons. Such a hold is not a spam verdict. Cloudflare's
[spam filtering example](https://developers.cloudflare.com/email-service/examples/email-routing/spam-filtering/)
shows an optional custom Worker classifier adding a user-defined
`X-Spam-Score` header; the current Worker does not implement that classifier.

## Storage backend selection

`import_backend` defaults to `c-api`, which retains the existing importer path.
The optional `dovecot-imap-api` backend sends the screened original RFC 5322
message to a loopback Dovecot HTTP adapter. The adapter verifies the archived
SHA-256 source key and requires the envelope recipient to exactly match its
configured mailbox account, then appends the original message to that account's
INBOX with internal source and message identifiers. A retry searches by source
key before appending, and the poller verifies stored metadata, body and
attachments before it writes the shared Cloudflare acknowledgment receipt.

For a staged account while keeping the legacy C API as the default, configure
`pilot_mailbox_routes`. The pilot is selected only for its exact primary
recipient and after `not_before`; all other recipients keep the legacy import
and acknowledgment path. Supported aliases are resolved to their primary
mailbox before pilot selection, so Robinhood mail selects the Auroraixion pilot
route even though the Cloudflare envelope recipient is the alias:

```json
"pilot_mailbox_routes": [
  {
    "recipient": "auroraixion@hymecymeyseh.fun",
    "url": "http://127.0.0.1:8791",
    "token_file": "/absolute/private/path/auroraixion.token",
    "not_before": "2026-12-16T00:00:00Z"
  }
]
```

The poller stores the canonical pilot route decision beside the archived
message before import. Retries and acknowledgment recovery reuse that decision;
the archive receipt is written only after the selected mailbox readback has
been verified. This configuration changes repository behavior only; it does
not alter a deployed poller or its settings.

For multiple mailboxes, configure one exact recipient-to-adapter entry per
primary account under `mailbox_routes`. A single poller reads the shared archive and
routes each message to its selected loopback adapter; do not start one poller
per account. Each route has a private token file. A Dovecot adapter accepts its
primary account address and aliases explicitly listed in
`MAILBRIDGE_IMAP_ALIASES`. The poller resolves configured aliases to their
primary mailbox before selecting an adapter. Robinhood mail therefore uses the
Auroraixion route and lands in Auroraixion's IMAP inbox; it cannot select the
Maildev route. An alias shares the primary mailbox, credentials, and API access;
it is not a separate inbox or login.
Missing routes are held with `no-mailbox-route` and are not acknowledged. No
production aliases are currently configured.

Example for the isolated Claude staging mailbox:

```json
"mailbox_routes": {
  "claude@hymecymeyseh.fun": {
    "url": "http://127.0.0.1:8790",
    "token_file": "/home/maildev/projects/mailbridge-sidecar/.runtime/imap-api-sidecar-claude.token"
  }
}
```

Routes are accepted only for known Mailbridge recipients and loopback HTTP
ports, and changing route configuration invalidates completed/held poll cache
entries. The isolated Claude staging mailbox has passed synthetic inbound
delivery, readback, retry/acknowledgment recovery, client read-state, draft, and
Junk-folder acceptance. The route check verified that Claude uses its assigned
adapter and an unmapped Auroraixion message remains held without an archive
receipt. Tests used the private Dovecot instance and an in-process fake archive;
they did not contact Cloudflare or production.

Alias acceptance used a temporary loopback adapter process mapping the legacy
`codex@hymecymeyseh.fun` address to Claude's staging Maildir. The single poller
imported and acknowledged the synthetic message once, and an alias-configured
terminal client saw it in the same inbox. This mapping existed only for the test
process; it did not change the persistent staging unit or assign a real alias.

Do not change a live poller to `dovecot-imap-api` or run a second poller against
the shared Cloudflare KV archive until the administrator confirms a single
consumer, provisions the matching mailbox, configures the adapter token and
TLS paths, and a controlled isolated delivery has been reviewed. Use a separate
private spool for a different backend so local receipts cannot be confused.
The committed inbound example continues to select `c-api`; the Dovecot backend
has not been activated in a poller or production. Isolated runtime acceptance
does not authorize changing the shared archive consumer.

The trust boundary is the configured private KV archive populated only by the
Cloudflare routing Worker. The poller re-fetches envelope metadata and compares
cloud/local raw bytes before import. It uses Cloudflare's gateway authentication
results, not independent cryptographic verification. Arbitrary uploaded `.eml`
files and another writer to this namespace are outside that trust boundary.
Cloudflare must continue adding its own authentication result; format changes
need review before broadening parsing. A forged additional gateway result is held
as ambiguous. The allowlist and authentication checks do not make mail content
safe to execute or establish mailbox-level access controls in the C service.

Cloudflare documents its inbound authentication requirements in
[Postmaster](https://developers.cloudflare.com/email-service/reference/postmaster/).
The stricter admission rules above are Mailbridge policy.

Held mail stays in the private review spool and in KV, with a `.screen.json`
record explaining why. Review it using the existing manual import/acknowledgment
workflow in [TERMINAL.md](TERMINAL.md). No archive is deleted. No antivirus scanner
is installed. The timer logs counts and archive UUIDs, not message contents.

## Configure privately

To preview a held message as maildev, copy its archive UUID from the status report:

```sh
python3 scripts/review_inbound.py ARCHIVE_UUID
```

The preview shows escaped text, attachment metadata, and the screening reason.
It does not open attachments or follow links. To explicitly import that message:

```sh
python3 scripts/review_inbound.py ARCHIVE_UUID --import
```

This overrides that message's screening hold without changing the automatic
sender policy. The command verifies stored contents before acknowledgment,
retains the original archive, and reuses existing receipts on retry. It shares
the poller's lock; if a poll is active, retry after the cycle finishes.


As maildev, inspect the last locally recorded import and screening results:

```sh
python3 scripts/inbound_status.py --mailbox vilguinvyhypca@hymecymeyseh.fun
```

Omit `--mailbox` for every address, or add `--json` for a structured report.
This is read-only and uses the private local spool; it does not refresh Cloudflare,
open attachments, import messages, or change sender permissions. A recorded import
is historical status, not a fresh check that the message still exists in the server.


1. Create a Cloudflare API token with **Account → Workers KV Storage → Edit**
   restricted to the required account. Receipt writes require Edit, not just Read.
   This token can modify KV in the selected account; do not describe it as a
   namespace-only or receipt-only credential. Use expiration and rotation as
   appropriate. Obtain the account ID from the Cloudflare dashboard.
2. Save the token locally without putting it in shell history or chat:

   ```sh
   python3 - <<'PY'
   import getpass, os
   from pathlib import Path
   path = Path('.runtime/cloudflare-inbound.token')
   token = getpass.getpass('Cloudflare KV API token: ').strip()
   if not token:
       raise SystemExit('Empty token; nothing saved')
   fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
   with os.fdopen(fd, 'w') as output:
       output.write(token + '\n')
   PY
   ```

3. Copy `deploy/inbound.example.json` to `.runtime/inbound.json`, set mode 0600,
   and edit the account ID, exact lowercase sender addresses, and `not_before`
   (UTC ISO timestamp, for example `2026-10-05T12:00:00Z`). An empty sender list
   holds everything. Keep the existing `server.token`; do not rotate it here.
   All configuration, credential and spool files must belong to this user and
   be private; `.runtime` and the spool directory must have mode 0700.
4. Check and preview:

   ```sh
   python3 scripts/poll_inbound.py --check-config
   python3 scripts/poll_inbound.py --dry-run
   ```

   `--check-config` checks local files only. Dry run fetches raw archives and writes
   screening records; it does not import or acknowledge. Inspect counts and
   `.screen.json` reasons. Test with a new plain-text message from an allowed
   sender after the cutoff. Then run `python3 scripts/poll_inbound.py` once and
   confirm the inbox and receipt before enabling the timer.

## Enable the user timer

These units contain this host's project path. Adjust if moving the repository.
With credentials configured and the one-shot live check passing:

```sh
mkdir -p ~/.config/systemd/user
cp deploy/systemd/mailbridge-inbound.service deploy/systemd/mailbridge-inbound.timer ~/.config/systemd/user/
cp deploy/systemd/mailbridge-server.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now mailbridge-server.service
systemctl --user enable --now mailbridge-inbound.timer
systemctl --user list-timers mailbridge-inbound.timer
journalctl --user -u mailbridge-inbound.service -n 30
```

Stop polling with `systemctl --user disable --now mailbridge-inbound.timer`.
Enable background operation with `loginctl enable-linger maildev` (administrator
authorization may be required). Stop a manually launched server before starting
the server service. The service reuses the existing token and message store. The service times out after four minutes.
Overlapping pollers sharing a spool are prevented with a file lock.

An unavailable server or denied API request leaves mail for the next cycle.
If import succeeds but acknowledgment fails, retry uses the same source key and
message ID. A cloud receipt with a missing local receipt is verified against the
C store before the local receipt is reconstructed. Historical imports without
source keys require manual acknowledgment using their known message IDs.

This initial version targets the two small personal inboxes. Each cycle scans
retained keys and the local spool; large archives need pagination checkpoints,
retention planning and API quota monitoring before increasing volume.
