# Historical date and folder placement pilot

This is an isolated library/pilot, not a real-mail migration command or approved
production policy. It addresses one gap: LMTP assigns a fresh mailbox delivery
time to migrated originals. IMAP APPEND can supply INTERNALDATE explicitly.

## Proposed archive policy

- Place archive-backed incoming mail in INBOX. The legacy store has no reliable
  folder tree or read/unread state to reconstruct. Initial migrated copies are
  unread; no historical read state is claimed. Sent/local compositions/replies
  stay excluded until their export policy and representation are reviewed.
- Use `receivedAt` from the verified gateway archive metadata for INTERNALDATE.
  That is gateway receipt time, not necessarily the sender's creation time or
  historical final-mailbox delivery time. Do not use an untrusted visible Date
  header, filesystem mtime, current clock or delayed legacy import time instead.
- Missing, invalid, naive or unsupported receipt times require review; there is
  no automatic fallback. Accepted timestamps have an explicit timezone, are
  normalized to UTC, and truncate fractional seconds to IMAP's whole seconds.
  Supported epochs run from 1970 through 9999; deployed server limits still need
  separate validation for a real historical dataset.
- Preserve original MIME bytes, including the visible Date header, HTML and
  attachments. The existing journal-generated delivery marker is prepended.

`scripts/mailbox_placement.py` implements this proposal without opening services
or granting delivery permission. The merged manifest still marks placement as
`requires-review`; this pilot does not silently change that format or approve it.
A future runner must bind a reviewed placement to each reverified manifest entry
and its archived metadata before doing any real work.

## Journaled APPEND behavior

The isolated `deliver` library retains LMTP as its default. Explicit `placement`
selects IMAP APPEND and requires the asserted authenticated account to equal the
recipient. The caller must provide an already authenticated, certificate-verified
session for that account. The assertion itself does not authenticate a session.
This is not exposed through live polling, submission or the C API.

The journal binds method and canonical placement alongside source ID, recipient,
envelope sender, raw bytes and digest. Method/date/folder changes cannot reinterpret
an existing receipt or cause a new copy under the same identity. Older LMTP rows
gain the explicit LMTP default; their originals and ready/delivered/uncertain
states are retained. An existing LMTP delivery is not retroactively re-dated.
Only private disposable journals were changed in this pilot.

Before APPEND, the attempt and original are committed and directory entries
synced. The client supplies INBOX, no flags, and an explicit quoted UTC date.
An OK response is followed by read-only marker/original/INTERNALDATE verification
before the journal records delivered. A disconnect during APPEND or verification,
a NO/BAD response, missing copy, wrong date or ambiguous evidence leaves the
attempt uncertain. No automatic append retry, deletion or corrective re-date is
performed. The policy is deliberately conservative even for a definite NO.

Reconciliation checks both the exact marked MIME and INTERNALDATE before changing
an uncertain historical row to delivered. It can find mail after a folder move;
the initial INBOX proposal does not prevent subsequent user moves. Verification
uses EXAMINE and BODY.PEEK, so it does not mark mail read. Confirmed replay uses
the saved receipt and opens no new connection. As with LMTP, that cached receipt
is not fresh restore evidence: a production restore/cutover must revalidate paired
mailbox and journal state, including historical dates, before resuming.

## Run the disposable checks

```sh
python3 tests/mailbox_history.py
make test
make test-history-pilot
```

The final target runs the existing Dovecot/LMTP/C-API/terminal acceptance flow,
then appends two generated historical messages to disposable accounts using
verified TLS IMAP. The visible Date says 2040 while gateway receipt metadata says
2020; retrieved INTERNALDATE must be the 2020 instant. The pilot verifies exact
MIME with HTML/two binary attachments, INBOX/unread state, account isolation,
recovery after simulated loss of final acceptance and a folder move, and exactly
two APPEND attempts across repeated calls. No Internet mail is sent.

The portable tests forbid socket connections. They cover explicit timezone and
precision, missing/invalid times, immutable method/date/folder/account binding,
invalid policy before journal creation, caller mutation during connection,
uncertain acceptance/no retry, success with wrong stored date, malformed saved
placement, moved-folder recovery, and refusal to reinterpret an LMTP receipt.
The existing delivery/reconciliation tests continue to cover legacy LMTP state.

For extracted Dovecot packages, run `make` followed by
`python3 scripts/dovecot_pilot.py --history-pilot --extracted-root /private/root`.
Only generated temporary accounts, credentials and private journals are used;
the running Mailbridge service, live journal/mailboxes and routing are untouched.

## Remaining work

Review this placement proposal before applying it to real mail. Add placement
binding and date-aware checkpoint verification to the real manifest/rehearsal
pipeline, handle missing historical receipt evidence explicitly, and define a
versioned local-message/reply export. Consistent real backup review, production
restore, canonical ingress acknowledgment and single-writer ownership remain
required before cutover. No existing mail was migrated or re-dated here.

Protocol references: [RFC 9051, INTERNALDATE and APPEND](https://www.rfc-editor.org/rfc/rfc9051.html),
and [Python IMAP4.append](https://docs.python.org/3/library/imaplib.html#imaplib.IMAP4.append).
