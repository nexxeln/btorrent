#!/usr/bin/env bash
# Maps ports on miniupnpd, a real router, with NAT-PMP, PCP and UPnP, and connects through them from
# the other side. Needs Linux, sudo, python3 and miniupnpd-iptables. Everything happens in three
# network namespaces it deletes again. With LIBTORRENT=<program> that program maps the ports
# instead: it gets `natpmp` or `upnp` and our address, maps port 6881 and quits when its input ends.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
ours=btn-in router=btn-router world=btn-world
clean() {
  exec 3>&- || true
  sudo pkill -f "$work/upnp.conf" || true
  for n in $ours $router $world; do sudo ip netns del $n 2>/dev/null || true; done
  sudo rm -rf "$work"
}
trap clean EXIT
if [ -z "${LIBTORRENT:-}" ]; then blood build btorrent.nat_check.main -o "$work/check" >/dev/null; fi
for n in $ours $router $world; do sudo ip netns add $n; sudo ip -n $n link set lo up; done
sudo ip link add lan0 netns $ours type veth peer name lan0 netns $router
sudo ip link add wan0 netns $router type veth peer name wan0 netns $world
up() { sudo ip -n "$1" addr add "$3" dev "$2"; sudo ip -n "$1" link set "$2" up; }
up $ours lan0 10.0.0.7/24; up $router lan0 10.0.0.1/24
up $router wan0 5.6.7.8/24; up $world wan0 5.6.7.9/24
sudo ip -n $ours route add default via 10.0.0.1
sudo ip netns exec $router sysctl -qw net.ipv4.ip_forward=1
t() { sudo ip netns exec $router iptables-legacy "$@"; }
t -t nat -N MINIUPNPD; t -t nat -A PREROUTING -i wan0 -j MINIUPNPD
t -t nat -N MINIUPNPD-POSTROUTING; t -t nat -A POSTROUTING -o wan0 -j MINIUPNPD-POSTROUTING
t -N MINIUPNPD; t -A FORWARD -i wan0 -j MINIUPNPD

router_up() { # pcp|natpmp
  cat > "$work/upnp.conf" <<C
ext_ifname=wan0
listening_ip=lan0
enable_natpmp=yes
enable_upnp=yes
force_igd_desc_v1=$1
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
router_down() { sudo pkill -f "$work/upnp.conf"; sleep 0.5; }
rules() { t -t nat -S MINIUPNPD | grep -- '--dport' | sort || true; }

# Says hello to whoever comes in on port 6881. libtorrent listens there itself.
listen='
import socket, threading
s = socket.create_server(("10.0.0.7", 6881))
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("10.0.0.7", 6881))
def udp():
  while True: u.sendto(b"hello", u.recvfrom(9)[1])
threading.Thread(target=udp, daemon=True).start()
while True: s.accept()[0].sendall(b"hello")'
visit='
import socket
s = socket.create_connection(("5.6.7.8", 6881), 3)
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.settimeout(3); u.sendto(b"x", ("5.6.7.8", 6881))
print(s.recv(5).decode(), u.recv(5).decode())'
want="hello hello"
if [ -z "${LIBTORRENT:-}" ]; then
  sudo ip netns exec $ours python3 -I -c "$listen" & listener=$!
else
  listener= want=connected
  visit='
import socket
socket.create_connection(("5.6.7.8", 6881), 3); print("connected")'
fi

run() { # natpmp|upnp WHAT
  echo "== $2"
  rm -f "$work/in" "$work/log"; mkfifo "$work/in"; : > "$work/log"
  local run=("$work/check" "$1" 10.0.0.7 10.0.0.1)
  [ -z "${LIBTORRENT:-}" ] || run=("$LIBTORRENT" "$1" 10.0.0.7)
  sudo ip netns exec $ours setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups "${run[@]}" < "$work/in" > "$work/log" 2>&1 & local pid=$!
  exec 3> "$work/in"
  for _ in $(seq 150); do grep -q "^ready" "$work/log" && break; [ -d /proc/$pid ] || break; sleep 0.1; done
  grep -v '^  ' "$work/log" || true
  echo "rules on the router:"; rules
  local heard; heard=$(sudo ip netns exec $world timeout 8 python3 -I -c "$visit" 2>&1 | tail -1)
  echo "from the internet: $heard"
  exec 3>&-
  wait $pid || true
  sleep 0.5
  grep '^unmapped\|^failed' "$work/log" || true
  local left; left=$(rules)
  echo "rules left: ${left:-none}"
  if [ "$heard" != "$want" ] || [ -n "$left" ]; then echo FAILED; cat "$work/log"; tail -30 "$work/router.log"; exit 1; fi
}
router_up no
run natpmp PCP
grep -i 'pcp' "$work/router.log" | tail -1
[ -n "${LIBTORRENT:-}" ] || run natpmp-only NAT-PMP
run upnp "UPnP, second version"
router_down
router_up yes
run upnp "UPnP, first version"
[ -z "$listener" ] || sudo kill $listener 2>/dev/null || true
echo "ok"
