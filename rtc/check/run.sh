#!/usr/bin/env bash
# Moves bytes both ways between two of our peers over real UDP sockets. With PEER set to a program that
# takes the same arguments without the port, built on another implementation, it runs both pairings with
# that one too.
#   [PEER=path] rtc/check/run.sh [BYTES]
set -euo pipefail
cd "$(dirname "$0")/../.."
bytes=${1:-100000000}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
blood build btorrent.rtc_check.main --release -o "$work/ours" >/dev/null
bad=0
pair() {
  rm -f "$work/ab" "$work/ba"; mkfifo "$work/ab" "$work/ba"
  timeout 60 $2 > "$work/ab" < "$work/ba" 2> "$work/a.err" &
  timeout 60 $3 < "$work/ab" > "$work/ba" 2> "$work/b.err" || true
  wait || true
  local got; got=$(cat "$work/a.err" "$work/b.err" | grep '^sank' || true)
  if [ -n "$got" ]; then echo "ok      $1: $got"; else echo "FAILED  $1:"; cat "$work/a.err" "$work/b.err"; bad=1; fi
}
o="$work/ours"
pair "ours to ours" "$o offer flood 7001 $bytes" "$o answer sink 7002 $bytes"
pair "back" "$o offer sink 7001 $bytes" "$o answer flood 7002 $bytes"
if [ -n "${PEER:-}" ]; then
  pair "ours to theirs, we offer" "$o offer flood 7001 $bytes" "$PEER answer sink $bytes"
  pair "ours to theirs, they offer" "$PEER offer sink $bytes" "$o answer flood 7002 $bytes"
  pair "theirs to ours, we offer" "$o offer sink 7001 $bytes" "$PEER answer flood $bytes"
  pair "theirs to ours, they offer" "$PEER offer flood $bytes" "$o answer sink 7002 $bytes"
fi
exit $bad
