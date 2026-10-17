# Visible sender ownership pilot

`from_filter.py` is a test-only Milter implemented with the Python standard
library. It has no production delivery mode. Accepted messages are saved as
private JSON captures and return Milter DISCARD: Postfix acknowledges them but
does not deliver or relay them. Captures contain message headers and base64 body
bytes, not an authoritative mailbox or exact original wire-message archive.

Policy requires a Postfix-provided authenticated identity, exactly one From
header, one mailbox in that header, and an exact sender-owner map match. Explicit
aliases use the same map for SMTP envelope and visible-header authorization.
An optional Sender header must also be owned. Duplicate Sender headers, grouped
or multiple From addresses, malformed headers, and Resent headers are rejected.
The pilot supports ASCII dot-atom email addresses and case-insensitive map keys;
quoted local parts, internationalized addresses, and resent-message workflows
need a separately reviewed policy before production.

Local verification:

```bash
python3 tests/test_from_filter.py
```

Real Postfix test (requires root and the previously provisioned isolated instance):

```bash
sudo python3 test-submission-runtime.py --header-filter
```

This verifies the existing authentication/envelope controls, then tests owned and
aliased From addresses, foreign and unknown From addresses, missing/duplicate/
malformed/multiple From values, forged Sender, and unsupported Resent headers.
It captures a synthetic HTML message with two attachments and checks its MIME
body bytes. Finally it stops the filter and requires temporary SMTP failure.

Only the isolated configuration in `/etc/mailbridge-submission-pilot` changes.
Its `main.cf` is backed up before temporary changes; the path is printed.
The test temporarily replaces the blanket DATA block with fail-closed filtering
and a discard sink. The original settings, including DATA rejection, are restored
after success, errors, or normal interruption. SIGKILL or power failure can bypass
cleanup; in that case leave pilot daemons stopped, inspect the printed backup,
and restore the isolated `main.cf` before rerunning. No system services are enabled.
The system Dovecot service remains masked. No queue manager or outbound transport
is enabled in the pilot, and live `/etc/postfix` is untouched.

The filter drops to the existing Postfix service account. Its socket and captures
are under private directories owned by that account. Authentication comes only
from Postfix's `{auth_authen}` Milter macro, never a client-supplied MIME header.
Authentication and message state reset between transactions and after abort.
Protocol framing, fragmented reads, identity reset, policy rejection, and capture
are covered by local Unix-socket tests. Header/body sizes are bounded at 64 KiB
and 1 MiB respectively for this pilot.

Human-readable root test results:
`/var/lib/mailbridge-submission-pilot/header-filter-runtime-result.txt`.
Captures and daemon logs stay in private directories below
`/var/lib/mailbridge-submission-pilot`.

See [handoff and reproduction notes](../docs/SUBMISSION_PILOT_HANDOFF.md) for
recorded results, provisioning, rollback and remaining integration work.
