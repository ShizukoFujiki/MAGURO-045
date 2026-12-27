CC ?= cc
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror

all: build/mailbridge
build/mailbridge: src/main.c
	mkdir -p build
	$(CC) $(CFLAGS) $< -o $@
test: build/mailbridge
	python3 tests/integration.py
	python3 tests/launcher.py
	python3 tests/kv_api.py
	python3 tests/inbound_poll.py
	python3 tests/acknowledgment_regression.py
	python3 tests/inbound_status.py
	python3 tests/review_inbound.py
	python3 tests/local_access.py
	python3 tests/client_links.py
	python3 tests/claude_staging_runtime_permissions.py
	python3 tests/submission_from_filter.py
	python3 tests/imap_source_idempotency.py
	python3 tests/imap_api_secret_files.py
	python3 tests/imap_api_mailbox_index.py
test-robinhood-alias-acceptance:
	python3 tests/robinhood_alias_acceptance.py
clean:
	rm -rf build
.PHONY: all test test-robinhood-alias-acceptance clean
