CC ?= cc
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror

all: build/mailbridge
build/mailbridge: src/main.c
	mkdir -p build
	$(CC) $(CFLAGS) $< -o $@
test: build/mailbridge
	python3 tests/account_address.py
	python3 tests/account_preview.py
	python3 tests/account_sandbox.py
	python3 tests/dovecot_account_list.py
	python3 tests/dovecot_add_account.py
	python3 tests/recipient_policy.py
	python3 tests/mailbox_restore_evidence.py
	python3 tests/canonical_launch.py
	python3 tests/canonical_poll.py
	python3 tests/versioned_receipts.py
	python3 tests/canonical_screening.py
	python3 tests/inspect_mail.py
	python3 tests/mailbox_canonical_ingress.py
	python3 tests/mailbox_local_export.py
	python3 tests/mailbox_local_plan.py
	python3 tests/integration.py
	python3 tests/launcher.py
	python3 tests/kv_api.py
	python3 tests/inbound_poll.py
	python3 tests/inbound_cache.py
	python3 tests/inbound_status.py
	python3 tests/review_inbound.py
	python3 tests/local_access.py
	python3 tests/client_links.py
	python3 tests/submission_from_filter.py
	python3 tests/mailbox_delivery.py
	python3 tests/mailbox_reconcile.py
	python3 tests/mailbox_history.py
	python3 tests/mailbox_api.py
	python3 tests/mailbox_migration_manifest.py
	python3 tests/mailbox_inventory.py
	python3 tests/mailbox_migration_rehearsal.py
	python3 tests/shared_mailbox_client.py
test-submission-config:
	python3 tests/submission_config.py
test-dovecot-pilot: build/mailbridge
	python3 scripts/dovecot_pilot.py
test-migration-rehearsal: build/mailbridge
	python3 scripts/dovecot_pilot.py --migration-rehearsal
test-history-pilot: build/mailbridge
	python3 scripts/dovecot_pilot.py --history-pilot
clean:
	rm -rf build
.PHONY: all test clean test-submission-config test-dovecot-pilot test-history-pilot test-migration-rehearsal test-dated-migration-rehearsal

test-dated-migration-rehearsal: build/mailbridge
	python3 scripts/dovecot_pilot.py --migration-rehearsal --historical-replay

test-local-export-rehearsal: build/mailbridge
	python3 scripts/dovecot_pilot.py --local-export-rehearsal

.PHONY: test-local-export-rehearsal

test-canonical-ingress-pilot: build/mailbridge
	python3 scripts/dovecot_pilot.py --canonical-ingress-pilot

.PHONY: test-canonical-ingress-pilot
