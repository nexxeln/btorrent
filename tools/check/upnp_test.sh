#!/usr/bin/env bash
# Runs upnp_test beside a router that maps ports with UPnP, with NAT-PMP and with both, and compares what it
# prints and what it asks for with what libtorrent's did, which is in tools/testdata/upnp_test.txt. Needs Linux,
# sudo and python3. Everything happens in two network namespaces it deletes again. With LIBTORRENT=<program>
# that program runs instead and its side is written.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
near=btu-in far=btu-router
clean() {
  sudo pkill -f "router.py 10.0.0.1 1.2.3.4" || true
  for n in $near $far; do sudo ip netns del $n 2>/dev/null || true; done
  rm -rf "$work"
}
trap clean EXIT
program=${LIBTORRENT:-$work/upnp_test}
[ -n "${LIBTORRENT:-}" ] || blood build btorrent.tools.upnp_test.main -o "$program" >/dev/null
for n in $near $far; do sudo ip netns add $n; sudo ip -n $n link set lo up; done
sudo ip link add lan0 netns $near type veth peer name lan0 netns $far
sudo ip -n $near addr add 10.0.0.2/24 dev lan0; sudo ip -n $far addr add 10.0.0.1/24 dev lan0
for n in $near $far; do sudo ip -n $n link set lan0 up; done
sudo ip -n $near route add default via 10.0.0.1
sudo ip -n $far route add default via 10.0.0.2
in_ns() { local n=$1; shift; sudo ip netns exec "$n" setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups "$@"; }

# One order for lines that can come in any, since both kinds of router are asked at once.
for ways in upnp natpmp "upnp natpmp"; do
  in_ns $far python3 -I tools/testdata/router.py 10.0.0.1 1.2.3.4 $ways > "$work/asked" 2>&1 & router=$!
  sleep 1
  echo "== $ways"
  code=0; in_ns $near timeout 60 "$program" > "$work/said" 2>&1 || code=$?
  echo "exit $code"
  tr -d '\r' < "$work/said" | sed 's/\x1b\[[0-9;]*m//g' | awk '/done mapping/ { part = 1 } NF { print part + 0, $0 }' | LC_ALL=C sort
  echo "-- asked"; LC_ALL=C sort "$work/asked"
  sudo pkill -f "router.py 10.0.0.1 1.2.3.4" || true
  wait $router 2>/dev/null || true
done > "$work/all"
if [ -n "${LIBTORRENT:-}" ]; then cp "$work/all" tools/testdata/upnp_test.txt; exit; fi
# libtorrent calls each UPnP mapping that is removed an error, see docs/better.md.
grep -v "unknown UPnP error (-1)" tools/testdata/upnp_test.txt | diff - "$work/all" && echo "the same as libtorrent"
