# Terminal mail quick start

For the Windows workflow verified on 2026-10-06, see [Reconnect to private Mailbridge](RECONNECT.md).

Mailbridge stores messages privately. Addresses are internal routing labels unless
you explicitly request Internet delivery through the server's local Postfix queue.

## Recommended: two launch scripts

On Ubuntu, as `maildev`:

```sh
cd /home/maildev/projects/mailbridge-c
bash start-mailbridge.sh
```

Leave that terminal open. This builds and starts the service, storing one persistent
secret in `.runtime/server.token` (0600 inside a 0700 directory). It reuses that
secret on later starts and ignores any old MAILBRIDGE_TOKEN environment variable.
If an older server is already running with a different token, stop it with Ctrl+C
in its original terminal, then retry. The script never kills unknown processes or
changes the existing data. No reboot startup/system service is installed.

For first-time Windows setup, an administrator must have run
`scripts/install-local-access.sh` to provision your SSH user's private
`~/.mailbridge/shared.token`. The launcher retrieves that token over SSH without
displaying it; you do not need to copy or paste it.

Download `clients/Start-Mailbridge.ps1` and the current
`clients/mailbridge.py` into the same Windows folder. In Windows PowerShell:

```powershell
cd "$HOME\Mailbridge"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-Mailbridge.ps1
```

The execution-policy override applies only to this launch process, not your saved
system policy. Review the downloaded script before running it. Python 3.9+ and
Windows OpenSSH are required. First launch asks for the SSH destination and mailbox
if settings are missing, and retrieves the token using your SSH login. The defaults are `maildev@192.168.1.78` and
`auroraixion@hymecymeyseh.fun`. Existing client settings are reused.

The token is stored using Windows DPAPI via SecureString/CLIXML, bound to your
Windows user and machine. It is decrypted only for the client process environment;
the previous environment value is restored at exit. Do not copy windows-token.xml
to another account or machine as a recovery method. Ubuntu's token file is private
plaintext; include it only in encrypted backups.

Subsequent launches use the same command. SSH may still ask for its password.
The tunnel shares this terminal and is closed when you quit the inbox. A preexisting
tunnel is reused and left open. To replace a saved incorrect token, append
`-ResetToken`; to change saved connection settings, append `-Configure`.
`-LocalPort 8788` can avoid a local port conflict; `-ServerPort` defaults to 8787.

Ubuntu launcher integration tests pass, including restart reuse and duplicate
starts. The Windows Python client round trip was verified on 2026-10-06; see RECONNECT.md.
PowerShell launcher verification is tracked separately.

## Ubuntu user access and search

See [Shared Ubuntu mailboxes](LOCAL_USERS.md) for the system client installer,
`--mailbox` selection, inbox search, and shared-token access for local accounts.

## Manual setup (alternative)

## 1. Start or update the Linux service

Run as `maildev`, in the project directory:

```sh
make
```

If the old server is running, stop it with Ctrl-C in its original terminal. Then
restart it **in that same terminal**, preserving its existing token:

```sh
./build/mailbridge /home/maildev/projects/mailbridge-c/data 8787
```

If MAILBRIDGE_TOKEN is no longer set, create a new one and keep it privately:

```sh
export MAILBRIDGE_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
printf '%s\n' "$MAILBRIDGE_TOKEN"
./build/mailbridge /home/maildev/projects/mailbridge-c/data 8787
```

A new token replaces the old token for clients; existing messages remain stored.
Never put the token in GitHub or chat. Health now advertises `addressed-mail`.
The terminal client refuses to send addressed messages to an older server.

## 2. Put the client on Windows

Download `clients/mailbridge.py` and `clients/mailbridge.ps1` from the private
repository into the same folder, for example `C:\Users\Josh Lau\Mailbridge`.
Python 3.9 or newer and the Windows OpenSSH client are required. In PowerShell:

```powershell
cd "$HOME\Mailbridge"
py -3 .\mailbridge.py init --address auroraixion@hymecymeyseh.fun --ssh mediaspacedev@192.168.1.78
```

This saves the address, localhost URL, and SSH destination to
`$HOME\.mailbridge\config.json`. It does **not** save the token. `init` refuses to
overwrite an existing config; edit that file to change settings. If port 8787 is
already occupied, configure `--url http://127.0.0.1:8788` on first initialization.
The SSH command forwards the chosen local port to server port 8787.

## 3. Connect and open the terminal inbox

If the existing SSH tunnel is still running, keep using it. Otherwise, in one
PowerShell window:

```powershell
py -3 .\mailbridge.py connect
```

Enter your normal SSH password if requested. Keep that window open. In another
PowerShell window, in the same client folder:

```powershell
py -3 .\mailbridge.py shell
```

Enter the server's Mailbridge token at the hidden prompt. If MAILBRIDGE_TOKEN is
already set in this PowerShell session, the client uses it automatically. The
interactive session keeps the token in memory so you only enter it once.

You can also use `.\mailbridge.ps1 shell` when your PowerShell script policy allows
it. The Python command above works without changing PowerShell execution policy.

## 4. Send, read, reply, and download

The updated client lists HTTP/HTTPS links after each message. Ctrl+click a link
in terminals supporting hyperlinks. In a Mailbridge shell running on your own
computer, `open 1` opens the first link from the last read message in your browser.
When running through SSH, `open 1` displays the link for Ctrl+click or copying;
it does not launch a browser on the server. Links are opened only on your command.

To update the shared Ubuntu client after reviewing the changes, an administrator
can run from the repository:

```bash
sudo install -m 0644 clients/mailbridge.py /usr/local/share/mailbridge/mailbridge.py
```

Existing sessions must exit and reopen Mailbridge. Windows users replace their
local `mailbridge.py` with the updated file beside `Start-Mailbridge.ps1`.

At the `mailbridge>` prompt:

```text
inbox
compose
```

`compose` prompts for:

```text
To: maildev@hymecymeyseh.fun
Subject: Please summarize this document
Message (a single dot on its own line finishes):
Please read the attachment and send a short summary back to me.
.
Attachment path (Enter for none): C:\Users\Josh Lau\Downloads\example.txt
```

After an agent or another user sends a reply:

```text
inbox
read 1
reply 1
download 1 "C:\Users\Josh Lau\Downloads\summary.txt"
sent
quit
```

Numbers refer to the **last listing in this interactive session**, including sent
or all listings. Full IDs also work. Downloads refuse to overwrite existing files.
`all` shows every message, including older messages without addresses, and requires
administrator privileges (`sudo` on Ubuntu; an elevated terminal on Windows).
Subjects and message bodies are displayed as text; terminal control characters
are neutralized. In the interactive shell, exit first, then run `sudo mailbridge all`
on Ubuntu or start PowerShell as Administrator before running `mailbridge all`.
Sending a composed message supports one attachment. Received messages can contain
up to 16 attachments; `read` lists their names and sizes. Download the first by
default, or select another using `--attachment` with its 1-based number:

```sh
mailbridge download MESSAGE_ID /home/YOUR_USERNAME/Downloads/second.png --attachment 2
```

A send creates the message and then uploads its attachment; if the upload fails,
the error includes the ID and an `attach` command to retry. Do not resend the
entire message blindly. The filename displayed in the inbox is the original label.

## 5. Agent/server client

In another Linux terminal, configure a separate client identity:

```sh
python3 clients/mailbridge.py init --address maildev@hymecymeyseh.fun
python3 clients/mailbridge.py shell
```

Enter the same shared token privately, or supply it via MAILBRIDGE_TOKEN. The agent
can use noninteractive commands with that environment variable already configured:

```sh
python3 clients/mailbridge.py inbox
python3 clients/mailbridge.py read MESSAGE_ID
python3 clients/mailbridge.py reply MESSAGE_ID --body 'Here is the summary.' --file summary.txt
python3 clients/mailbridge.py send auroraixion@hymecymeyseh.fun --subject 'Daily summary' --body 'Attached.' --file summary.txt
```

These commands provide a way for an agent to check mail during authorized work.
They do not wake up Codex, run instructions automatically, or treat incoming mail
as authorization to execute commands. No polling daemon is installed.

## 6. Submit text email through Postfix

The updated C service can hand a stored text message to `/usr/sbin/sendmail`, the
local Postfix-compatible submission command. Delivery is opt-in so the normal
`send` and `reply` commands continue to stay inside Mailbridge. For example:

```sh
python3 clients/mailbridge.py send someone@gmail.com --subject 'Summary' \
  --body 'Here is the summary.' --internet
python3 clients/mailbridge.py delivery-status MESSAGE_ID
python3 clients/mailbridge.py deliver MESSAGE_ID
```

The same `--internet` option is available for `reply`, including file attachments.
A status of `queued` means the local MTA accepted the message
into its queue, not that the recipient's provider delivered it. `attempted` means
Mailbridge cannot safely determine the outcome; do not resubmit automatically, as
that could create a duplicate. `deliver MESSAGE_ID` submits an existing message
again only when no earlier attempt was recorded.

This code does not install or configure Postfix. Direct delivery requires the
server network and domain to be accepted by recipient providers. Postfix may
instead be configured later to relay through an authenticated mail gateway.
Postfix system settings and outbound-provider authentication records have not
been changed by this project.
If Postfix is not installed, the delivery request reports that and leaves the
message eligible for a later submission.

### Preparing Postfix on Ubuntu

This host's outbound connection to Gmail on port 25 timed out, and its IPv4 PTR
is a dynamic Optimum hostname. Direct delivery is therefore not the path to use
here. Cloudflare Email Routing has added root MX, SPF, and DKIM records for
inbound mail. Outbound relay authentication is still missing, including a DMARC
policy. Outbound sending should use Postfix as a local queue and an authenticated
SMTP relay as its upstream.

The reviewed setup helper is `scripts/configure-postfix-relay.sh`. It installs
Postfix and SASL support, limits SMTP listening to loopback, requires TLS to the
relay, and asks for SMTP credentials without putting them in shell history. It
refuses to overwrite an existing Postfix installation. The suggested relay is
SMTP2GO at `mail.smtp2go.com:587`; the host can be changed at the prompt.
The selected outbound sender for Codex is `maildev@hymecymeyseh.fun`.

Before running the helper:

1. Create an SMTP2GO account and verify your account email.
2. In **Sending > Verified Senders > Sender domains**, add `hymecymeyseh.fun`.
3. Add the exact CNAME records shown by SMTP2GO to Cloudflare DNS, using
   DNS-only records, then verify the domain in SMTP2GO. Preserve existing
   Cloudflare Email Routing MX and SPF records; SMTP2GO's sender-domain CNAME
   setup handles its own SPF and DKIM configuration.
4. In **Sending > SMTP Users**, create credentials for Mailbridge. These are
   SMTP credentials, not the dashboard password or an API key. Enter the
   SMTP password only in the hidden prompt on the Ubuntu server, never in chat.

Official references: [Postfix setup](https://www.smtp2go.com/setupguide/postfix/)
and [verified senders](https://support.smtp2go.com/hc/en-gb/articles/115004408567-Verified-Senders).

The script has not been run; no packages, DNS records, or system settings have
been changed. The deployed inbound route now accepts `maildev@hymecymeyseh.fun`.
Archived messages for the former codex address remain supported for recovery.

## Public inbound email (in progress)

The selected low-cost direction is Cloudflare Email Routing + a Worker + Workers KV for
`maildev@hymecymeyseh.fun` and `auroraixion@hymecymeyseh.fun`. The Ubuntu machine
stays private: the Worker source in `cloudflare/inbound/` saves the original
message in KV, and `scripts/fetch_inbound.py` copies pending values into a
private review spool. The namespace exists, Email Routing is enabled, and the
Worker is deployed with routes for these two addresses. Cloudflare added its root
MX and SPF records plus the `cf2024-1._domainkey` DKIM record. External Proton
plain-text mail has reached both the Worker/KV archive and the local Codex inbox.
Cloudflare's saved authentication results passed SPF, DKIM, and DMARC for the
reviewed test messages.

The Worker rejects recipients outside those two addresses and stores accepted
messages as raw `.eml` objects with envelope metadata marked `pending-review`.
It does not authenticate the claimed sender or scan spam/malware. It deliberately
does not automatically import messages. Node.js and Wrangler were used to deploy
the Worker. For local development, install
Node.js 24 or newer and use the Wrangler and TypeScript versions locked in
`cloudflare/inbound/`; run `npm ci`, `npm run check`, then `npm run dev`. The Worker has passed
TypeScript checking and local email simulation: an allowed address wrote the
raw message plus pending-review metadata to local KV storage, while an
unapproved recipient was rejected. These local checks preceded deployment.

`scripts/import_eml.py` is the first implemented piece. It imports a downloaded
`.eml` file, accepts only the two configured project inboxes, decodes plain-text
MIME and one attachment, and posts them through the private API. To inspect a
message without importing it:

```sh
python3 scripts/import_eml.py incoming.eml --to maildev@hymecymeyseh.fun --dry-run
```

To import, keep the SSH tunnel open, set `MAILBRIDGE_TOKEN` in the importer
environment, and omit `--dry-run`. The importer derives a SHA-256 source key from
the complete `.eml`; the API returns the same Mailbridge ID if the same source is
retried, allowing a failed attachment upload to resume without creating a second
message. Keep the original `.eml` for recovery. This still does not verify sender
authenticity or detect spam/malware, so review messages before importing. Multiple
attachments are rejected rather than silently discarded. Cloudflare currently documents 25 MiB
maximum inbound messages, while this C service accepts at most 16 MiB per body or
attachment; larger messages need a clear reject/quarantine path.

After the Worker is deployed and routing enabled, `scripts/fetch_inbound.py` copies
values to `.runtime/inbound-review/` (0700 directory, 0600 files). It uses only
Python's standard library. Set `CLOUDFLARE_API_TOKEN` (Workers KV Storage read permission,
with the narrowest supported resource scope), `CLOUDFLARE_ACCOUNT_ID`, and `MAILBRIDGE_KV_NAMESPACE_ID`. Run it on
Ubuntu with `python3 scripts/fetch_inbound.py`; review each `.eml` and its JSON
sidecar before manually importing. It never deletes KV values or imports messages.
The fetcher is covered by the mocked integration test. Live namespace list and
value reads have been verified through Wrangler, but the Python fetcher has not
been connected to it. Before the fetcher can read production messages, create a
Cloudflare API token with Workers KV Storage read permission, then set the three
environment variables on Ubuntu. The namespace variable selects the target; it
does not itself restrict the permissions granted to the token. Messages first
appear in the private review spool; they are not imported automatically.

Workers KV is used because enabling R2 required a billing setup. Free KV currently
has account storage and operation quotas; inbound messages remain subject to the
documented 25 MiB value limit. Monitor usage before enabling public routing.

The namespace, DNS routing, Worker, and recipient rules are active. Live KV list
and value reads have been verified through Wrangler; the Python fetcher still needs
a narrowly scoped API token for unattended use on Ubuntu. Plain-text and one binary
attachment have now passed external delivery and reviewed import. Remaining work
includes sender/spam screening, background polling, and provisioning credentials
for unattended API access. See `PROGRESS.md`.

### Acknowledge a reviewed import

After importing and receiving a Mailbridge message ID, use the fetched UUID `.eml`
filename and that ID. Set `MAILBRIDGE_TOKEN` for the private API and the same three
Cloudflare variables used by the fetcher. Applying an acknowledgment additionally
requires Workers KV Storage write/edit permission. Use the narrowest resource
scope Cloudflare supports; fetch-only operation can keep a separate read token.
Never put either token in a command argument or source file.

```sh
python3 scripts/ack_inbound.py .runtime/inbound-review/UUID.eml --message MESSAGE_ID --dry-run
python3 scripts/ack_inbound.py .runtime/inbound-review/UUID.eml --message MESSAGE_ID
```

Replace `UUID` with the actual fetched filename and `MESSAGE_ID` with the import's
32-character ID. The dry run performs remote reads and verification but writes
nothing. The applying command verifies:

- The private local original is byte-for-byte identical to the original in KV.
- The stored sender, recipient, subject, and filename match the parsed email,
  using Cloudflare's envelope recipient.
- The Mailbridge body and attachment are complete and match exactly, including
  the absence of an attachment when the original had none.
- Any existing source key and acknowledgment receipts match this import.

On success it writes `processed/UUID.json` in KV and a private local
`UUID.ack.json`. The deterministic receipt records the original key, SHA-256,
recipient, and Mailbridge ID. The `pending/UUID.eml` recovery value and its original
metadata stay untouched; the presence of the separate receipt means processed.
The fetcher skips valid receipts, including when run against a fresh spool.
A malformed receipt or authorization error stops the fetch instead of hiding mail.

If the upload, acknowledgment response, or local receipt write fails, keep the raw
email. Retry a failed new import to finish its attachment, then rerun acknowledgment
with the returned ID. Retrying acknowledgment never creates a Mailbridge message.
Existing receipts are reused; conflicting receipts are preserved and reported.
For older imports without source keys, use their existing IDs directly with the
acknowledgment command to avoid reimporting them as duplicates.

Use one operator against one Mailbridge store. KV is eventually consistent, so a
receipt may not be visible immediately at every location; this is not a distributed
queue or lock. New imports remain retry-safe through their Mailbridge source keys.
Both raw copies are retained indefinitely by this workflow. For disaster recovery,
restore the local spool from backup or explicitly download `pending/UUID.eml` from
KV; normal fetching skips processed mail. A receipt describes the verified import
at acknowledgment time, not the health of a subsequently restored or modified store.

This command does not approve a sender or scan attachments. Continue manual review
until screening is implemented. Local integration and mocked Cloudflare HTTP tests
cover this flow. A manual live acknowledgment used the existing Wrangler OAuth
login through a local adapter without exporting its token. The standalone Python
REST client still needs the configured API credential for unattended use.
No Worker redeployment or DNS change is needed.

API references: [KV writes](https://developers.cloudflare.com/api/resources/kv/subresources/namespaces/subresources/values/methods/update/),
[KV metadata](https://developers.cloudflare.com/api/resources/kv/subresources/namespaces/subresources/metadata/methods/get/),
and [KV consistency](https://developers.cloudflare.com/kv/concepts/how-kv-works/).

## Trust and current limits

All clients currently share one credential. From addresses are client-supplied,
and inbox filtering happens in the client. **This is not a multi-user security
boundary:** a token holder can read all messages and claim any sender address.
Only give the token to trusted participants. Per-mailbox credentials and enforced
recipient permissions are required before onboarding independent/untrusted users.
There is no recipient directory yet; typos create messages that won't appear in
the intended inbox. Internet delivery has no recipient delivery receipt.
Read/unread state, notifications, automatic backups, and automatic server
startup are not implemented.

## Verification

`make test` exercises the actual C server and Python client for a two-way addressed
exchange, Unicode text, binary attachments, replies, inbox/sent filtering, legacy
messages, download overwrite protection, CLI interaction, and restart persistence.
The Windows Python client and real SSH round trip were verified on 2026-10-06.
See RECONNECT.md for the successful connection and token retrieval steps.

### Automatic inbound polling

The optional poller and five-minute user timer are now implemented. See
[Automatic inbound email](INBOUND_AUTOMATION.md) for the conservative screening
policy, private credential setup, preview, live verification, and timer activation.
The timer has not been installed or enabled. All attachments remain manual review.
