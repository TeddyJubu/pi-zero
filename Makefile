.PHONY: build lint test bench rss install clean

PREFIX ?= $(HOME)/.local

build:
	./scripts/build.sh

lint:
	zero lint-offsets --file bin/pi-zero.hex --json

test:
	./scripts/test.sh

bench:
	python3 benchmarks/benchmark.py --target pi-zero --runs 5

rss:
	python3 benchmarks/rss.py --target pi-zero

install:
	mkdir -p "$(PREFIX)/bin"
	install -m 755 bin/pi-zero "$(PREFIX)/bin/pi-zero"
	"$(PREFIX)/bin/pi-zero" --version

clean:
	rm -f bin/pi-zero bin/pi-zero.hex
