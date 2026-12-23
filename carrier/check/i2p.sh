#!/usr/bin/env bash
# Checks the I2P layer against a real router, i2pd, and a real peer, libtorrent. The router runs in a
# network namespace with nothing but loopback, so it never joins the I2P network: its tunnels have
# no hops and only destinations on this router reach each other. Our side plays the tracker over
# I2P, learns libtorrent's destination from its announce, connects to it and fetches a block.
#   i2p.sh <peer>     the program run.sh takes, with SAM and TRACKER in its environment
# Needs i2pd and sudo.
set -euo pipefail
if [ "${2:-}" != inside ]; then
  peer=$(realpath "$1")
  cd "$(dirname "$0")/../.."
  work=$(mktemp -d)
  trap 'sudo pkill -f "datadir=$work" || true; sudo rm -rf "$work"' EXIT
  blood build btorrent.carrier_check.main -o "$work/check" >/dev/null
  sudo unshare -n timeout 120 bash "$PWD/carrier/check/i2p.sh" "$peer" inside "$work"
  exit
fi
peer=$1 work=$3
ip link set lo up
cat > "$work/conf" <<C
reservedrange = false
ipv6 = false
nat = false
[http]
enabled = false
[httpproxy]
enabled = false
[socksproxy]
enabled = false
[nettime]
enabled = false
[reseed]
urls =
yggurls =
C
i2pd --conf="$work/conf" --datadir="$work/router" --netid=99 --host=127.0.0.1 --port=4567 --ifname4=lo --ipv4 \
  --floodfill --sam.port=7651 --reseed.threshold=0 --log=stdout > "$work/router.log" 2>&1 &
until (exec 3<>/dev/tcp/127.0.0.1/7651) 2>/dev/null; do sleep 0.2; done
hash=$("$peer" 7001 0 0 3 0 & sleep 1; kill $!) && hash=$(awk '/^hash/{print $2}' <<< "$hash")
"$work/check" i2p 127.0.0.1:7651 "$hash" > "$work/got" 2>&1 & ours=$!
until grep -q ^destination "$work/got"; do sleep 0.2; done
SAM=7651 TRACKER="http://$(awk '/^destination/{print $2}' "$work/got")/announce" "$peer" 7001 0 0 3 0 > "$work/peer" 2>&1 &
wait $ours || { cat "$work/got" "$work/peer"; exit 1; }
cat "$work/got"
kill %1 %3 2>/dev/null || true
