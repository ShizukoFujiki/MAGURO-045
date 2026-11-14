# Same-host Mailbridge pilot status

Updated: 2026-11-13

## Primary pilot: copy of the existing Mailbridge app

- The pilot has a separate Git worktree at
  `/home/maildev/projects/mailbridge-sidecar`, branch
  `maildev/same-host-pilot`.
- A user-level systemd unit, `mailbridge-sidecar.service`, runs the C API on
  `127.0.0.1:8788`. Its HTTP health endpoint returned `status: ok` and features
  `addressed-mail` and `postfix-outbound`.
- The pilot has its own empty `data/` directory and private `.runtime/` token
  (`0700` directory, `0600` token). No existing mail was copied.
- The terminal pilot config `.runtime/pilot-client.json` points to this existing
  C API instance on port 8788. Its health endpoint confirms the existing
  `addressed-mail` and opt-in `postfix-outbound` functions. The normal terminal
  client can store, list, read, reply to and handle attachments through the
  existing API; external Postfix submission must still be explicitly requested.
- The health endpoint on this copied API was checked successfully on
  2026-11-13. Its store is separate from production and contains only the
  synthetic message documented below.
- On 2026-11-13, one synthetic multipart message was imported through the
  existing `scripts/import_eml.py` function into this running copy. The normal
  terminal API read back the sender, body and attachment successfully (message
  ID `77e4cc79b2098c73d042712aef6c13a3`). This synthetic record remains in the
  pilot store. The initial synthetic test did not import real messages.
- The Windows client can use local port 8787 and set `--server-port 8788`; the
  SSH tunnel forwards local 8787 to this isolated copy on remote port 8788.
- The unit file is tracked at
  [`deploy/systemd/mailbridge-sidecar.service`](../deploy/systemd/mailbridge-sidecar.service).

The direct MIME importer now works against the copy. No active Cloudflare
poller points at it. Poller receipts are shared in the live KV archive, so
running a second consumer could acknowledge mail without importing it into the
original store. Keep the production importer and store intact until a
single-consumer cutover or separate test archive is ready.
- Prepared `.runtime/inbound-pilot.json` with the existing screening policy and
  Cloudflare credential-file reference, but with the pilot API token. It is
  mode 0600 and `poll_inbound.py --check-config` passed. The live poll command
  was not run; verify there is no other consumer before a controlled switch.
- A read-only host check on 2026-11-13 found `mailbridge-inbound.timer` and
  `mailbridge-inbound.service` inactive, with no local `poll_inbound.py` process.
  This only describes this host's systemd/process state; it does not rule out an
  external consumer.
- A live Cloudflare read-only dry-run on 2026-11-13 fetched 28 pending messages
  into the pilot's private spool. All 28 were held; zero were imported or
  acknowledged. Reasons: 6 had multiple attachments, 12 had no readable text
  body, 2 raised Unicode parsing errors, 3 were historical, 2 failed aligned
  authentication, 2 lacked an acceptable spam score, and 1 had unsupported
  content. This was the initial result before the multi-attachment importer
  update below; it does not describe a fresh screening run. The archive originals
  and production store were unchanged.
- The inbound importer and C API now preserve up to 16 named attachments per
  message, with a 16 MiB combined attachment limit. The terminal client lists
  imported filenames and downloads a selected zero-based index. The old
  single-attachment endpoint remains compatible, and outbound Postfix MIME
  submission includes every indexed file.
- A follow-up diagnosis separated attachment-only mail from header-decoding
  failures. Fifteen messages had empty text parts and image-only HTML, with one
  or two named inline PNGs. Authenticated attachment-only messages can now be
  stored with an empty body and their files preserved. The importer also accepts
  standard `multipart/related` with named attachments; unnamed unsupported parts
  remain held. Two invalid UTF-8 encoded subjects now display replacement
  characters while the archived raw message remains unchanged.
- Synthetic integration covers importing two attachments, exact byte readback,
  terminal listing/download, verified acknowledgment, retry behavior, and the
  legacy single-attachment path. `make`, `python3 tests/integration.py`, Python
  compilation and `git diff --check` passed. No real message was imported or
  acknowledged during those automated tests, and no email was sent.
- Read-only archive refreshes found 3 eligible / 25 held after multi-attachment
  support, then 5 / 23 after malformed-subject handling, and finally 21 / 7
  after attachment-only and `multipart/related` support. The latest refresh had
  zero errors or existing receipts. Remaining holds: 3 historical; 2 with SPF
  and DMARC passing but no aligned passing DKIM result; 2 with no spam-score
  header. All 21 eligible messages were copied to the isolated sidecar and
  their bodies, attachment names and bytes verified against the private spool.
  The normal terminal client showed them in the expected five recipient inboxes
  and opened all 21. No shared acknowledgment receipts were written, so the
  existing consumer can still process them. The production store was untouched.
- The sidecar service was restarted to load the committed code and its health
  endpoint returned `status: ok` on port 8788. The original port 8787 service
  was not targeted.

## Separate Dovecot compatibility experiment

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
- The HTTP adapter runs on `127.0.0.1:8789`; it uses IMAP to list/read the same
  Dovecot mailbox and is kept separate from the primary pilot. Its acceptance
  test uses `.runtime/dovecot-pilot-client.json`. The adapter is tracked at
  [`scripts/imap_api_sidecar.py`](../scripts/imap_api_sidecar.py).
- Compose in that compatibility experiment writes to Dovecot's `Drafts` folder,
  and terminal-client read and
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

The next milestone for the primary copy is to review the seven remaining holds
with their operators: messages received October 4–6 predate the configured
October 8 cutoff; two have SPF and DMARC passes but no aligned passing DKIM
signature; and two lack Cloudflare's spam-score header. Keep them held pending
an owner decision on the history window or provider evidence for the
authentication/spam metadata. Confirm a single shared-archive consumer before
any acknowledgment or cutover. The existing Postfix listener and production
mail path remain unchanged.

To stop the pilot without affecting the existing service:

```sh
systemctl --user disable --now mailbridge-sidecar.service
systemctl --user disable --now mailbridge-dovecot-sidecar.service
systemctl --user disable --now mailbridge-imap-api-sidecar.service
```
