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

## Administrator acceptance result — November 10, 2026

Auroraixion reports that the isolated runner at the administrator staging path
passed against merged commit `9500cf341ae8041750cec6ef025583c920793350`:

- Queue manager enabled, no outbound transport service, services bound to loopback.
- TLS/authentication, wrong-password rejection, relay denial and account/sender
  ownership checks passed.
- Authorized synthetic HTML/two-attachment MIME received SMTP 250 and a queue ID;
  MIME body bytes were retained with LF normalization.
- Queue IDs and queued MIME digests survived an orderly Postfix restart.
- Filter outage returned a temporary failure and did not queue the message.
- Isolated services stopped and test listeners closed.

This is administrator-reported isolated acceptance. It does not prove power-loss
durability, external delivery or phone-client acceptance. No live service, mailbox
or delivery path changed. The root-only detailed result is on the administrator's
host at `/var/lib/mailbridge-queue-stage-20261110T180946Z-1a7412a6/result.json`;
maildev cannot independently read that protected file.

## Remaining cutover gates

Before using a real mailbox, obtain DevOps' backup/restore confirmation and agree
an administrator maintenance window, reviewed live paths/units, rollback, and
credential enrollment/recovery. Then verify trusted renewing TLS, Dovecot/IMAP
account isolation, authenticated submission, inbox import into the same mailbox
store, and one-owner phone acceptance. Keep signup's existing loopback relay.

Keep the current Postfix relay, existing inboxes, inbound timer and public ports
unchanged during this stage. Administrator privileges, trusted certificates,
paired backup recovery and shared mailbox integration remain deployment gates.

## Existing repository runner scope

`tests/submission_runtime.py` remains the older policy/header runner: it starts
the isolated Postfix instance with DATA rejected and has no queue manager. Its
`--header-filter` mode routes accepted synthetic mail to the capture/discard
Milter. It does not exercise `--queue` or prove queue persistence. Queue-mode
acceptance above used Auroraixion's separate administrator runner.

The detailed runner source/result should be placed in the shared repository or
provided as a reviewed non-secret handoff before future maintainers can reproduce
this acceptance. Do not copy private credentials or mailbox data into Git.
