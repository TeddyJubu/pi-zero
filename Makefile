.PHONY: build build-mac build-core build-core-mac build-https-worker lint lint-mac test test-mac test-tui bench bench-mac rss install install-mac-agent clean

PREFIX ?= $(HOME)/.local
UNAME_S := $(shell uname -s)
UNAME_M := $(shell uname -m)

ifeq ($(UNAME_S),Darwin)
  ifeq ($(UNAME_M),arm64)
    TARGET_BIN := bin/pi-zero-darwin-arm64
  endif
endif
TARGET_BIN ?= bin/pi-zero

# Unified executables: authored Zerolang core + C99 TUI (`pi-zero --tui`).
# `build` runs in an Alpine linux/amd64 container when not on Linux x86-64.
build:
	./scripts/build.sh

build-mac:
	./scripts/build_darwin_arm64.sh

# Optional pure-Zerolang standalone cores (need the `zero` 0.12.0 toolchain).
build-core:
	./scripts/build_core.sh

build-core-mac:
	./scripts/build_core_darwin_arm64.sh

build-https-worker:
	clang -arch arm64 -Oz -Wall -Wextra -o bin/pi-zero-https-worker src/darwin-arm64/https_worker.c -lcurl
	codesign -f -s - bin/pi-zero-https-worker

lint:
	zero lint-offsets --file bin/pi-zero.hex --json

lint-mac:
	zero lint-offsets --file bin/pi-zero-darwin-arm64.hex --json

test:
	./scripts/test.sh

test-mac:
	./scripts/test_darwin_arm64.sh
	python3 tests/test_https_worker.py -v

test-tui:
	python3 tests/test_tui.py -v

bench:
	python3 benchmarks/benchmark.py --target pi-zero --runs 5

bench-mac:
	python3 benchmarks/bench_mac_v2.py --runs 10

rss:
	python3 benchmarks/rss.py --target pi-zero

install:
	mkdir -p "$(PREFIX)/bin"
	install -m 755 "$(TARGET_BIN)" "$(PREFIX)/bin/pi-zero"
	@if [ "$(UNAME_S)" = "Darwin" ]; then \
	  codesign --verify --strict "$(PREFIX)/bin/pi-zero" 2>/dev/null || codesign -f -s - "$(PREFIX)/bin/pi-zero"; \
	fi
	"$(PREFIX)/bin/pi-zero" --version
	"$(PREFIX)/bin/pi-zero" --tui --version

install-mac-agent:
	./macos/install-agent.sh

clean:
	rm -rf build
	rm -f bin/pi-zero bin/pi-zero.hex bin/pi-zero-darwin-arm64 bin/pi-zero-darwin-arm64.hex bin/pi-zero-https-worker bin/pi-zero-core bin/pi-zero-core-darwin-arm64
