# Mail delivery investigation — October 26, 2026

## Summary

Two separate issues were investigated: external messages that were not visible
in AOL/Proton, and an SMTP2GO login verification message missing from Mailbridge.
The inbound login-message screening defect was fixed. Final external delivery
and inbox placement remain unconfirmed.

## Outbound messages: relay acceptance confirmed, final delivery unresolved

The operator supplied a private Postfix log extract via SCP. Postfix was active
and its queue was empty when checked. The extract records SMTP2GO `250 OK`
acceptance and queue removal for these October 26 attempts (Eastern time):

| Sender local part | Proton acceptance | AOL acceptance | Postfix queue IDs (Proton / AOL) |
| --- | --- | --- | --- |
| mediaspacedev | 19:09:36 | 19:09:37 | 22BB91400AA / B852F1400AB |
| jellyfindev | 19:11:01 | 19:11:33 | 3E0A41400AA / 6AA3F1400AA |
| devops | 19:16:08 | 19:17:10 | 760881400AA / 0950F1400AA |
| seodev | Not shown; operator said still working | 19:41:26 | Not shown / C2BC61400AA |

All sender addresses use hymecymeyseh.fun. Acceptance took approximately
0.3–1.9 seconds. These results establish handoff to SMTP2GO only, not acceptance
by the final provider or inbox placement. No bounce or deferral for those attempts
appears in the supplied extract. Mailbridge's stored `queued` status reflects
initial Postfix acceptance and does not track subsequent delivery outcomes.

The account could not read /var/log/mail.log directly; sudo access was denied.
No retry or duplicate test email was sent during this investigation.

## Inbound SMTP2GO verification message: resolved

- Sender: ticket@smtp2go.com; recipient: maildev@hymecymeyseh.fun.
- Subject: [SMTP2GO] Please verify your login device.
- Gateway arrival: 2026-10-26 23:50:32 UTC (19:50:32 Eastern).
- Archive UUID: 463bdd5b-650d-4d36-91e7-8a97b74413cd.
- Original hold: authentication-not-passing-or-aligned.
- Imported message ID: 0c0f35c32a50b25b06fd35bcb3478d20.

Cloudflare's unique Authentication-Results header reported SPF pass, DMARC pass
for smtp2go.com, and two passing DKIM signatures: header.d=smtpcorp.com and
header.i=@smtp2go.com. The screening implementation required exactly one DKIM
result, incorrectly holding this authenticated message.

Updated scripts/poll_inbound.py in the live mailbridge-c checkout to evaluate
DKIM results independently and accept a passing exact From-domain signature
alongside other signatures. It rejects missing, duplicate or conflicting identity
properties within a result. Sender policy, gateway trace/uniqueness, SPF, DMARC,
spam, content and historical checks remain enforced. This is a parser/policy
correction, not a sender exemption. Multiple signature results are described in
RFC 8601 section 2.7.1 and RFC 6008:
https://www.rfc-editor.org/rfc/rfc8601.html#section-2.7.1

The original message screens eligible after the fix. The operator review importer
then compared the remote archive with the local original, imported the message,
and verified acknowledgment: imported-and-verified. No sign-in link was followed
or copied into this report. The user was told to refresh the maildev inbox;
successful SMTP2GO sign-in has not been confirmed.

## Verification and implementation location

Full make test passed in /home/maildev/projects/mailbridge-c with required local
socket access, including eleven inbound screening tests. New regression coverage
checks both signature orders, unrelated passing/failing signatures, absence of
an aligned pass, and SPF/DMARC failures. Review/import tests, Python compilation
and git diff --check passed. The first sandboxed full-suite attempt was blocked
by socket permissions; the authorized rerun passed.

The live checkout contains existing uncommitted work. This fix is currently a
local working-tree change; it has not been committed, pushed, or added to a PR.
A copy of this report in mailbridge-integration does not mean its screening code
has been updated.

## Follow-up investigation

- Inspect SMTP2GO Activity for the outbound queue IDs/times above; record final
  recipient-server responses and any deferral, suppression, rejection or hold.
- Confirm actual receipt and spam placement in AOL and Proton; do not infer it
  from SMTP2GO relay acceptance or an empty Postfix queue.
- Confirm the user can open the verification email and complete sign-in; request
  a fresh link if the original has expired.
- Integrate the screening change and regression tests into a reviewable branch.
- Consider visible held-mail counts and reasons in the client, so held messages
  are distinguishable from messages that have not arrived.
- Consider delivery-status reporting beyond the current initial queued marker.

Raw logs, email bodies, login URLs and credentials remain outside these reports.

## SMTP2GO support finding — October 27 update

Support ticket #415233, Amy's reply dated 2026-10-27 03:58 UTC
(October 26, 23:58 Eastern), confirms SMTP2GO failed to process these messages
because of double encoding at the generating source, rather than a recipient
issue. This resolves the previously unknown cause of the Processed-only status;
it does not establish delivery or recovery of the affected messages.

Reply archive: 6528b6aa-a8c5-46c1-98d6-1c9efb60783a. It passed screening and
was automatically imported/acknowledged. The earlier acknowledgment from support
at 01:14 UTC is archived as c7a6eea7-cd77-4879-b282-ff91a7bf78be.

The installed-client audit independently reproduced double subject encoding;
the source correction and one-line administrator repair are prepared. Apply and
verify the installed repair, reopen client sessions, then validate a separately
authorized fresh send through SMTP2GO to final receipt. Recovery of the original
stalled messages remains a support question; do not assume automatic replay.

Subsequent live check on October 27: installed repair reports already corrected.
Actual installed-client offline ASCII, long and Unicode subject round trips
all pass. Administrator update is now observed applied; reopening existing
client sessions and final external delivery verification remain pending.
