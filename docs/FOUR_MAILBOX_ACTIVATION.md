# Internet mailbox activation: 2026-10-25

Configured addresses:

- mediaspacedev@hymecymeyseh.fun
- devops@hymecymeyseh.fun
- seodev@hymecymeyseh.fun
- winscpuser@hymecymeyseh.fun

The deployed mailbridge-inbound Worker version is
`c75f072b-9b38-4ce5-91b2-2f82961f1124`. Wrangler added four exact-recipient
rules without changing the six existing rules or disabled catch-all. The former
codex address still has no active Internet receiving route. The live importer
and acknowledgment validator were updated together with private rollback copies.

Authentication/spam screening, historical cutoff, private archive storage,
polling cadence and SMTP2GO relay settings were retained. No paid-plan upgrade,
new sending provider, public listener or historical-mail release was performed.

## Verified and pending

- Full `make test`, Worker TypeScript check, Worker runtime recipient tests and
  Wrangler deployment dry run passed before activation. Full tests passed again
  after the client subject fix below.
- All ten Cloudflare routes were listed and verified enabled after deployment.
- One fresh Internet test from each new sender traveled through SMTP2GO to the
  existing vilguinvyhypca route, reached the Cloudflare archive, passed screening
  and received a verified import acknowledgment. These tests used the corrected
  source client and establish outbound relay/authentication and returned import,
  not independent AOL/Proton delivery.
- The user's external message with subject “Four mailbox activation test” reached
  all four new recipients on October 25 at approximately 17:56 UTC. Each copy
  passed screening, was imported and acknowledged, and had its stored recipient
  checked against the routed envelope recipient. All four receiving routes are
  verified end to end; the fetch/import run reported zero errors.
- Root-owned installed-client subject formatting still requires the specific
  administrator step below. Root execution has not been performed by maildev.

## Existing subject formatting bug

The initial sender tests exposed a duplicate RFC 2047 wrapper in Client.deliver:
an already encoded subject was wrapped as if it were raw base64 again. Messages
could pass sender authentication but fail subject decoding during import.
The source fix assigns encoded_subject directly. Regression coverage round-trips
ASCII, long subjects and Unicode through Python's email parser. The original
test messages remain retained; fresh corrected tests were used instead of
blindly replaying attempted sends. No screening checks were weakened.

### Administrator handoff

Affected file: `/usr/local/share/mailbridge/mailbridge.py` only. No token,
configuration, routing table or service restart is needed. Use the reviewed
repository commit containing this helper (record its SHA before execution).

Read-only check from the reviewed checkout:

```sh
bash scripts/fix-installed-subject.sh --check
```

Apply the one-line correction as an administrator:

```sh
sudo bash scripts/fix-installed-subject.sh
```

The helper requires the exact old expression, checks Python syntax, creates a
private `/var/backups/mailbridge-subject-*` rollback copy, prints before/after
hashes and atomically replaces the installed file. An unexpected version or
concurrent change stops the operation. A second run detects the existing fix.
The read-only check and shell syntax validation passed; a root apply is not claimed.

Acceptance: repeat --check and confirm it reports already corrected, then send
one fresh Internet message with a long/Unicode subject and verify its received
subject and import acknowledgment. Prior failed/held messages are not replayed.

Rollback: record the printed backup path and hashes. If a rollback is required,
first check no subsequent installed-client changes would be overwritten, then
restore only that saved file with administrator-owned mode 0644 and verify its
hash matches the recorded before hash. This restores the old bug too; retain
failed-message evidence instead of repeatedly resending.

## Same-server Internet routing caveat

Postfix currently considers hymecymeyseh.fun local. The existing exact override
for vilguinvyhypca sends those messages through SMTP2GO; the new four recipients
have no such local transport overrides. Therefore a server-originated sendmail
test addressed to a new local recipient would not establish Internet routing.
Use an actual outside sender for the receiving test. Normal private Mailbridge
messages remain a separate workflow. Any additional Postfix transport change
requires a separately reviewed administrator action; none was made here.

## Rollback references

Pre-change Worker version: `cb65a4be-ce6f-4e4d-89e6-bdc77cdf0a0c`.
Worker-version rollback alone does not remove the four routing rules. Coordinate
any rollback of the exact routes and importer together, preserve existing rules
and pending archives, and restore only the backed-up importer files. Local
private activation records contain backup locations and test evidence; credentials
and raw emails must not be committed to the repository.

Routing behavior follows the installed Wrangler configuration and
[Cloudflare's Email Routing addresses documentation](https://developers.cloudflare.com/email-service/configuration/email-routing-addresses/).
