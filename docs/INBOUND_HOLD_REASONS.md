# Incoming-mail hold and recovery status

Inbound screening no longer requires the optional Cloudflare spam-score header,
and it accepts blank-body messages and one supported attachment for all configured
recipients. This does not deploy recipient notifications, implement SMTP
rejection/bounces, remove multi-attachment/size limits, or enable public mailbox
access.

## Recorded reasons

The importer raises a ValueError-compatible `ImportRejected` with a stable code
and a fixed explanation. The poller saves that code in `.screen.json`, bound to
the original SHA-256. The existing code fingerprint invalidates the poll cache
when these changes are installed; normal screening order, authentication checks,
remote-original comparison and acknowledgment rules remain in place.

| Reason | Meaning |
| --- | --- |
| multiple-attachments-not-supported | Current decoded mailbox importer supports at most one attachment |
| message-too-large | Original exceeds the current 16 MiB importer limit |
| decoded-body-too-large | Decoded body exceeds that limit |
| decoded-attachment-too-large | Decoded attachment exceeds that limit |
| attachment-name-too-long | Encoded filename exceeds metadata capacity |
| recipient-not-configured | Recipient is outside the configured importer account set |
| invalid-message-sender | Importer cannot extract a supported From address |
| canonical-message-too-large | Proposed canonical original exceeds 25 MiB; only used by explicit canonical screening |
| canonical-source-format-review | Proposed canonical source has incompatible SMTP line endings or a reserved local delivery header |

Screenshot-only mail and multiple-attachment mail can be valid Internet email.
One supported attachment and an empty body now import normally; multiple
attachments remain an importer limitation. These limits must not be described
as proof that a sender sent malformed mail. Authentication/historical review
reasons still take precedence if they are encountered before the parser. The
`no-readable-message-body` label is retained only to interpret old local records;
the current importer no longer emits it. Unexpected parsing/metadata errors
retain the generic fallback; this is not a claim that every malformed input has been given
a distinct public explanation. No private body or attacker-controlled error text
is added to the saved reason.

Run `python3 scripts/inbound_status.py --mailbox ADDRESS` to see recorded results.
Known importer reasons gain a fixed reason_detail and an importer-limitation or
importer-validation category. Old records are not rewritten by this read-only
command; they keep the reason actually recorded until explicitly re-screened.
The report is local recorded evidence, not a remote delivery refresh.

## Recovery forwards

An operator may separately record a verified original-email recovery forward in
`ARCHIVE-UUID.recovery.json`, as a private owned regular file. Expected fields:

```json
{
  "version": 1,
  "source_key": "SHA256_OF_ORIGINAL",
  "recipient": "EXACT_ORIGINAL_RECIPIENT",
  "state": "forwarded-original",
  "message_id": "32_HEX_CHARACTER_RECOVERY_MESSAGE_ID"
}
```

This is the receipt schema, not an example to copy without verification. The
operator must verify the recovery message recipient and exact original attachment
bytes before recording it. This feature does not automatically create receipts
for previous one-off forwards, send recovery mail or query the API to verify a
saved record. The report labels a valid record `recovery-forward-recorded`, keeps
the original status/reason, and exposes the separate recovery_message_id. It does
not claim current client visibility or delivery merely from a local sidecar.
Digest, recipient, version, state or message-ID mismatch requires review.

Normal verified import receipts take precedence. Recovery records never become
normal import acknowledgments, authorize replay, bypass screening, or erase the
original archive. Offline inventory accepts and reads the sidecar within its
existing private-file and byte budgets, while still requiring an independent
normal import receipt to classify an archive as imported.

## Rollout and next work

These changes are developed in an isolated integration checkout. Before deployment,
combine them with the active configured-recipient and multiple-DKIM fixes and
review the resulting diff against the running checkout; do not replace live
configuration or overwrite unrelated working changes. No historical release or
automatic upstream acknowledgment is triggered by these changes alone.

Remaining service work: recipient-visible quarantine/status access with enforced
account boundaries, durable notification/outbox and retry handling, aged-pending
alerts, recovery controls and appropriate permanent-failure delivery status.
Do not blindly bounce to unverified senders. Eliminating these legacy importer
limits belongs to canonical MIME mailbox delivery, rather than dropping attachments
or inventing body text in an allegedly exact original import.
