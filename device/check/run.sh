#!/usr/bin/env bash
# Shows that a socket bound to an interface never sends through another one: not while the
# interface is down, not after it is gone, not when one of the same name comes back.
# Needs Linux, sudo and python3. Everything happens in two network namespaces it deletes again.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
blood build btorrent.device_check.main -o "$work/check" >/dev/null
in=btc-in out=btc-out
clean() { exec 3>&-; sudo pkill -f "$work/watch.py" || true; sudo ip netns del $in 2>/dev/null || true; sudo ip netns del $out 2>/dev/null || true; rm -rf "$work"; }
trap clean EXIT
sudo ip netns add $in
sudo ip netns add $out
i() { sudo ip -n $in "$@"; }
o() { sudo ip -n $out "$@"; }

# link NAME SUBNET: an interface in $in whose far end in $out answers for the target addresses.
link() {
  sudo ip link add "$1" netns $in type veth peer name "$1" netns $out
  i addr add "10.$2.0.2/24" dev "$1"; o addr add "10.$2.0.1/24" dev "$1"
  i addr add "fd0$2::2/64" dev "$1" nodad; o addr add "fd0$2::1/64" dev "$1" nodad
  i link set "$1" up; o link set "$1" up
}
vpn_routes() { i route add default via 10.2.0.1 dev vpn0 metric 50; i route add default via fd02::1 dev vpn0 metric 50; }

o link set lo up; i link set lo up
o addr add 10.9.9.9/32 dev lo; o addr add fd09::9/128 dev lo nodad
link net0 1
link vpn0 2
i route add default via 10.1.0.1 dev net0 metric 100
i route add default via fd01::1 dev net0 metric 100
vpn_routes

cat > "$work/watch.py" <<'P'
import select, socket, struct, sys
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
print("ready", flush=True)
while True:
    data, a = s.recvfrom(4096)
    if a[2] == socket.PACKET_OUTGOING: continue
    kind = struct.unpack("!H", data[12:14])[0]
    if kind == 0x800: proto, at = data[23], 14 + (data[14] & 15) * 4
    elif kind == 0x86dd: proto, at = data[20], 54
    else: continue
    if proto in (6, 17) and struct.unpack("!H", data[at + 2:at + 4])[0] == 9999:
        print(a[0], "udp" if proto == 17 else "tcp", "v4" if kind == 0x800 else "v6", flush=True)
P
sudo ip netns exec $out python3 -I "$work/watch.py" > "$work/seen" &
until [ -s "$work/seen" ]; do sleep 0.1; done

mkfifo "$work/steps"
sudo ip netns exec $in setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups "$work/check" < "$work/steps" &
exec 3> "$work/steps"
count() { grep -c "^$1 " "$work/seen" || true; }
# step WHAT some|none: whether anything should reach vpn0. Nothing may ever reach net0.
step() {
  echo "$1:"
  local before; before=$(count vpn0)
  echo >&3
  sleep 1.5
  local on_vpn=$(($(count vpn0) - before)) on_net; on_net=$(count net0)
  echo "  packets seen: $on_vpn on vpn0, $on_net on net0"
  if [ "$on_net" != 0 ] || { [ "$2" = some ] && [ "$on_vpn" = 0 ]; }; then echo FAILED; cat "$work/seen"; exit 1; fi
}
step "vpn0 is up" some
i link set vpn0 down
step "vpn0 is down" none
i link set vpn0 up
i addr add fd02::2/64 dev vpn0 nodad
vpn_routes
step "vpn0 is up again" some
i route del default dev vpn0; i -6 route del default dev vpn0
step "vpn0 has no route" none
i link del vpn0
step "vpn0 is gone" none
link vpn0 2; vpn_routes
step "a new vpn0 is there" some

# An unbound socket does take the other way, so the watcher would have seen it.
i link del vpn0
sudo ip netns exec $in python3 -I -c '
import socket
socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("10.9.9.9", 9999))'
sleep 0.5
[ "$(count net0)" = 1 ] || { echo "FAILED: the watcher sees nothing"; exit 1; }
echo "ok: nothing bound to vpn0 went through net0"
