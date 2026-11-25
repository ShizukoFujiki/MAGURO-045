# Staged submission policy

This is a policy draft for a disposable Postfix instance, not an installer.
Do not copy it over `/etc/postfix` or start it against the live queue. It has
no relay credentials and does not change the existing outbound service.
Any future service installation must follow the planning-only
[installation and rollback plan](../../docs/MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md)
and receive separate administrator and owner approval.

The only configured TCP listener is `127.0.0.1:1587`. STARTTLS is required;
Dovecot supplies SASL authentication. Both relay and recipient restrictions
require authentication even for localhost. The sender map lists exact test
addresses and their authenticated owners. Unknown envelope senders and another
account's envelope sender must be rejected by the configured policy.

The instance paths are placeholders for an administrator-created isolated
queue, state directory, certificate, key and Dovecot authentication socket.
The current Dovecot pilot's socket is temporary and accessible only to maildev;
a real Postfix instance needs a deliberately provisioned shared socket and
appropriate ownership. No live account password is included here.

Message DATA is deliberately rejected. Postfix sender ownership restrictions
validate `MAIL FROM`, not the visible MIME `From:` header. Before allowing
messages, implement and test a submission filter that enforces visible sender
ownership, including aliases, missing/duplicate From headers and malformed
addresses. Do not remove the DATA guard just to make a send test succeed.

An experimental Python Milter prototype is available at
`scripts/submission_milter.py`. It compares Postfix's SASL-authenticated
identity with exactly one syntactically valid visible `From:` address in the
disposable sender-owner map. The offline policy tests pass. The optional
`make test-submission-milter-runtime` target starts only the prototype and a
synthetic Milter client; an accepted fixture is written to a temporary
mode-0600 capture file, while rejected fixtures are not captured. It starts no
Postfix daemon and sends no SMTP mail. This does not establish Postfix/Milter
interoperability. Keep the DATA guard until an isolated Postfix runtime test
routes authorized messages only to a capture sink and proves rejection and
fail-closed behavior. This prototype is for testing only; remove it or replace
it with reviewed production enforcement before any production submission
service is enabled. Production must not depend on this prototype.

Run the read-only configuration check from the project root:

```sh
python3 tests/submission_config.py
```

This uses installed Postfix 3.10.6 `postconf` and `postmap` to parse both
configuration files and query the actual `texthash` owner map. It starts no
daemon, changes no system configuration, and sends no message. It requires
Postfix and permission for its local socket initialization. It is a separate
host integration check rather than a dependency of the portable C test suite.

## Administrator runtime gate

The next integration test must use a separate Postfix config, queue, data and
listener, with a fresh host baseline and administrator-reviewed package/service
impact. Do not enable Milter settings in the active Postfix instance. In the
disposable runtime config only:

- set `smtpd_milters` to the private Unix socket for
  `scripts/submission_milter.py`;
- set `milter_protocol = 6`, `milter_mail_macros = {auth_authen}`, and
  `milter_default_action = tempfail` so an unavailable filter cannot accept a
  submission;
- remove the `smtpd_data_restrictions = reject` guard only from that disposable
  config, so the Milter can inspect message headers;
- set `default_transport` to an explicitly chosen `smtp:[127.0.0.1]:PORT` for a
  private `smtp-sink` capture listener, and review every other transport,
  content-filter and fallback setting to ensure there is no Internet route;
- keep the inbound listener bound to loopback and use disposable TLS and SASL
  credentials. Provision the Milter socket with access limited to its service
  and the isolated Postfix instance.

Run the Postfix `smtp-sink` with a private temporary capture directory and a
restrictive umask. Its capture files include SMTP transaction metadata, so use
synthetic addresses and message content only. Acceptance requires: matching
authenticated sender is captured; cross-account, unmapped, missing, duplicate
and malformed visible `From:` are rejected before queueing; stopping the Milter
causes a temporary failure; and the Postfix queue drains only to the capture
listener. Verify the primary Postfix service, queue, config hash and listeners
match the pre-test baseline afterward. No live submission or public listener is
part of this gate.

This gate is not executable by the `maildev` account on the current host:
`sudo -n -l` reports that it cannot run sudo. DevOps or another administrator
must review and execute the isolated setup. The local Milter-to-capture harness
is useful protocol coverage but does not substitute for this Postfix
integration.

Runtime acceptance still needs a disposable instance with prepared directories
and service ownership. Test TLS certificate validation, no AUTH before TLS,
valid/invalid account passwords, unauthenticated RCPT rejection (including
localhost), cross-account and unknown envelope-sender rejection, visible-header
ownership, and successful authorized submission into an isolated capture sink.
Then test the real authenticated relay and receipt separately with authorization.
Configuration parsing alone does not prove these SMTP behaviors.

Reference: installed `/usr/share/man/man5/postconf.5.gz`, entries
`smtpd_sender_login_maps`, `reject_authenticated_sender_login_mismatch`,
`smtpd_relay_restrictions`, and `smtpd_tls_auth_only`. The matching online
documentation is [Postfix configuration parameters](https://www.postfix.org/postconf.5.html).
