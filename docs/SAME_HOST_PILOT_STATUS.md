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

## Still required before this is a mail-client pilot

- The API's file-store is not yet connected to a canonical IMAP mailbox.
- Dovecot is installed but inactive; `maildev` cannot run sudo. No IMAP listener
  was started for this instance.
- No isolated SMTP submission service or Dovecot SASL integration was started.
  The API's outbound capability uses the host's existing sendmail interface;
  do not use it for pilot messages until a test route is explicitly prepared.
- There is no client-usable trusted certificate or external network path for
  this instance. It is loopback-only.
- No real messages or credentials were migrated. The existing store remains
  untouched.

This is the first isolated application process only. Do not describe it as
working IMAP/SMTP, phone access, or a production-ready replacement. The next
engineering milestone is to connect the pilot API and Dovecot to one disposable
canonical mailbox, then add an isolated authenticated SMTP submission path.

To stop the pilot without affecting the existing service:

```sh
systemctl --user disable --now mailbridge-sidecar.service
```
