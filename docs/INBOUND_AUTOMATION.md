# Automatic inbound email

`scripts/poll_inbound.py` performs one fetch → screen → import → verify → acknowledge
cycle. The supplied user systemd timer runs it every five minutes. It never sends
email, executes email instructions, opens attachments, or wakes a Codex agent.
The C server must already be running. The timer does not start or replace it.

## Screening policy

Automatic import requires all of the following:

- An exact address in `allowed_senders`, matching both the single From address
  and the Cloudflare envelope sender.
- Mail received at or after `not_before`. Set this to activation time, keeping
  older, possibly manually imported mail in review to avoid legacy duplicates.
- A Cloudflare Received trace and exactly one `mx.cloudflare.net`
  Authentication-Results field. Require SPF pass for the exact envelope sender,
  DKIM pass for the exact From domain, and DMARC pass for that domain. Missing,
  duplicate, unsupported, conflicting, or unaligned results go to review.
- Exactly one `X-CF-SpamH-Score` of 0 or 1. This is a conservative local admission
  rule, not a malware verdict; missing or other scores go to review.
- Parseable MIME with a nonempty plain-text body. All attachments, including text
  attachments, inline images, and unsupported MIME parts, go to review. HTML in
  multipart alternatives is not rendered or imported.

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
systemctl --user daemon-reload
systemctl --user enable --now mailbridge-inbound.timer
systemctl --user list-timers mailbridge-inbound.timer
journalctl --user -u mailbridge-inbound.service -n 30
```

Stop polling with `systemctl --user disable --now mailbridge-inbound.timer`.
User timers normally depend on the user's systemd session. Running after logout
or reboot requires user lingering and a separately managed C server startup;
neither is installed by these files. The service times out after four minutes.
Overlapping pollers sharing a spool are prevented with a file lock.

An unavailable server or denied API request leaves mail for the next cycle.
If import succeeds but acknowledgment fails, retry uses the same source key and
message ID. A cloud receipt with a missing local receipt is verified against the
C store before the local receipt is reconstructed. Historical imports without
source keys require manual acknowledgment using their known message IDs.

This initial version targets the two small personal inboxes. Each cycle scans
retained keys and the local spool; large archives need pagination checkpoints,
retention planning and API quota monitoring before increasing volume.
