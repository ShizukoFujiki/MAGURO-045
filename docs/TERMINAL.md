# Terminal mail quick start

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

For first-time Windows setup, display the saved token in a second Ubuntu terminal:

```sh
cd /home/maildev/projects/mailbridge-c
bash start-mailbridge.sh --show-token
```

Keep it private. Download `clients/Start-Mailbridge.ps1` and the current
`clients/mailbridge.py` into the same Windows folder. In Windows PowerShell:

```powershell
cd "$HOME\Mailbridge"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-Mailbridge.ps1
```

The execution-policy override applies only to this launch process, not your saved
system policy. Review the downloaded script before running it. Python 3.9+ and
Windows OpenSSH are required. First launch asks for the SSH destination, mailbox,
and token. The defaults are `maildev@192.168.1.78` and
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
starts. The Windows launcher still requires testing on Windows; PowerShell is not
available in the Linux development environment.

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

At the `mailbridge>` prompt:

```text
inbox
compose
```

`compose` prompts for:

```text
To: codex@hymecymeyseh.fun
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
`all` shows every message, including older messages without addresses. Subjects and
message bodies are displayed as text; terminal control characters are neutralized.
One attachment per message is supported. A send creates the message and then uploads
its attachment; if the upload fails, the error includes the ID and an `attach`
command to retry. Do not resend the entire message blindly. The filename displayed
in the inbox is the original label; replacing the attachment does not change it.

## 5. Agent/server client

In another Linux terminal, configure a separate client identity:

```sh
python3 clients/mailbridge.py init --address codex@hymecymeyseh.fun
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
Neither DNS nor system mail settings have been changed by this project.
If Postfix is not installed, the delivery request reports that and leaves the
message eligible for a later submission.

### Preparing Postfix on Ubuntu

This host's outbound connection to Gmail on port 25 timed out, and its IPv4 PTR
is a dynamic Optimum hostname. Direct delivery is therefore not the path to use
here. The domain's DNS is hosted at Cloudflare; current lookups returned no MX,
SPF, or DMARC records. Outbound sending should use Postfix as a local queue and
an authenticated SMTP relay as its upstream.

The reviewed setup helper is `scripts/configure-postfix-relay.sh`. It installs
Postfix and SASL support, limits SMTP listening to loopback, requires TLS to the
relay, and asks for the SMTP credentials without putting them in shell history.
It refuses to overwrite an existing Postfix installation. **Do not run it until
the relay provider and sender identity are selected and the configuration has
been reviewed.** The script has not been run; no packages or system settings have
been changed. DNS authentication (SPF, DKIM, and DMARC) is a separate step after
the relay provider gives us the required records.

## Public inbound email (next milestone)

We are planning to receive mail addressed to `codex@hymecymeyseh.fun` and
`auroraixion@hymecymeyseh.fun`. The Ubuntu machine stays private: a managed mail
gateway will accept Internet SMTP and place the original message in encrypted
cloud storage; a local importer will check its verdicts, parse its content, and
pass it to the C service over the existing private API. This avoids exposing the
Mailbridge API or running an Internet-facing SMTP listener on the home connection.

Amazon SES with S3 storage is one option: receipt rules can restrict recipients,
store raw MIME, and provide spam/malware verdicts that the importer must inspect.
[SES receiving overview](https://docs.aws.amazon.com/ses/latest/dg/receiving-email.html),
[S3 receipt action](https://docs.aws.amazon.com/ses/latest/dg/receiving-email-action-s3.html),
[authentication and scanning](https://docs.aws.amazon.com/ses/latest/dg/receiving-email-concepts.html).

Since DNS is already hosted at Cloudflare, another option is Cloudflare Email
Routing to an email Worker, which can write the raw message stream to R2. That may
reduce setup across providers, but we would need a separate spam/malware screening
step. [Cloudflare Email Workers](https://developers.cloudflare.com/email-service/api/route-emails/email-handler/),
[routing rules](https://developers.cloudflare.com/email-service/configuration/email-routing-addresses/),
[R2 Worker binding](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/).

The gateway and exact DNS records are not selected yet. No MX records or cloud
resources have been changed. The importer and recipient checks still need
implementation; incoming mail does not work yet.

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
The PowerShell wrapper and real Windows SSH flow still require Windows verification.
