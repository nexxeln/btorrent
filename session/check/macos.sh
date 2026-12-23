#!/usr/bin/env bash
# The tests on a Mac, with what they do not try there. `macos.sh [blood test's arguments]`.
#
# Needs Blood, Homebrew's llvm@20 and lld@20, and Python 3. Asks for `sudo` once: a Mac answers only at 127.0.0.1, and
# the tests have peers at other loopback addresses. They stay until it starts again.
set -euo pipefail
cd "$(dirname "$0")/../.."
[ "$(uname)" = Darwin ] || { echo "macos.sh: this is not a Mac" >&2; exit 1; }
have=$(ifconfig lo0)
for a in 127.0.0.{2..254} 127.0.1.{1..20} 127.0.2.{1..64} 127.0.3.1 127.1.1.1 127.255.0.1; do
  grep -q "inet $a " <<<"$have" || sudo ifconfig lo0 alias "$a" netmask 255.255.255.255
done
log=$(mktemp)
trap 'rm -f "$log"' EXIT
status=0
# Many tests at once need more than Blood's 30 seconds on a Mac.
./offline.sh blood test --show-output --timeout 90 "$@" 2>&1 | tee "$log" | grep -v '^  pass\|skipped here' || status=$?
echo "== not tried on a Mac"
grep -o 'skipped here: .*' "$log" | sort | uniq -c || true
exit $status
