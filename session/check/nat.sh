#!/usr/bin/env bash
# A session maps its ports on miniupnpd, a real router, is reached through them from the other side, and takes
# them back when it stops. Then two sessions on one network find each other without a tracker or a peer to
# start from. Needs Linux, sudo, python3 and miniupnpd-iptables. Everything happens in network namespaces it
# deletes again.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
ours=btg-in other=btg-other router=btg-router world=btg-world
clean() {
  sudo pkill -f "$work/upnp.conf" || true
  sudo pkill -f "$work/check" || true
  for n in $ours $other $router $world; do sudo ip netns del $n 2>/dev/null || true; done
  sudo rm -rf "$work"
}
trap clean EXIT
blood build btorrent.gate_check.main -o "$work/check" >/dev/null
for n in $ours $other $router $world; do sudo ip netns add $n; sudo ip -n $n link set lo up; done
# The router has a switch on its side, with both of our machines on it.
sudo ip -n $router link add lan0 type bridge
sudo ip link add lan0 netns $ours type veth peer name port1 netns $router
sudo ip link add lan0 netns $other type veth peer name port2 netns $router
for p in port1 port2; do sudo ip -n $router link set $p master lan0 up; done
sudo ip link add wan0 netns $router type veth peer name wan0 netns $world
up() { sudo ip -n "$1" addr add "$3" dev "$2"; sudo ip -n "$1" link set "$2" up; }
up $ours lan0 10.0.0.7/24; up $other lan0 10.0.0.8/24; up $router lan0 10.0.0.1/24
up $router wan0 5.6.7.8/24; up $world wan0 5.6.7.9/24
for n in $ours $other; do sudo ip -n $n route add default via 10.0.0.1; done
sudo ip netns exec $router sysctl -qw net.ipv4.ip_forward=1
t() { sudo ip netns exec $router iptables-legacy "$@"; }
t -t nat -N MINIUPNPD; t -t nat -A PREROUTING -i wan0 -j MINIUPNPD
t -t nat -N MINIUPNPD-POSTROUTING; t -t nat -A POSTROUTING -o wan0 -j MINIUPNPD-POSTROUTING
t -N MINIUPNPD; t -A FORWARD -i wan0 -j MINIUPNPD
rules() { t -t nat -S MINIUPNPD | grep -- '--dport' | sort || true; }
in_ns() { local n=$1; shift; sudo ip netns exec "$n" setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups "$@"; }

router_up() { # NATPMP UPNP
  cat > "$work/upnp.conf" <<C
ext_ifname=wan0
listening_ip=lan0
enable_natpmp=$1
enable_upnp=$2
secure_mode=yes
min_lifetime=120
max_lifetime=86400
uuid=d87878f3-0d21-40cb-8059-44aa4e8bd917
lease_file=$work/leases
allow 1024-65535 10.0.0.0/24 1024-65535
deny 0-65535 0.0.0.0/0 0-65535
C
  sudo ip netns exec $router miniupnpd -d -f "$work/upnp.conf" -P "$work/pid" > "$work/router.log" 2>&1 &
  sleep 1
}
visit='
import socket
s = socket.create_connection(("5.6.7.8", 6881), 3)
print("connected from the internet to", s.getpeername()[0])'

map() { # WHAT NATPMP UPNP NAME
  echo "== $1"
  router_up "$2" "$3"
  mkdir "$work/map"
  in_ns $ours "$work/check" map "$work/map" > "$work/log" 2>&1 & local pid=$!
  for _ in $(seq 200); do grep -q "^ready" "$work/log" && break; sleep 0.1; done
  grep -v '^  ' "$work/log" || true
  echo "rules on the router:"; rules
  local heard; heard=$(sudo ip netns exec $world timeout 8 python3 -I -c "$visit" 2>&1 | tail -1)
  echo "$heard"
  touch "$work/map/stop"
  wait $pid || true
  sleep 0.5
  local left; left=$(rules)
  echo "rules left: ${left:-none}"
  local told=yes line
  for line in "external IP received: 5.6.7.8" "successfully mapped port using $4. local: 10.0.0.7 external port: TCP/6881" "successfully mapped port using $4. local: 10.0.0.7 external port: UDP/6881"; do
    grep -qxF "$line" "$work/log" || { echo "not said: $line"; told=no; }
  done
  # Lines for the log are indented.
  grep -q '^  ' "$work/log" || { echo "nothing was logged"; told=no; }
  if [ $told = no ] || [[ "$heard" != connected* ]] || [ -n "$left" ]; then echo FAILED; cat "$work/log"; tail -30 "$work/router.log"; exit 1; fi
  rm -r "$work/map"
  sudo pkill -f "$work/upnp.conf"; sleep 0.5
}
map "PCP" yes no NAT-PMP
map "UPnP" no yes UPnP

echo "== two sessions on one network"
mkdir "$work/seed" "$work/leech"
in_ns $ours "$work/check" seed "$work/seed" > "$work/seed.log" 2>&1 & seed=$!
sleep 1
in_ns $other "$work/check" leech "$work/leech" > "$work/leech.log" 2>&1 || true
touch "$work/seed/stop"; wait $seed || true
grep -h 'local\|LSD\|same\|nothing' "$work/leech.log" | sort | uniq -c
grep -q '^the same' "$work/leech.log" || { echo FAILED; cat "$work/seed.log" "$work/leech.log"; exit 1; }
echo ok
