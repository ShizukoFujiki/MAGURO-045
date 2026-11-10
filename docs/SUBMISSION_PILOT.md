# Isolated Postfix/Dovecot security pilot

This repository now contains the administrator provisioning, test configuration,
visible-sender ownership filter, and acceptance tests previously developed in
Auroraixion's administrator workspace. Run future development from a checkout
of `ShizukoFujiki/MAGURO-045`; no script needs that old workspace.

This is a security pilot, not production email delivery or a mailbox migration.
Live `/etc/postfix`, SMTP2GO credentials, the existing Mailbridge store and inbound
timer, and Cloudflare MX routing are preserved. Public ports stay closed.

## Files and local checks

- `deploy/postfix-pilot/`: required STARTTLS, Dovecot SASL, exact envelope sender
  ownership, authentication-only relay, loopback `127.0.0.1:1587`, and DATA rejection.
- `scripts/submission_from_filter.py`: ownership Milter with explicit capture/discard
  or queue acceptance; the administrator runtime runner still uses capture/discard.
- `tests/submission_from_filter.py`: policy and actual Unix-socket protocol tests.
- `tests/submission_config.py`: installed Postfix parsing and sender-map checks.
- `scripts/dovecot_pilot.py`: disposable LMTP/IMAP, MIME, isolation, and SASL tests.
- `tests/submission_runtime.py`: root-only test instance lifecycle and SMTP checks.

From the repository root:

```sh
make test
make test-submission-config
make test-dovecot-pilot
```

`make test` includes the filter tests but needs no root or system mail daemons.
The two explicit pilot targets need installed Ubuntu Postfix/Dovecot packages,
OpenSSL, bubblewrap, local sockets, and user namespaces. See
[Dovecot pilot details](DOVECOT_PILOT.md) for extracted-package testing.

## Administrator provisioning

Review the scripts before running. These paths are reserved for the disposable
instance; provisioning refuses pre-existing directories or identities:

```text
/etc/mailbridge-submission-pilot
/var/spool/mailbridge-submission-pilot
/var/lib/mailbridge-submission-pilot
/var/lib/mailbridge-dovecot-pilot
/run/mailbridge-submission-pilot
```

```sh
sudo bash scripts/backup-mail-configuration.sh
# Use the exact root-only backup directory printed by that command:
sudo bash scripts/install-pilot-dependencies.sh /var/backups/mailbridge-preflight-TIMESTAMP-ID
sudo bash scripts/provision-submission-pilot.sh
```

The backup is configuration-only, not a complete mailbox/queue backup. It contains
private relay configuration and stays root-readable outside Git. The dependency
installer persistently masks `dovecot.service` and `dovecot.socket`, installs core,
IMAP, and LMTP packages, and compares Postfix's effective main configuration.
Do not run it against an already active Dovecot installation.

Provisioning creates a separate service identity, private test mailboxes, root-only
disposable credentials, a two-day self-signed test certificate, and the shared
Dovecot/Postfix authentication socket configuration. It starts no daemon.
`--resume` is narrowly intended for recovery from the original credential-writer
failure; it refuses existing credentials or a Dovecot configuration. It is not a
general upgrade or rerun mode. Runtime directories under `/run` are temporary;
after a reboot inspect and re-provision them before testing.

## Root runtime checks

On an already provisioned host, do not provision again:

```sh
sudo python3 tests/submission_runtime.py
sudo python3 tests/submission_runtime.py --header-filter
```

The baseline validates certificate/hostname checks, no AUTH before TLS, valid and
invalid authentication, unauthenticated localhost relay denial, sender ownership,
and DATA rejection. Internal proxymap and cleanup services are included because
smtpd needs them before DATA. No queue manager or outbound transport is enabled.

The header mode backs up the pilot `main.cf`, starts the filter as `postfix` on a
private Unix socket, and temporarily replaces blanket DATA rejection with a
fail-closed filter. Its shared sender map adds one disposable alias for the test.
It verifies authorized From and alias acceptance; rejection of foreign, unknown,
missing, duplicate, malformed, and multiple From addresses; forged Sender and
unsupported Resent headers; exact MIME body preservation for synthetic HTML and
two attachments; and temporary SMTP deferral when the filter stops.

The runtime runner selects the filter's capture-and-discard mode. Accepted SMTP test messages are saved
as private JSON captures and discarded from the Postfix queue. Captures contain
headers and base64 MIME body bytes, not an authoritative raw-wire archive.
The separate `--queue` mode permits Postfix queueing without capturing content;
it is not enabled by this runner. See [queue-mode staging](SUBMISSION_QUEUE_STAGING.md).
No external message is sent by the runner.

On completion or normal interruption the runner stops its processes and restores
the original filter configuration and DATA rejection. It verifies both test ports
closed. SIGKILL or power loss can bypass cleanup: keep test daemons stopped and
restore the pilot `main.cf` from the printed root-only backup before rerunning.
Never copy this configuration over live `/etc/postfix` or unmask system Dovecot
as a shortcut. Results go under the checkout's ignored `.runtime/`; captures and
daemon logs remain private under `/var/lib/mailbridge-submission-pilot`.

## Ownership policy and scope

Identity comes only from Postfix's `{auth_authen}` Milter macro. One From header
containing one owned mailbox is required. An optional single Sender must also be
owned. Aliases must be explicit in the same sender-owner map used by SMTP.
Messages with Resent headers or grouped/multiple From addresses are rejected.
The pilot uses ASCII dot-atom addresses and case-insensitive exact keys. Quoted
local parts, internationalized addresses, and forwarding/resent workflows need
a separately reviewed policy before production. Headers and bodies are bounded
at 64 KiB and 1 MiB for this pilot. Authentication state is cleared between
messages and after abort; protocol failures never acknowledge an unverified mail.

## Recorded verification and remaining work

On October 17, 2026 the original administrator-workspace versions passed all
baseline and header-mode checks on the Ubuntu host using Dovecot 2.4.2 and Postfix
3.10.6. DATA rejection was restored and test listeners stopped. This records the
operator-provided host output. The user later supplied passing output from the
repository header-mode runner, including guard restoration and stopped listeners;
the executed SHA was not shown. See [verification details](VERIFICATION_2026-10-17.md).
The combined integration branch has not had a new root runtime rerun. The portable
policy/protocol tests can be run directly without administrator access.

Remaining: integrate an actual mailbox delivery path instead of discard; preserve
durable archive/source identifiers and retry behavior; connect the C API to the
same authoritative backend; test migration and restart/restore; provision renewing
trusted certificates and hardened services; then validate the selected remote
access model from real desktop and phone clients. Public client access and live
submission remain disabled until those steps are reviewed and tested.
