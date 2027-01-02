# Additional inbound recipients

This development-branch feature extends the existing recipient allowlist. It does
not create a Dovecot account, configure an adapter, prove mailbox isolation, or
set up outbound sender authorization. Do not deploy it as an account-creation
workflow on its own.

When explicitly set, `MAILBRIDGE_EXTRA_RECIPIENTS_FILE` points to an absolute
path containing a JSON array of lowercase addresses, for example:

```json
["new@example.test"]
```

The file must be a regular file owned by root or the service user, must not be
group- or world-writable, and cannot be a final-component symlink. Invalid,
missing, or unsafe configuration fails at process startup. Without the setting,
existing behavior remains unchanged. Additions do not remove built-in addresses
or define aliases. Treat both the configuration file and its parent directories
as administrator-controlled. Restart the relevant processes after changing it.

The importer and receipt validator use the same recipient set; the screening
cache is invalidated when that set changes. Additional recipients must be explicitly assigned canonical mailbox ownership.
The legacy poller refuses to import or acknowledge them through the legacy
backend; the canonical delivery service must be configured separately. A listed
address by itself does not create or verify a mailbox.

The deployed `/opt/mailbridge-ios-poller` differs from this repository branch.
Port and review the change against the deployed implementation and its existing
attachment and Cloudflare policy fixes before any production deployment.
