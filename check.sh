#!/usr/bin/env bash
# Everything a change must pass: the library, the packages inside it, and the parity count.
set -euo pipefail
cd "$(dirname "$0")"
blood pkg fetch
find . -name package.blood -not -path '*/.blood/*' | sort | while read -r p; do
  d=$(dirname "$p")
  echo "== $d"
  (cd "$d" && blood check && blood test)
done
(cd parity && blood build btorrent.parity.main -o .blood/parity >/dev/null)
parity/.blood/parity
