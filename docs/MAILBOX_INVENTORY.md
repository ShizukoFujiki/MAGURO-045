# Offline mailbox inventory

`scripts/mailbox_inventory.py` implements the first step of the
[migration plan](MAILBOX_MIGRATION_PLAN.md). It reads private, consistent backups
of the legacy store and archive spool. It does not connect to services, fetch
mail, import/export MIME, change acknowledgments or authorize delivery.

## Operator inputs and output

Prepare matching backups while the source is quiescent or through a consistent
filesystem snapshot. The tool cannot establish snapshot consistency or prove a
live directory stayed unchanged; do not point it at running store/spool paths.
Inputs must be disjoint directories owned by the current user with owner-only
permissions. Files must also be private, owned regular files. Symlinks and
special files are rejected when read. Unexpected entries are reported as issues.
Keep ancestor directories under the trusted operator's control.

Use an existing private report directory outside both input trees:

```sh
python3 scripts/mailbox_inventory.py \
  --store /private/backup/store \
  --spool /private/backup/inbound-review \
  --output /private/reports/inventory.json
```

The output must be new. Reports are written with mode 0600 and never overwritten.
Input contents are not written. A failed report write can leave an incomplete
report; discard that output and use a new filename after resolving the failure.
Stdout contains aggregate counts only. The private JSON contains legacy IDs,
archive UUIDs, original digests, classifications and fixed reason codes, without
addresses, subjects, bodies or filenames from message metadata. These identifiers
are still private operational data; do not publish the report.

Exit status: 0 means inventory completed with no unresolved records/issues;
2 means a complete report contains unresolved records or unexpected entries;
1 means the operation failed. Held or unlinked records can exist even with exit
0. Every report explicitly sets `delivery_authorized` to false. Neither status
0 nor an archive match is a migration manifest or a fresh screening decision.

## Classification and checks

| Classification | Meaning |
| --- | --- |
| `archive-verified` / `linked-verified` | One legacy record matches one archived original and receipt, including recipient, SHA-256 source identity, decoded metadata, body and attachment |
| `local-or-unlinked-legacy` | No source key or linking receipt proves archive provenance; local composition cannot safely be inferred |
| `held-or-unacknowledged` | Archive lacks a local acknowledgment; leave it outside migration pending existing review policy |
| `unresolved` | Missing/corrupt evidence, unsafe files, incompatible raw framing, missing receipt target, dangling reply reference, duplicate source/recipient or content mismatch |

The tool also accepts verified pre-source-key imports only when their local
receipt and all decoded bytes match. It does not guess from timestamps/subjects.
Distinct recipients are kept separate. Duplicate originals for the same recipient
require review rather than collapsing deliveries. Original MIME must meet the
current delivery pilot's CRLF framing and reserved-header rules; no silent
normalization is attempted. The existing import parser limits supported historical
MIME to its current 16 MiB/one-attachment representation. Unsupported messages
remain unresolved; this is not evidence that their originals are corrupt.

Only local backup evidence is checked. Cloudflare authentication metadata,
receipts and screen/cache sidecars are not remotely revalidated, and no current
spam/authentication decision or successful mailbox delivery is claimed. Local
sidecars must parse but do not grant import permission. The decoded application
representation is compared using existing `import_eml.parse_eml` rules.

The scan is bounded to 10,000 entries per directory and 512 MiB of cumulative
file reads. Budget exhaustion aborts rather than returning a partial inventory.
Large backups need a separately reviewed batching design. CPU time and total
process memory are not given a hard operating-system limit. This first tool does
not inspect Dovecot/journal state or produce synthesized local-message MIME.

## Verification

```sh
python3 tests/mailbox_inventory.py
```

Synthetic tests cover matching and legacy imports, held/unlinked mail, duplicate
identities, missing originals/targets, stale receipts, changed bodies, attachment
loss, dangling replies, framing, symlinks, permissions, special files, budgets,
private non-overwriting reports, exit codes and unchanged input bytes/modes.
Socket connections are forbidden during direct inventory tests. No real mail or
production backup is used in these tests.

The next review artifact is the [offline migration candidate manifest](MAILBOX_MIGRATION_MANIFEST.md),
which recomputes this inventory, requires explicit account mapping and records
all excluded items. Neither tool authorizes migration or opens mail connections.
