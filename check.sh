#!/usr/bin/env bash
# Everything a change must pass: the library, the packages beside it, and the parity count.
set -euo pipefail
cd "$(dirname "$0")"
blood pkg fetch
blood check
blood test
blood build btorrent.parity.main -o .blood/parity >/dev/null
.blood/parity
