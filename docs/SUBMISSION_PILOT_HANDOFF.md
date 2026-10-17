# Postfix/Dovecot pilot handoff

Status: PILOT CAPTURE-AND-DISCARD, 2026-10-17. Accepted SMTP messages are
privately captured and discarded, never delivered to a production mailbox or
relayed. This is source for review and integration; publishing it is not a live
cutover. Existing SMTP2GO, Cloudflare MX, public listeners and maildev's working
tree must remain unchanged.

## Contents and policy

`filter/from_filter.py` is a Python standard-library Milter. Postfix supplies
the authenticated identity through its auth macro. Exactly one From mailbox
and at most one Sender are allowed; each must be explicitly owned by that
identity in the sender map. Aliases require explicit map entries. Ambiguous,
malformed, missing/duplicate, foreign and unknown senders, groups and Resent
headers are rejected. Only ASCII dot-atom addresses are supported; map keys
are case insensitive. Limits are 64 KiB of headers and 1 MiB of body.

The runtime test sets `milter_default_action = tempfail`. A stopped filter must
cause temporary SMTP failure. No queue manager or outbound transport runs.
The default staged configuration rejects DATA. Header tests temporarily replace
that guard with the filter, then restore DATA rejection and original filter
settings. Captures contain parsed headers and base64 MIME body bytes, not an
authoritative mailbox or exact complete wire-message archive.

## Dependencies and reproduction

Recorded environment: Ubuntu, Dovecot 2.4.2, Postfix 3.10.6, Python 3.14.
Unit tests require Python 3 only. Config checks require installed Postfix.
Runtime/provisioning additionally require root, OpenSSL, Dovecot core/IMAP/LMTP,
systemd, and existing distro Postfix/Dovecot service identities. The separate
rootless `scripts/dovecot_system_pilot.py` also requires bubblewrap and working
unprivileged namespaces. These scripts are Ubuntu pilot tools, not a portable
production installer.

From the repository root:

```sh
python3 tests/test_from_filter.py
python3 tests/submission_config.py
bash -n prepare-review.sh install-pilot-dependencies.sh provision-submission-pilot.sh
```

For a fresh disposable instance, an administrator first reviews the scripts,
creates an existing private review directory, and takes a configuration backup:

```sh
sudo bash prepare-review.sh /ABSOLUTE/CHECKOUT ADMIN_ACCOUNT /PRIVATE/REVIEW_DIRECTORY
sudo bash install-pilot-dependencies.sh /var/backups/PRINTED-PREFLIGHT-DIRECTORY
sudo bash provision-submission-pilot.sh
sudo python3 test-submission-runtime.py
sudo python3 test-submission-runtime.py --header-filter
```

Replace the uppercase placeholders. Run from an accessible checkout, including
access by the Postfix account to `filter/from_filter.py`; do not loosen protected
home-directory permissions to achieve this. Provisioning refuses existing pilot
paths. `--resume` is only for the narrowly checked incomplete-provisioning case,
not a general overwrite option. Existing live Dovecot must not be active; the
dependency script deliberately masks system Dovecot, so review on a test host.
Never run these installers against an established production Dovecot service.

The test creates only disposable accounts and temporary self-signed TLS files.
Passwords remain in root-restricted pilot files and must never enter Git or
email. The certificate lasts two days; an expired existing pilot certificate
requires administrator-reviewed renewal before repeating TLS checks. The test
uses loopback 1587/1993 and validates hostname/certificate against its test CA.
Results are written under `/var/lib/mailbridge-submission-pilot`; logs and
captures remain private there. Source paths derive from the checkout. Domain
addresses and isolated OS paths are fixed pilot fixtures, not live credentials.

## Recorded results and current verification

Saved local administrator results dated 2026-10-17 report PASS for both accounts'
valid authentication, wrong/unknown credentials rejected, no AUTH before TLS,
verified TLS hostname/certificate, localhost unauthenticated relay denied,
cross-account/unknown envelope senders rejected, and DATA blocked in base mode.
The saved header-mode report additionally records:

- Owned and explicitly aliased From accepted into the discard sink.
- Foreign, unknown, missing, duplicate, malformed and multiple From rejected.
- Forged Sender and unsupported Resent headers rejected.
- Synthetic HTML plus two attachments captured with exact MIME body bytes.
- Filter outage temporarily defers SMTP; DATA guard/settings restored;
  test listeners stopped.

These are summarized prior administrator-run reports, not newly executed runtime
tests for this handoff. No private captures, daemon logs, real messages, backups,
password files or TLS material are included. Fresh unit/config/syntax results
are recorded in the PR and handoff email. Root runtime tests must be rerun by
the integrating administrator after reviewing the portable path changes.

## Restoration and rollback

The header test prints a private backup of isolated `main.cf` before changes.
On success, exceptions and ordinary SIGINT/SIGTERM it stops its child daemons
and restores original filter parameters, then verifies DATA rejection and closed
listeners. The isolated master.cf retains required cleanup/proxymap entries.
SIGKILL or power failure can bypass cleanup. Leave the pilot stopped, inspect
only its PID files/processes and logs, restore its printed main.cf backup to
`/etc/mailbridge-submission-pilot/main.cf`, and verify
`postconf -c /etc/mailbridge-submission-pilot -h smtpd_data_restrictions`
returns `reject` before any restart. Do not start the pilot as a system service.
Do not restore the live `/etc/postfix` or whole systemd backup for a pilot-only
failure; the private preflight archive is an administrator recovery resource.
Retain restricted captures only as long as needed. Cleanup/removal of pilot
accounts and directories requires separate administrator review.

## Remaining work

Durable mailbox delivery, canonical-store/API integration, migration, trusted
public TLS and renewal, service hardening/resource controls, external client
connectivity, real relay receipt, restart/reboot recovery and production rollback
remain unverified. A successful SMTP response here proves only capture/discard.
No production delivery capability should be inferred from these tests.
