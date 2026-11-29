# Staged submission policy

This is a policy draft for a disposable Postfix instance, not an installer.
Do not copy it over `/etc/postfix` or start it against the live queue. It has
no relay credentials and does not change the existing outbound service.
Any future service installation must follow the planning-only
[installation and rollback plan](../../docs/MAIL_CLIENT_INSTALL_ROLLBACK_PLAN.md)
and receive separate administrator and owner approval.

The only configured TCP listener is `127.0.0.1:1587`. The private Postfix
queue-processing services are present so accepted capture messages can drain;
they do not add a network listener. STARTTLS is required; Dovecot supplies SASL
authentication. Both relay and recipient restrictions require authentication
even for localhost. The sender map lists exact test addresses and their
authenticated owners. Unknown envelope senders and another account's envelope
sender must be rejected by the configured policy.

The instance paths are placeholders for an administrator-created isolated
queue, state directory, certificate, key and Dovecot authentication socket.
The current Dovecot pilot's socket is temporary and accessible only to maildev;
a real Postfix instance needs a deliberately provisioned shared socket and
appropriate ownership. No live account password is included here.

Message DATA is deliberately rejected in the policy-only profile. Postfix
sender ownership restrictions validate `MAIL FROM`, not the visible MIME
`From:` header. The test-only Milter prototype enforces visible sender
ownership, including missing/duplicate From headers and malformed addresses,
but the DATA guard must remain until its Postfix runtime behavior is proven in
the separate capture profile. Do not remove the guard from the policy-only
profile just to make a send test succeed.

An experimental Python Milter prototype is available at
`scripts/submission_milter.py`. It compares Postfix's SASL-authenticated
identity with exactly one syntactically valid visible `From:` address in the
disposable sender-owner map. The auth macro must occur exactly once for the
current `MAIL FROM` event; identity does not carry into a later transaction.
The offline policy tests pass. The optional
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

`capture-main.cf` now records the intended disposable capture profile. It keeps
the 1587 loopback listener from `master.cf`, enables the test Milter with
`tempfail` on filter failure, and sends normal relay traffic only to
`127.0.0.1:2526`. It clears transport, relay and content-filter maps and routes
local/virtual delivery to an error transport. It is a template with placeholder
system paths; it is not installed or started by the project. The DATA guard in
`main.cf` remains in place.

The next integration test must use that separate Postfix config, queue, data
and listener, with a fresh host baseline and administrator-reviewed
package/service impact. Do not enable Milter settings in the active Postfix
instance. Before runtime execution, an administrator must provision the
placeholder paths, TLS files, sender map, SASL socket and Milter socket with
restricted ownership, then review the expanded configuration for any added
route. The capture runtime profile:

- binds its only SMTP listener to loopback on port 1587;
- requires STARTTLS before AUTH and uses Dovecot SASL;
- accepts DATA only through the Milter visible-From ownership check;
- routes relay messages to the loopback `smtp-sink` listener on port 2526.

Run Postfix `smtp-sink` as an unprivileged test account with a private
temporary capture directory and restrictive umask. Its capture files include
SMTP transaction metadata, so use synthetic addresses and message content
only. Start the sink with a protected capture directory; for example:

```sh
CAPTURE_DIR="$(mktemp -d /var/tmp/mailbridge-capture.XXXXXX)"
chmod 700 "$CAPTURE_DIR"
umask 077
/usr/sbin/smtp-sink -d "$CAPTURE_DIR/%Y%m%d%H%M%S." 127.0.0.1:2526 10
```

Stop it with Ctrl-C after the test. Acceptance requires: matching
authenticated sender is captured; cross-account, unmapped, missing, duplicate
and malformed visible `From:` are rejected before queueing; stopping the Milter
causes a temporary failure; and the Postfix queue drains only to the capture
listener. Verify the primary Postfix service, queue, config hash and listeners
match the pre-test baseline afterward. No live submission or public listener is
part of this gate.

`python3 tests/submission_config.py` parses both the policy-only and capture
profiles with the installed Postfix tools. This is a static configuration
check only; it does not start either listener, connect to Dovecot, exercise the
Milter through Postfix, or send a message.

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
