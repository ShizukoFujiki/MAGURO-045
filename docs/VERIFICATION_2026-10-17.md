# Mail delivery and submission verification — October 17, 2026

Integration update, October 18: the socket-path finding below is fixed by
`2631073` and included with PR #2 and the preserved local improvements in the
combined integration branch. Its full tests, Postfix configuration checks,
isolated Dovecot pilot, Worker typecheck and deployment dry run passed. This
does not constitute a new root SMTP runtime rerun or a live deployment.

## MediaSpace report delivery

The automatic Mailbridge import blocker for fresh MediaSpace reports is resolved.
Earlier report originals reached Cloudflare with SPF and aligned DKIM passes,
but DMARC none. The importer held them under its existing authentication policy.

Auroraixion reports that exactly one DMARC TXT record was published and verified
at 2026-10-18 01:16:37 UTC (October 17, 9:16 p.m. Eastern):

```text
_dmarc.hymecymeyseh.fun TXT "v=DMARC1; p=none; adkim=s; aspf=r"
```

The operator then submitted one fresh October 17 report. Auroraixion supplied
recipient-level Postfix evidence of SMTP2GO acceptance for all three configured
recipients. Subsequent handoff messages report user-confirmed receipt at both
AOL and Proton. AOL initially placed the recent and older reports in spam;
the user moved them out. Future inbox placement is not guaranteed.

Maildev independently matched the exact fresh Message-ID in the local Cloudflare
archive and verified gateway SPF, aligned DKIM and DMARC passes. The message was
automatically imported, has a saved verified-import acknowledgment, and was read
successfully through the running Mailbridge API in the intended inbox. No manual
import override was needed for this fresh report.

Trace identifiers:

- Message-ID: `<20261018011713.94C091400AA@mail.hymecymeyseh.fun>`
- Postfix queue ID: `94C091400AA`
- Cloudflare archive: `af0df9a0-fa55-4d5c-9a1e-abe45bfc4c33`
- Mailbridge message: `f11491afa9397f68c34d0653fa644ec0`

No private report body, credentials, runtime captures or mail logs are included.
Old archives retain their original authentication results; publishing DNS does
not retroactively clear their holds. The October 15 report was separately
recovered manually on October 16. Automatic screening remains unchanged.

## Isolated submission pilot

PR #2 (`admin/submission-security-pilot`) was reviewed at commit
`d157c95328270b0e1a647c0b13d9ebbf227b7899` in a separate checkout.

Maildev ran the full `make test` suite successfully, including all six new filter
policy/protocol tests. Postfix configuration checks, Python compilation, shell
syntax checks and Git whitespace checks passed.

One reproducible review finding remains: `scripts/dovecot_pilot.py` places runtime
Unix sockets beneath the checkout. In the longer review checkout path, Dovecot
failed with `File name too long`. The same pilot passed from a shorter temporary
checkout, including TLS, LMTP delivery, MIME preservation, account isolation,
folders, read state and the SASL socket. Use a short private temporary directory
for sockets to remove this checkout-path dependency.

The user subsequently supplied successful administrator terminal output for:

```sh
cd /home/auroraixion/projects/MAGURO-045
sudo python3 tests/submission_runtime.py --header-filter
```

That output records passing TLS/hostname verification, pre-TLS AUTH rejection,
valid and invalid account checks, unauthenticated relay denial, envelope and
visible-header ownership/alias checks, malformed/ambiguous sender rejection,
exact synthetic MIME body preservation, and temporary deferral with the filter
offline. It also records restoration of the original DATA guard and filter
settings and closure of test listeners. This is operator-provided runtime
evidence; the supplied terminal output does not include the checkout SHA, so
the executed revision has not been independently confirmed.

The filter remains a **capture-and-discard test sink**, not production mailbox
delivery. Neither this verification nor this documentation update merges the
pilot, enables public listeners, or changes live Postfix/Cloudflare routing.

## Next work

Fix the socket-path issue and integrate the reviewed pilot with the pending local
Mailbridge changes. Implement actual durable mailbox delivery, stable source
identifiers and retry recovery, using one authoritative backend for IMAP and the
C API. Mail migration, service hardening, trusted renewing public TLS,
router/DNS/firewall readiness, external client tests and restart/restore checks
remain outstanding.
