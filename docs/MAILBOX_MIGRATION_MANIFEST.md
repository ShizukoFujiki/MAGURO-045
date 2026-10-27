# Offline archive-backed migration candidates

`scripts/mailbox_migration_manifest.py` turns a private consistent legacy-store
and archive-spool backup into a bounded, reviewable candidate. It recomputes the
[inventory](MAILBOX_INVENTORY.md); a saved inventory is not delivery permission.
It opens no network connection, reads no runtime credentials, and does not write
input files or authorize migration.

## Inputs

Use consistent private backups with no running writer. The tool cannot prove
that two directories came from the same checkpoint. Before/after content
fingerprints catch observed changes but cannot detect every race, including
changes reverted before the final scan. Do not use live store/spool paths.
Keep ancestor directories under operator control.

Store and spool must be disjoint, owned private directories. Files must be
owned private regular files; symlinks, special files and extra nesting are
rejected. Unexpected inventory-level entries abort, without a partial plan.
Mapping and report files must be separate from one another and outside both
backup trees, with private owned parent directories.

Create an owner-only mapping (`chmod 600 accounts.json`), for example:

```json
{
  "accounts": {
    "maildev@hymecymeyseh.fun": "maildev@hymecymeyseh.fun",
    "auroraixion@hymecymeyseh.fun": "auroraixion@hymecymeyseh.fun"
  }
}
```

Keys are exact supported legacy envelope recipients. Values are explicit target
mailboxes and must be distinct. A map does not provision an account or prove its
ownership. Visible To headers never select the owner. Unlisted accounts are
excluded, never redirected to a default. Many-to-one consolidation is refused.

## Create and verify

Use an existing private output directory and a new filename:

```sh
python3 scripts/mailbox_migration_manifest.py \
  --store /private/backup/store \
  --spool /private/backup/inbound-review \
  --mapping /private/review/accounts.json \
  --output /private/review/candidate.json
```

Recompute against those same backup copies and mapping, without writing:

```sh
python3 scripts/mailbox_migration_manifest.py \
  --store /private/backup/store \
  --spool /private/backup/inbound-review \
  --mapping /private/review/accounts.json \
  --verify /private/review/candidate.json
```

Exit 0 means a complete candidate was written/verified without exclusions;
exit 2 means it was written/verified with explicit excluded messages or archives;
exit 1 means failure. Even exit 0 does not authorize delivery. Every candidate
sets `delivery_authorized: false` and leaves folder and INTERNALDATE policies as
`requires-review`. No approve/send command is implemented. A failed output write
can leave a partial new file; inspect/discard that output and choose a new name
after resolving the failure. Existing files are never overwritten.

## Content and identity

Only archive-verified legacy messages linked to a unique verified original and
receipt can be selected. Entries record exact archived envelope sender (including
a valid null sender), original digest, archive/legacy IDs, legacy creation time
and explicit source/target recipients. Missing envelope evidence or invalid
creation time excludes a record. Local/unlinked mail is never synthesized into
alleged original MIME.

Stable `source_id` is `archive-sha256:` plus the raw digest. Together with the
target recipient it forms the future journal key. It excludes backup name,
manifest digest and legacy ID, so recreating a manifest does not invent new
source identities. Future archive ingress must use this same contract; another
namespace could bypass duplicate protection. Mapping changes require review.

Every legacy record and archive appears once as selected or excluded. One
selected entry accounts for one record and one archive. Fixed reasons identify
held/unacknowledged mail, local/unlinked records, inconsistent evidence,
unselected accounts and missing metadata. Valid entries must not hide unresolved
exclusions when a reviewer assesses completeness.

The snapshot digest covers names, private modes and contents, including metadata
and sidecars. The manifest binds the mapping and its complete canonical JSON.
Verification compares the whole recomputed document with strict JSON types,
instead of trusting a supplied checksum. Hashes check local consistency; they
are not signatures or proof of sender authenticity. No remote Cloudflare archive
or current authentication result is revalidated.

Output is mode 0600 and contains private addresses, IDs, times, digests and reasons,
but no subjects, bodies, filenames, attachments or raw MIME. Stdout contains only
counts, a manifest digest, verification status and `delivery_authorized: false`.
Do not publish actual manifests/backups.

## Limits and remaining gates

Scans, provenance rereads, mapping and verification-file reads share the inventory
Reader's 512 MiB cumulative budget. Each directory allows at most 10,000 entries;
each fingerprint scan additionally caps total entries at 50,000, with one message
directory level under store and none under spool. Originals are bounded to
25 MiB, metadata/mapping to 64 KiB and the saved manifest to 32 MiB. Existing
import representation/MIME limits apply. Exhaustion aborts without a candidate;
there is no hard OS CPU/memory/time limit.

This is a review artifact, not a migration runner. Historical dates/folders,
local-message export, consistent production snapshot/restore, current archive
verification, canonical-mailbox acknowledgments and a single-writer ingress
checkpoint remain required. The [migration plan](MAILBOX_MIGRATION_PLAN.md)
still governs cutover.

Synthetic tests in `tests/mailbox_migration_manifest.py` forbid sockets and check
provenance/exclusions, per-recipient identity, explicit aliases, null/missing
envelope senders, dates, mutation, tampering, unsafe paths, budgets, private
non-overwriting output and stale verification. No real backup scan is claimed.
