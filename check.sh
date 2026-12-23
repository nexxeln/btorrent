#!/usr/bin/env bash
# Everything a change must pass: the library, the packages beside it, and the parity count.
set -euo pipefail
cd "$(dirname "$0")"
blood pkg fetch
blood check
# The tests of the C interface and the Python module take minutes, so they run here only when their results can have changed.
skip=()
if [ -z "${CI:-}" ] && base=$(git merge-base HEAD origin/main 2>/dev/null) &&
  git diff --quiet "$base" -- bindings core session && [ -z "$(git status --porcelain -- bindings core session)" ]; then
  skip=(--skip-tag bindings)
fi
./offline.sh blood test ${skip[@]+"${skip[@]}"}
blood build btorrent.parity.main -o .blood/parity >/dev/null
.blood/parity
