# Submission ownership filter: queue-mode staging

The next one-mailbox pilot needs valid submitted mail to reach Postfix's queue.
The existing administrator security test intentionally captures and discards
messages. Do not deploy that test sink as a sending service.

The filter now requires exactly one explicit mode:

- `--capture-dir PATH`: existing private synthetic capture followed by Milter
  DISCARD. Administrator runtime tests retain this mode unchanged.
- `--queue`: validate the authenticated identity and visible sender, then return
  Milter ACCEPT. No message capture is written, no body is retained in the
  filter, and no modification capabilities are negotiated. Postfix still owns
  queue persistence, SMTP success, retries and delivery. Milter ACCEPT alone is
  not evidence of any of these.

Both modes retain the explicit owner map, identity reset after each message and
abort, one owned From address, optional owned Sender, rejection of Resent headers,
64 KiB header limit and cumulative 1 MiB body limit. The body limit is still a
pilot restriction and must be reviewed before ordinary attachment service.
Do not advertise unrestricted attachment support with this configuration.

Example invocation for an administrator-provisioned isolated Postfix queue test:

```sh
python3 scripts/submission_from_filter.py \
  --socket /run/mailbridge-queue-test/from-filter.sock \
  --owners /etc/mailbridge-queue-test/sender_owners \
  --queue --user postfix
```

Those paths are examples, not provisioned directories. The parent socket directory
must be private to the selected service identity, the owner map administrator
controlled, and the Postfix Milter path configured deliberately for its chroot
layout. Set `milter_default_action = tempfail` so filter failure defers submission.
Do not reuse the existing capture runner as a durable queue test: it deliberately
has no queue manager or outbound transport.

## Verified locally

`python3 tests/submission_from_filter.py` exercises the actual Unix-socket Milter
protocol. Queue-mode tests verify ACCEPT only after ownership validation, no
capture files, no inherited authentication on a second message, cross-account
and incomplete-header rejection, and cumulative body-limit enforcement. Existing
capture/discard and abort tests remain in place. These tests do not start Postfix.

## Administrator acceptance still required

Before using an actual mailbox, provision a distinct stopped Postfix test instance
with a durable queue, no external transport and a private delivery sink. Use
synthetic messages only. Verify STARTTLS certificate validation, no AUTH before
TLS, password failure, unauthenticated relay rejection, envelope and visible
sender ownership, and temporary deferral when the filter stops. For a valid
message, record SMTP completion and queue ID, inspect the queued MIME, restart
the instance and demonstrate retained queue state. Confirm both submission and
filter failures do not report a false success. Then separately authorize and
test actual relay delivery before changing any live listener.

Keep the current Postfix relay, existing inboxes, inbound timer and public ports
unchanged during this stage. Administrator privileges, trusted certificates,
paired backup recovery and shared mailbox integration remain deployment gates.
