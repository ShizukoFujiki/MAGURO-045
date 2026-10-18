# Report delivery routing

## Resolved status

DMARC publication and a fresh report were verified on October 17. The matching
report passed SPF, aligned DKIM and DMARC, was automatically imported and
acknowledged, and was read from the intended Mailbridge inbox. AOL and Proton
receipt was user-confirmed via the administrator handoff; AOL initially used
spam. See [evidence and identifiers](VERIFICATION_2026-10-17.md).

The investigation and initial DNS instructions below are historical. Do not add
a second DMARC record or repeat the old provisioning steps merely because they
are retained here. Old archived authentication results do not change with DNS.

## October 17 investigation

The October 16 request to investigate missing MediaSpace reports was reviewed.
Seven original reports dated October 12–15 are present in the local Cloudflare
archive. All seven have gateway SPF and aligned DKIM passes, but `dmarc=none`.
This proves delivery to the Cloudflare archive for the local-domain recipient;
it does not prove AOL or Proton delivery.

Checks before the repair:

- Public DNS lookup for `_dmarc.hymecymeyseh.fun` returned **NXDOMAIN**.
- The exact Postfix transport lookup for `vilguinvyhypca@hymecymeyseh.fun`
  returned `smtp:[mail.smtp2go.com]:587`.
- The reports bounce alias resolves to `maildev@hymecymeyseh.fun`.
- The Postfix queue was empty. This alone is not delivery confirmation.
- October 12, 14 (18:00 Eastern), and 15 originals were screened using the
  current private configuration. Each was held for authentication. An in-memory
  diagnostic changing only the DMARC result to pass made each eligible. No
  archive headers, policy settings or stored messages were changed by the check.
- The October 15 report was already manually imported and verified on October
  16 as `334c765fb2656cb9d6502c1c500647e4`.

The immediate repair is to publish the single DMARC TXT record below, then
verify a **fresh** report automatically reaches the inbox. Existing archives
retain their original authentication results and require explicit recovery;
publishing DNS does not retroactively authenticate them.

The current Wrangler OAuth login lists `zone (read)` but no DNS-write scope.
The report generator under `/home/mediaspacedev/projects/sturdy-journey` is
unreadable by maildev, including outside the sandbox. Postfix logs are restricted
to `syslog:adm`; the accessible journal has no delivery records. Consequently,
DNS publication, generator execution/review, and external delivery verification
remain pending. No new reports were sent during this investigation.

After DNS publication:

1. Confirm exactly one TXT record at `_dmarc.hymecymeyseh.fun` with the intended
   content; allow resolver negative caches to expire.
2. Have the report operator send one fresh report through the existing generator
   to its configured recipients. Record its Message-ID and submission time.
3. Obtain the matching Postfix/SMTP2GO recipient results from an administrator
   or relay operator. Confirm AOL and Proton receipt separately; relay acceptance
   alone does not prove inbox delivery.
4. Check the fresh Cloudflare archive for SPF/DKIM/DMARC passes and confirm the
   automatic importer stores and acknowledges it without a manual override.
5. Review earlier held reports for recovery without blindly resending duplicates.

Cloudflare recommends starting with monitoring policy `p=none` while verifying
authentication: [DMARC setup guidance](https://developers.cloudflare.com/dns/manage-dns-records/how-to/set-up-google-workspace/).

## Existing routing repair and DNS record

The October 10 report (Postfix queue ID 01C22140098) bounced for
vilguinvyhypca with DSN 5.1.1 because hymecymeyseh.fun is local in Postfix and
there is no corresponding Unix account. Its bounce also failed for reports.
SMTP2GO accepted the Proton recipient, and the user subsequently found it.

Review and apply from a sudo-capable account:

```bash
cd /home/maildev/projects/mailbridge-c
bash scripts/fix-report-routing.sh
sudo bash scripts/fix-report-routing.sh --apply
```

The script adds one exact-recipient transport override through the existing
SMTP2GO relay and one exact virtual alias from reports to maildev. It preserves
existing map settings, backs up main.cf, checks map lookups and configuration,
then reloads Postfix. Failure restores main.cf. No other recipient is rerouted.
It refuses to overwrite existing map files on a repeated run.

This addresses local sendmail submissions. SMTP submissions to Postfix can still
reject vilguinvyhypca through local_recipient_maps; that access path is not
changed here. maildev local delivery remains in /var/mail/maildev.

For manual rollback, replace BACKUP with the backup directory printed by the script:

```bash
sudo cp -a BACKUP/main.cf /etc/postfix/main.cf
sudo postfix check
sudo postfix reload
```

The dedicated map files can remain unused after rollback. Do not blindly restore
an old backup after unrelated configuration changes.

Automatic admission also requires vilguinvyhypca@hymecymeyseh.fun in the private
inbound.json allowed_senders list and its exact return-path subdomain in
return_path_domains (see INBOUND_AUTOMATION.md). Authentication alignment, spam
screening and attachment review remain required. Cloudflare's header.i DKIM
identity format is supported. Missing or failed DMARC remains held.

The October 11 DNS check found no DMARC TXT record. Prepared initial record:

| Field | Value |
| --- | --- |
| Type | TXT |
| Name | _dmarc |
| Content | v=DMARC1; p=none; adkim=s; aspf=r |
| TTL | Auto |

This publishes strict DKIM and relaxed SPF alignment with no recipient rejection
request. Publication requires Cloudflare DNS access and remains pending until
confirmed. Preserve existing SPF, MX, and DKIM records. Verify no duplicate DMARC
record exists before adding. Aggregate reporting is not configured by this record.
An already archived dmarc=none message remains held; test a fresh message after
publication. Do not modify archived authentication headers to make tests pass.

After applying, send one fresh plain-text test from vilguinvyhypca to itself
using the existing report sender or local sendmail. Confirm Postfix reports relay
acceptance, then wait for the five-minute poll and check the Mailbridge inbox.
If held, inspect the review status. The original bounced report is not resent.

References: [Postfix transport maps](https://www.postfix.org/transport.5.html)
and [virtual alias maps](https://www.postfix.org/virtual.5.html).
