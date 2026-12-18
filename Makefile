.PHONY: build build-mac lint lint-mac test test-mac bench rss install clean

PREFIX ?= $(HOME)/.local
UNAME_S := $(shell uname -s)
UNAME_M := $(shell uname -m)

ifeq ($(UNAME_S),Darwin)
  ifeq ($(UNAME_M),arm64)
    TARGET_BIN := bin/pi-zero-darwin-arm64
  endif
endif
TARGET_BIN ?= bin/pi-zero

build:
	./scripts/build.sh

build-mac:
	./scripts/build_darwin_arm64.sh

lint:
	zero lint-offsets --file bin/pi-zero.hex --json

lint-mac:
	zero lint-offsets --file bin/pi-zero-darwin-arm64.hex --json

test:
	./scripts/test.sh

test-mac:
	./scripts/test_darwin_arm64.sh

bench:
	python3 benchmarks/benchmark.py --target pi-zero --runs 5

rss:
	python3 benchmarks/rss.py --target pi-zero

install:
	mkdir -p "$(PREFIX)/bin"
	install -m 755 "$(TARGET_BIN)" "$(PREFIX)/bin/pi-zero"
	@if [ "$(UNAME_S)" = "Darwin" ]; then codesign --verify --strict "$(PREFIX)/bin/pi-zero" 2>/dev/null || codesign -f -s - "$(PREFIX)/bin/pi-zero"; fi
	"$(PREFIX)/bin/pi-zero" --version

clean:
	rm -f bin/pi-zero bin/pi-zero.hex bin/pi-zero-darwin-arm64 bin/pi-zero-darwin-arm64.hex
