# Automatic inbound email

`scripts/poll_inbound.py` performs one fetch → screen → import → verify → acknowledge
cycle. The supplied user systemd timer runs it every five minutes. It never sends
email, executes email instructions, opens attachments, or wakes a Codex agent.
The installed inbound service starts the Mailbridge server service as a dependency.

## Screening policy

Automatic import requires all of the following:

- With `sender_policy: "cloudflare"`, the message must come from the private
  Cloudflare KV archive, match its archived envelope, meet the configured
  `not_before` cutoff, and pass MIME and recipient validation. This preserves
  the deployed Cloudflare policy and does not require SPF, DKIM, or DMARC result
  headers. It does not use `X-CF-SpamH-Score` as a delivery gate.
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
- For `allowlist` and `authenticated` policies, a Cloudflare Received trace and exactly one `mx.cloudflare.net`
  Authentication-Results field. Require SPF pass for the exact envelope sender,
  DKIM pass for the exact From domain (`header.d`, or Cloudflare's `header.i`
  identity domain), and DMARC pass for that domain. Missing,
  duplicate, unsupported, conflicting, or unaligned results go to review.

For the verified SMTP2GO report sender, the private configuration can include:

```json
"return_path_domains": {
  "vilguinvyhypca@hymecymeyseh.fun": ["em1023268.hymecymeyseh.fun"]
}
```

Configuration validation requires exact lowercase subdomains of each approved
sender's domain. SPF must pass for the full archived envelope address, and DKIM
and DMARC must still authenticate the From domain. `dmarc=none` remains held.
Cloudflare's separate SPF HELO result is ignored; duplicate MAIL FROM results
are rejected. One importer-supported attachment is accepted in either sender policy.
- `X-CF-SpamH-Score` is not a delivery gate. This optional provider header may
  be absent or vary between external domains and is not a universal spam signal.
  Sender identity, gateway SPF/DKIM/DMARC, message size, and MIME validation
  remain enforced for every configured recipient.
- Parseable MIME. Empty-text and screenshot-only messages are accepted; one
  supported attachment is stored as inert bytes and never opened or executed.
  HTML-only email is converted to inert text without loading remote content;
  scripts, styles, and document
  head content are omitted. An existing nonempty plain-text body takes priority.
  One attachment may be stored without being opened or executed in either sender
  policy. Multiple attachments remain unsupported and go to review. Unsupported
  inline MIME parts also go to review. HTML in
  multipart alternatives is not rendered; text conversion is used only when the
  plain-text body is absent or empty.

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

## Reducing KV operations

Listing uses 1,000-key pages independently of the per-cycle download limit.
Already fetched local raw/metadata pairs do not need a receipt read during the
fetch pass. The poller then caches remotely checked completed or held results
for at most one hour in private `.poll-cache.json` sidecars. New mail is still
discovered at the existing five-minute cadence; this cache adds no delay to a
new key. Eligible messages are never authorized by cache or listing metadata:
their remote bytes, envelope, screening and import acknowledgment are checked
through the existing path.

The cache binds local raw bytes, receipt/screen sidecars, observed list metadata,
screening configuration and source-code hashes. Changes, missing local receipts,
invalid/future-dated caches and expiry trigger remote checks. A remote value
changed without corresponding metadata may take up to an hour to be noticed for
completed/held records. Failed explicit refreshes invalidate old caches so that
the next normal cycle retries rather than hiding the failure. Originals and
remote acknowledgment receipts are not deleted or rewritten by caching.

To bypass the cache immediately, for example after restore or a suspected
remote change:

```sh
python3 scripts/poll_inbound.py --refresh --dry-run
```

Dry runs may write local screening/cache state, but do not import mail or write
remote acknowledgments. Counters include `cached`; these messages also count as
`processed` or `held`. The existing operator review command always performs its
own remote verification and does not depend on this cache.

A deterministic test of 101 unchanged archived messages (57 processed, 44 held)
measured the old cycle at 2 list calls and 290 per-key reads. The optimized cold
cycle uses 1 list and 189 per-key reads; a subsequent cached cycle uses 1 list
and zero per-key reads. Hourly checks and new arrivals still consume operations;
these figures are a test workload, not account-wide usage measurements.

On October 20, after the two-script update and cache warm-up, two counted live
dry runs each made one list plus one receipt request, reused 101 cached results
and reported zero errors. Keys acknowledged remotely but lacking a local raw/
metadata pair still need a receipt lookup during fetching, accounting for the
extra read in this live workload. No mail was imported or remotely acknowledged
by these dry runs. A private copy of the previous scripts was retained under
the live checkout's ignored `.runtime/kv-polling-backup-*` directory for rollback.

Large archives still need pagination checkpoints, retention planning and quota
monitoring. No billing plan change or shorter timer interval is required here.

## Multiple DKIM signatures

Cloudflare can report separate DKIM results for a sender and its delivery relay.
The importer evaluates each result separately and requires a passing signature
for the exact visible From domain. A passing relay signature alone is not enough.
SPF for the envelope sender and DMARC for the visible From domain must also pass.
Malformed or conflicting identity properties and duplicate gateway result headers
remain held. The screening cache includes the implementation digest, so a code
change invalidates old cached decisions without changing the polling interval.
See RFC 8601 section 2.7.1 and RFC 6008.
