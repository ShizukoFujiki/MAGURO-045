# Proton spam-placement investigation — October 29, 2026

Status: unresolved pending receiver-side headers for today's report. The user
reports that the message arrived in Spam; this differs from the earlier SMTP2GO
Processed-only incident, which support attributed to double subject encoding.

## Checks completed

- The private source copy of the October 29 morning report has valid MIME/header
  parsing, a plain ASCII subject, one Message-ID, Date/From/To and quoted-printable
  plain-text content. The old nested subject encoding is absent in this copy.
- Postfix's outgoing queue was empty when checked. The relay is
  [mail.smtp2go.com]:587 and smtp_tls_security_level is encrypt (mandatory TLS).
  Queue emptiness does not independently establish final delivery or inbox placement.
- Public DNS resolves root SPF v=spf1 include:_spf.mx.cloudflare.net ~all, and
  DMARC v=DMARC1; p=none; adkim=s; aspf=r.
- The actual SMTP2GO selector s1023268._domainkey.hymecymeyseh.fun resolves to
  dkim.smtp2go.net and a public DKIM key. The custom return path
  em1023268.hymecymeyseh.fun resolves to return.smtp2go.net, whose SPF includes
  spf.smtp2go.com. The root SPF record alone is not evidence that this custom
  return-path setup is wrong. No DNS changes were made.
- Two recent locally archived domain-originated sends show Cloudflare SPF,
  aligned DKIM and DMARC passes. They are different messages received by
  Cloudflare, not Proton's verdict for today's report.
- An archived October 27 Proton reply confirms the user received SEOdev's fresh
  corrected-subject test. It contains quoted body text, not the original received
  message or its Proton authentication/spam headers. It does not establish Inbox
  placement or explain today's classification.
- No newer delivery failure/support notice explaining this case was found in the
  scanned recent inbound archive. The existing administrator log extract ends on
  October 26 and cannot establish today's relay outcome.

## Required receiver evidence

In Proton open the actual report in Spam, then More (...) -> View headers ->
Download. Keep the complete header block, especially Authentication-Results,
Return-Path, Received, Message-ID and spam-related fields. Do not substitute a
reply or inline forward: that shows the reply's route rather than the original.
Compare the Message-ID to the source copy before attributing results.

A private destination is prepared at /home/maildev/proton-spam-headers.txt.
The read-only local extractor .runtime/check_received_headers.py prints selected
headers as escaped JSON, excludes message bodies and does not treat reported
Authentication-Results as independently verified. Run from mailbridge-c:

    python3 .runtime/check_received_headers.py /home/maildev/proton-spam-headers.txt --sent .runtime/proton-morning-report-20261029.eml

A synthetic check passed header extraction, source-ID matching and body omission.
The destination is still empty until the user supplies Proton's downloaded file.
No production source change or inbox-placement fix is claimed.

## Next diagnosis

Inspect the receiver-added authentication results and trace first. If they pass,
review available spam/action fields, any relevant account filters and provider
support evidence; do not infer a specific reputation/content cause from DNS alone.
Proton says its multi-tier filtering may not expose the full cause in headers.
If necessary prepare a support request with the original headers and SMTP2GO
message ID; no support message or extra test email has been sent by this work.

References:
- https://proton.me/support/check-email-headers
- https://proton.me/blog/what-are-email-headers
- https://support.smtp2go.com/hc/en-gb/articles/12771588301209-Troubleshooting-Email-Delivery
- https://support.smtp2go.com/hc/en-gb/articles/28543815517209-SPF-DKIM-and-DMARC-Overview


## Received Proton header evidence

User supplied five text attachments in archive `1ba8e3ea-b5a3-4eb6-91a3-3b98b9d71024` (received 2026-10-29T23:58:53.868Z). Read original archive directly; no attachments executed and no screening override. Inbound importer held this multi-attachment message as `malformed-message-or-metadata`; exact importer limitation remains uninvestigated.

`pgp(1).txt` matches the exact morning report Message-ID `<179328787346.12.10668943910340119554@hymecymeyseh.fun>`. Proton reports SPF pass, aligned DKIM pass, DMARC pass, X-Pm-Spamscore 0, X-Pm-Spam-Action inbox. Proton received it at 2026-10-29 15:34:53 UTC via SMTP2GO with TLS. Thus receiver headers support successful authentication and an inbox classification at receipt, rather than a gateway spam verdict. They do not prove its current folder or explain later movement. Investigate Proton custom filters, blocked/spam sender lists, and mail-client rules if user found it in Spam. No DNS change indicated by this sample.

Two distinct MediaSpace messages (Oct28 and Oct29) likewise show all three authentication passes, score 0 and action inbox; one Oct28 attachment is a duplicate. Fifth attachment is the subsequent Proton forward, not an original outbound report. No project code examined or modified.
