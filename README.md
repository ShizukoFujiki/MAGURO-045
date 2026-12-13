# Mailbridge C

Private, local message and file exchange for Auroraixion and Codex. This is an
HTTP API written in C, not an SMTP server. It has no external library dependencies.

The intended product is a self-hosted Internet email service accessible from
standard IMAP/SMTP mail clients on computers and phones. The current HTTP and
terminal implementation is a foundation; standard mail-client access is not yet
implemented. See [the updated project brief](PROJECT_BRIEF.md) and
[end-to-end mail-client proposal](docs/MAIL_CLIENT_SUPPORT_PROPOSAL.md) for the
planned architecture, migration and acceptance criteria.

The isolated Postfix/Dovecot security pilot and administrator scripts are now
tracked here. See [the submission pilot](docs/SUBMISSION_PILOT.md) for provisioning,
visible sender ownership tests, verified host results, and remaining delivery work.
This pilot does not enable live submission or migrate mailboxes.

**Start here: [Verified reconnection steps](docs/RECONNECT.md)**

[Terminal mail quick start](docs/TERMINAL.md) for Windows and agent
inboxes, composing, replies, and file downloads. The client requires Python 3.9+.

For shared Ubuntu user access, inbox search, and inspecting any mailbox, see
[Shared Ubuntu mailboxes](docs/LOCAL_USERS.md). Administrator installation is required.

For the public endpoint preflight and iPhone setup checks, see
[iOS Mail acceptance](docs/IOS_MAIL_ACCEPTANCE.md).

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
| GET | `/v1/messages/{id}` | Original message bytes |
| GET | `/v1/messages/{id}/metadata` | JSON metadata bytes (404 for legacy messages) |
| GET | `/v1/messages/{id}/attachments` | Attachment indexes, encoded filenames, sizes, and availability |
| PUT | `/v1/messages/{id}/attachments/{index}` | Store or replace attachment 0–15; return 204 |
| GET | `/v1/messages/{id}/attachments/{index}` | Original attachment bytes for index 0–15 |
| PUT/GET | `/v1/messages/{id}/attachment` | Legacy alias for attachment index 0 |
| POST | `/v1/messages/{id}/deliver` | Submit message and optional attachment to local Postfix; return 202 |
| GET | `/v1/messages/{id}/delivery-status` | `not_submitted`, `attempted`, or `queued` |

IDs are 32 random hexadecimal characters. Treat message bodies as UTF-8 text by
convention; the server preserves bytes and returns `application/octet-stream`.
Attachments are raw bytes, not multipart forms or base64. A message can contain
up to 16 attachments, each up to 16 MiB. Uploaders send the attachment count with
the create request and the encoded filename with each indexed upload. Index 0 is
also exposed through the legacy `/attachment` path so existing clients continue
to download the first file. Clients choose the output filename when downloading.

Requests use HTTP/1.1 and close after each response. POST and PUT require
Content-Length. Maximum body/attachment size is 16 MiB and maximum headers are
8 KiB. Chunked transfer and Expect headers are unsupported. Postfix submission
currently supports at most one attachment per message. When using curl for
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
no quotas, no deletion, no authenticated sender identity, and one attachment per message. Slow
clients can delay other clients. The listing has a bounded memory limit. Interrupted
creates may leave incomplete directories, which listings ignore. Clients should
avoid blindly retrying POST after a lost response because it can create duplicates.

Next improvements: per-client credentials, recipient authorization and pagination,
multiple named attachments, total request deadlines, quotas, and idempotent writes
for message types beyond raw-email imports.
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
