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
# These start hundreds of sessions, and take 13 of the 30 seconds that a test has even when they run alone.
slow=()
for t in "" " when half of it is on the disk" " when the files on the disk are all wrong"; do
  slow+=(--timeout="btorrent.harness.every kind of torrent downloads$t=90")
done
# Their disk stands still for 20 of the 30 seconds.
for t in uTP WebRTC; do slow+=(--timeout="btorrent.a $t download outlasts a disk that stands still for 20 seconds=90"); done
./offline.sh blood test "${slow[@]}" ${skip[@]+"${skip[@]}"}
blood build btorrent.parity.main -o .blood/parity >/dev/null
.blood/parity
