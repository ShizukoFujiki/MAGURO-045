# Same-host Mailbridge pilot status

Updated: 2026-11-12

## Running side-by-side API instance

- The pilot has a separate Git worktree at
  `/home/maildev/projects/mailbridge-sidecar`, branch
  `maildev/same-host-pilot`.
- A user-level systemd unit, `mailbridge-sidecar.service`, runs the C API on
  `127.0.0.1:8788`. Its HTTP health endpoint returned `status: ok` and features
  `addressed-mail` and `postfix-outbound`.
- The pilot has its own empty `data/` directory and private `.runtime/` token
  (`0700` directory, `0600` token). No existing mail was copied.
- The unit file is tracked at
  [`deploy/systemd/mailbridge-sidecar.service`](../deploy/systemd/mailbridge-sidecar.service).

This C API instance remains separate from Dovecot and is not used by the pilot
terminal-client configuration below.

## Dovecot protocol sidecar and terminal client

- A separate user-level `mailbridge-dovecot-sidecar.service` is now running
  rootless on `127.0.0.1:19993` (IMAPS) and `127.0.0.1:2024` (LMTP). It uses
  its own `.runtime/dovecot-sidecar` Maildirs, password files and temporary
  self-signed certificate. These credentials and certificate are only for the
  disposable pilot.
- One synthetic HTML message with two attachments was accepted by LMTP. The
  TLS-verified IMAP session rejected an incorrect password, accepted the pilot
  account, fetched the message with the original MIME bytes intact, and created
  a test folder.
- A repeatable synthetic acceptance check now passes persistent `\Seen` state
  across reconnect and verifies the second account cannot see the pilot message.
- The HTTP adapter runs on `127.0.0.1:8789`; it uses IMAP to
  list/read the same Dovecot mailbox and serves the existing terminal client.
  The client now sends its configured account header, and an acceptance check
  confirms the terminal view retains the HTML link and downloads the test
  attachment. The adapter is tracked at
  [`scripts/imap_api_sidecar.py`](../scripts/imap_api_sidecar.py).
- Compose now writes to Dovecot's `Drafts` folder, and terminal-client read and
  attachment download use that same mailbox. Updating an attachment appends a
  newer draft version with the same stable pilot ID. This Dovecot build rejects
  the `\\Deleted` flag, so older versions remain stored in Drafts; reads select
  the newest version. Draft saving does not send mail.
- Authenticated SMTP submission, live inbound routing, and the old C file-store
  integration are not implemented. No real messages were migrated and no
  external mail was sent.
- The adapter uses `BODY.PEEK[]` to preserve unread state; the acceptance check
  confirmed a terminal inbox listing did not mark a synthetic message as read.
  Reproduce with `python3 tests/dovecot_sidecar_acceptance.py` and
  `python3 tests/imap_api_sidecar_acceptance.py`.
- The test certificate is self-signed and all four pilot listeners are
  loopback-only. This is not phone-ready or a production service. `maildev` has
  no sudo access to configure the separate Postfix submission instance.

The next milestone is authenticated SMTP submission with sender ownership
checks. It needs a safe, isolated submission path; the existing Postfix listener
and production mail path remain unchanged.

To stop the pilot without affecting the existing service:

```sh
systemctl --user disable --now mailbridge-sidecar.service
systemctl --user disable --now mailbridge-dovecot-sidecar.service
systemctl --user disable --now mailbridge-imap-api-sidecar.service
```
