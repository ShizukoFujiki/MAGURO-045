# Importing the administrator pilot

Integration is awaiting a readable copy of Auroraixion's pilot. On October 17,
2026, `maildev` could not list `/home/auroraixion/mailbridge-admin`, including
outside the execution sandbox. The email reports successful runtime tests;
those results have not yet been independently reviewed in this repository.

An administrator can run the following on the Ubuntu host to copy only the
named source, documentation, tests and result files into the private runtime
workspace. It does not change the source directory's access permissions or
copy mailbox data, certificates, private keys or credential files.

```sh
sudo bash <<'SH'
set -eu
src=/home/auroraixion/mailbridge-admin
dst=/home/maildev/projects/mailbridge-c/.runtime/admin-pilot-handoff
install -d -o maildev -g maildev -m 0700 "$dst" "$dst/filter" "$dst/tests"
for file in filter/from_filter.py filter/README.md tests/test_from_filter.py \
    test-submission-runtime.py header-filter-runtime-result.txt \
    submission-runtime-result.txt; do
    install -o maildev -g maildev -m 0600 "$src/$file" "$dst/$file"
done
SH
```

Keep this copy out of Git until it has been reviewed for credentials and
machine-specific values. Do not run the imported scripts before reviewing them.

After access is available:

1. Review ownership enforcement, authenticated identity provenance, protocol
   parsing, size limits, error handling and message-byte preservation.
2. Integrate reusable filter code and tests, documenting the capture-and-discard
   behavior explicitly. An SMTP success from that sink is not mailbox delivery.
3. Review and run the isolated tests and compare them with the reported results.
4. Design and verify actual durable mailbox delivery, including retry recovery
   and shared archive/C API backend integration, before enabling live acceptance.

Leave the DATA guard, live Postfix relay and public listeners unchanged during
this intake step.
