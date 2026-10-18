# Administrator pilot handoff

The protected-directory handoff was superseded by GitHub PR #2 on October 17,
2026. Use the repository branch and reviewed commits; no copy from another
user's home directory or broad permission changes are needed.

The integration branch combines the pending Mailbridge improvements with the
Postfix/Dovecot pilot and the tested socket-path fix (`2631073`). See
[the submission pilot guide](SUBMISSION_PILOT.md) for isolated provisioning,
acceptance tests and rollback, and [recorded verification](VERIFICATION_2026-10-17.md)
for the distinction between independently checked and operator-reported results.

The user supplied successful administrator output for the header-filter runtime
rerun. That output includes restoration of the DATA guard and stopped listeners;
it does not show the executed checkout SHA. No additional root rerun is claimed
for this combined integration branch.

For future administrator work, provide the reviewed branch/commit, exact command,
sanitized error, requested changes and affected services, plus validation and
rollback steps. Never send passwords, private keys, raw captures or unrelated
mail. Broad sudo access for maildev is not required.

The filter remains a synthetic capture-and-discard sink. Actual durable mailbox
delivery and the shared IMAP/C API backend must be implemented and verified before
live cutover. Preserve live relay/routing and keep public listeners unchanged.
