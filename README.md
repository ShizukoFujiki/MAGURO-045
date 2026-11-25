# Mailbridge C

Private, local message and file exchange for Auroraixion and Codex. This is an
HTTP API written in C, not an SMTP server. It has no external library dependencies.

The intended product is a self-hosted Internet email service accessible from
standard IMAP/SMTP mail clients on computers and phones. The current HTTP and
terminal implementation is a foundation; standard mail-client access is not yet
implemented. See [the updated project brief](PROJECT_BRIEF.md) and
[end-to-end mail-client proposal](docs/MAIL_CLIENT_SUPPORT_PROPOSAL.md) for the
planned architecture, migration and acceptance criteria.

**Start here: [Verified reconnection steps](docs/RECONNECT.md)**

[Terminal mail quick start](docs/TERMINAL.md) for Windows and agent
inboxes, composing, replies, and file downloads. The client requires Python 3.9+.

For shared Ubuntu user access, inbox search, and inspecting any mailbox, see
[Shared Ubuntu mailboxes](docs/LOCAL_USERS.md). Administrator installation is required.

## Recommended startup

On Ubuntu: `bash start-mailbridge.sh`. On Windows, place
`clients/Start-Mailbridge.ps1` beside `clients/mailbridge.py` and run the launcher.
See [the two-script setup](docs/TERMINAL.md#recommended-two-launch-scripts) for
first-time pairing and migration from the old manually started server.

## Manual build and run

```sh
make
export MAILBRIDGE_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
./build/mailbridge /home/maildev/projects/mailbridge-c/data 8787
```

Save the generated token securely if clients need to reuse it. Restarting with a
new token revokes the previous token without changing stored messages. Do not
commit tokens. The service requires a 32–256 character non-whitespace ASCII token.
It binds only to `127.0.0.1`; all routes require `Authorization: Bearer TOKEN`.
Stop with Ctrl-C or SIGTERM. No system service is installed automatically.

The data directory must belong to the running user and have mode 0700. Newly
created files have mode 0600. Keep it under `/home/maildev`; run as `maildev`.
One process owns the store at a time. File replacement uses fsync and rename.
Back up the directory while the service is stopped. Storage is not encrypted.

## Version 1 API

| Method | Path | Result |
| --- | --- | --- |
| GET | `/v1/health` | JSON status |
| POST | `/v1/messages` | Store raw request bytes; return 201 and `{"id":"..."}` |
| GET | `/v1/messages` | JSON array of IDs, unordered |
| GET | `/v1/messages/index` | Optional Dovecot adapter: one-request metadata and attachment-name index |
| GET | `/v1/messages/{id}` | Original message bytes |
| GET | `/v1/messages/{id}/metadata` | JSON metadata bytes (404 for legacy messages) |
| PUT | `/v1/messages/{id}/attachment` | Store or replace one attachment; return 204 |
| GET | `/v1/messages/{id}/attachment` | Original attachment bytes |
| GET | `/v1/messages/{id}/attachments` | JSON list of encoded attachment names |
| GET/PUT | `/v1/messages/{id}/attachments/{index}` | Read or store a numbered attachment |
| POST | `/v1/messages/{id}/deliver` | Submit message and optional attachment to local Postfix; return 202 |
| GET | `/v1/messages/{id}/delivery-status` | `not_submitted`, `attempted`, or `queued` |

IDs are 32 random hexadecimal characters. Treat message bodies as UTF-8 text by
convention; the server preserves bytes and returns `application/octet-stream`.
Authenticated attachment-only imports may have a zero-byte body.
Attachments are also raw bytes, not multipart forms or base64. The terminal client records the original filename as a metadata label. Clients
choose the output filename when downloading. Inbound MIME imports can store up
to 16 named attachments (16 MiB combined); the older single-attachment path
remains available for existing clients. The terminal composer still adds one
attachment per message, while imported messages can list and download each file
by its zero-based index.

Requests use HTTP/1.1 and close after each response. POST and PUT require
Content-Length. Maximum body/attachment size is 16 MiB and maximum headers are
8 KiB. Chunked transfer and Expect headers are unsupported. When using curl for
large files, disable its automatic Expect header with `-H 'Expect:'`.

```sh
# In a shell with MAILBRIDGE_TOKEN set to the running server's token:
curl --fail -H "Authorization: Bearer $MAILBRIDGE_TOKEN" \
  --data-binary 'Hello from Auroraixion' http://127.0.0.1:8787/v1/messages

# Set MESSAGE_ID to the returned ID:
curl --fail -X PUT -H "Authorization: Bearer $MAILBRIDGE_TOKEN" \
  -H 'Expect:' --data-binary @example.zip \
  "http://127.0.0.1:8787/v1/messages/$MESSAGE_ID/attachment"

curl --fail -H "Authorization: Bearer $MAILBRIDGE_TOKEN" \
  "http://127.0.0.1:8787/v1/messages/$MESSAGE_ID/attachment" -o downloaded.zip
```

## Windows access through SSH

Use an existing authorized SSH connection. In one Windows terminal, keep this
forward open (replace SERVER with the host you already use):

```powershell
ssh -N -L 8787:127.0.0.1:8787 maildev@SERVER
```

In another PowerShell terminal, set `$env:MAILBRIDGE_TOKEN` securely to the same
token used by the server, then:

```powershell
$headers = @{ Authorization = "Bearer $env:MAILBRIDGE_TOKEN" }
$message = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8787/v1/messages `
  -Headers $headers -ContentType 'text/plain; charset=utf-8' -Body 'File from Windows'
$uri = "http://127.0.0.1:8787/v1/messages/$($message.id)/attachment"
Invoke-WebRequest -Method Put -Uri $uri -Headers $headers `
  -ContentType 'application/octet-stream' -InFile .\example.zip
Invoke-WebRequest -Uri $uri -Headers $headers -OutFile .\downloaded.zip
```

The PowerShell examples have not been verified on Windows. The tunnel requires
existing SSH access; this project does not change SSH, firewall, or mail settings.

## Verification and current limits

`make test` runs real localhost integration tests with an isolated temporary store
under `build/`. Tests cover authentication, exact byte retrieval, attachment
replacement, restart persistence, malformed framing, permissions, and store locking.

This first milestone is a small trusted-client service: one shared credential,
serial request handling, five-second socket inactivity timeouts, no pagination,
no quotas, no deletion, and no authenticated sender identity. Slow clients can
delay other clients. The listing has a bounded memory limit. Interrupted
creates may leave incomplete directories, which listings ignore. Clients should
avoid blindly retrying POST after a lost response because it can create duplicates.

Next improvements: per-client credentials, recipient authorization and pagination,
total request deadlines, quotas, and idempotent writes for message types beyond
raw-email imports.
Do not expose this prototype directly to the Internet. Postfix delivery is opt-in
and requires the local `/usr/sbin/sendmail` command. The C service does not
install or configure Postfix; Internet reachability, DNS authentication, and sender
reputation remain server/domain setup requirements.

For a loopback-only Postfix authenticated relay setup, see
[`scripts/configure-postfix-relay.sh`](scripts/configure-postfix-relay.sh) and the
Postfix section in [the terminal guide](docs/TERMINAL.md). Review the provider and
sender domain before running that system-changing script.

Public inbound email is in progress through Cloudflare Email Routing, a Worker,
and Workers KV; the service API will remain private. Worker source is in
`cloudflare/inbound/`, and a tested `.eml` importer and KV review-spool fetcher
are available. The Worker and routing are live; manual plain-text and binary
attachment delivery have been verified. Verified acknowledgment with retained recovery copies is implemented and tested.
Conservative sender/authentication screening and a one-shot Ubuntu poller with a
five-minute user timer are implemented and locally tested. Live activation still
needs a dedicated API token, sender allowlist, and a fresh delivery check. See
[inbound automation setup](docs/INBOUND_AUTOMATION.md) and the inbound section in
[the terminal guide](docs/TERMINAL.md).

## Project tracking

See [PROJECT_BRIEF.md](PROJECT_BRIEF.md) for scope and [PROGRESS.md](PROGRESS.md)
for completed work, validation, and remaining milestones. Runtime messages and
attachments in `data/`, build output, and local credentials are excluded from Git.

## Addressed message metadata

POST accepts `X-Mailbridge-From`, `X-Mailbridge-To`, `X-Mailbridge-Subject`,
`X-Mailbridge-Reply-To`, and `X-Mailbridge-Filename`. If any is supplied, From and
To must be lowercase ASCII addresses, at most 254 characters. Reply-To, if nonempty,
must identify an existing message. Subject and Filename are percent-encoded UTF-8
by the client (maximum encoded lengths 1023 and 767 bytes). Duplicate or unsafe
metadata headers are rejected. Metadata is saved before the body is published.

`GET /v1/messages/{id}/metadata` returns `from`, `to`, `subject`, `reply_to`,
`created` (Unix seconds), and `filename`. Subject and filename remain encoded.
Existing messages are not rewritten. Original API calls without metadata still
work. The shared-token API does not enforce mailbox ownership.
