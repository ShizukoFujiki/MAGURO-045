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
	python3 tests/fetch_inbound.py
	python3 tests/submission_milter.py
	python3 tests/inbound_poll.py
	python3 tests/inbound_status.py
	python3 tests/review_inbound.py
	python3 tests/local_access.py
	python3 tests/client_links.py
test-submission-milter-runtime:
	python3 tests/submission_milter_runtime.py
clean:
	rm -rf build
.PHONY: all test test-submission-milter-runtime clean
