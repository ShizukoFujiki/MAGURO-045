# Single-recipient Dovecot ingress pilot

The current main branch already has an account-scoped canonical poller. It can
route one configured recipient to Dovecot while the legacy poller continues to
handle accounts that remain legacy-owned. The example is
[`canonical-single-recipient-pilot.example.json`](../deploy/canonical-single-recipient-pilot.example.json).
It contains placeholder paths and IDs, no live credentials, and is not installed
or enabled automatically.

## Routing behavior

- The canonical launch config explicitly names the pilot account. Archive listing
  is filtered to that address; it does not select other recipients.
- `not_before` is the reviewed cutoff for the pilot. Older archive messages are
  left in the legacy history/review flow; this config does not migrate them.
- The shared ownership checkpoint assigns only the pilot account to `canonical`.
  Other accounts remain `legacy`.
- The legacy poller must use the same `ingress_ownership` directory. After it
  rechecks the archived bytes and envelope, it counts canonical-owned messages
  as `delegated` and does not import or acknowledge them in the C store. Other
  legacy-owned recipients continue through the existing import path.
- The canonical poller writes version-2 Dovecot receipts. The legacy poller
  recognizes those receipts and skips them rather than treating them as legacy
  C-store imports. Version-1 receipts remain legacy history.

## Review and retry

Configure one exact account and its individual IMAP password file, the local
loopback IMAP/LMTP endpoints, the existing Cloudflare KV identifiers, the same
private spool and ownership paths, and a reviewed cutoff. Keep credentials in
owner-only files; never copy them into this example or Git.

The dispatcher is one-shot and dry-run by default. Local configuration review
prints a digest binding the config, credential hashes, ownership checkpoint and
implementation files:

```sh
python3 scripts/canonical_launch.py \
  --config /srv/mailbridge/private/canonical-pilot.json --check-config
```

Run the read-only remote dry-run and review its counts before any apply:

```sh
python3 scripts/canonical_launch.py \
  --config /srv/mailbridge/private/canonical-pilot.json
```

An apply requires the reviewed digest and an explicit administrator-owned
ownership transition. Delivery uses the existing durable LMTP journal and
fresh IMAP proof. A lost acknowledgment can be retried without a duplicate
delivery; uncertain delivery is retained for reconciliation. This does not
enable a timer or system service.

`sender_policy: "cloudflare"` preserves the deployed policy: only originals
fetched from the authenticated private Cloudflare KV archive are considered,
with envelope, cutoff, recipient and MIME validation. That mode does not require
SPF/DKIM/DMARC result headers. It does not change the Cloudflare Worker, external
MX routes, Postfix submission policy, or the Apple Mail listener.

## Current rollout boundary

The live Apple Mail pilot and public-access rollout are separate. This example
does not change the working Tailscale listeners, open public ports, enable
historical migration, install a service, or prove production backup/restore.
Before scheduling it, all participating writers must use the same ownership
checkpoint, the exact pilot account must be canonical-owned, and rollback must
restore ownership and routing together. Current main has the read-only Dovecot
API pilot as a separate feature; this ingress path delivers directly into the
authoritative Dovecot mailbox through LMTP.
