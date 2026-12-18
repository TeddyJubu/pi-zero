#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.zerolang/bin:$PATH"
zero --version | grep '^zero 0\.12\.0 '
python3 scripts/link.py
zero pack --file bin/pi-zero.hex --out bin/pi-zero --executable
