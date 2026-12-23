#!/usr/bin/env bash
# Real libtorrent and btorrent find each other by local discovery, over IPv4 and IPv6. They run in two
# network namespaces with a cable between them. Needs Linux, sudo and reference.cpp built.
# LIBTORRENT=<reference> nat/check/lsd.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
ours=btl-ours theirs=btl-theirs
clean() {
  exec 3>&- || true
  for n in $ours $theirs; do sudo ip netns del $n 2>/dev/null || true; done
  rm -rf "$work"
}
trap clean EXIT
blood build btorrent.lsd_check.main -o "$work/check" >/dev/null
for n in $ours $theirs; do sudo ip netns add $n; sudo ip -n $n link set lo up; done
sudo ip link add lan0 netns $ours type veth peer name lan0 netns $theirs
sudo ip -n $ours addr add 10.0.0.7/24 dev lan0; sudo ip -n $theirs addr add 10.0.0.9/24 dev lan0
sudo ip -n $ours addr add fd00::7/64 dev lan0 nodad; sudo ip -n $theirs addr add fd00::9/64 dev lan0 nodad
for n in $ours $theirs; do sudo ip -n $n link set lan0 up; done
sleep 2
hash=0123456789abcdef0123456789abcdef01234567
in_ns() { local n=$1; shift; sudo ip netns exec "$n" setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups "$@"; }
link=$(in_ns $ours cat /sys/class/net/lan0/ifindex 2>/dev/null || sudo ip netns exec $ours ip -o link show lan0 | cut -d: -f1)
run() { # OURS THEIRS
  echo "== $1 and $2"
  rm -f "$work/in"; mkfifo "$work/in"
  in_ns $ours "$work/check" "$1" "$link" $hash > "$work/ours" 2>&1 & local a=$!
  in_ns $theirs "$LIBTORRENT" lsd "$2" $hash < "$work/in" > "$work/theirs" 2>&1 & local b=$!
  exec 3> "$work/in"
  wait $a || { cat "$work/ours"; exit 1; }
  exec 3>&-
  wait $b || true
  echo "btorrent heard:"; grep '^peer' "$work/ours" | sort | uniq -c || true
  echo "libtorrent heard:"; grep '^peer' "$work/theirs" | sort | uniq -c || true
  if ! grep -q '^peer' "$work/ours" || ! grep -q '^peer' "$work/theirs"; then echo FAILED; cat "$work/ours" "$work/theirs"; exit 1; fi
}
run 10.0.0.7 10.0.0.9
run fd00::7 '[fd00::9]'
echo ok
