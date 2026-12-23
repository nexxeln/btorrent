#!/usr/bin/env bash
# Shows that a session told to use one interface never sends anything through another one: not while the
# interface is down, not after it is gone, and that it comes back by itself when the interface does. Behind a
# proxy it also sends nothing to anyone but the proxy. With `dns_servers` set, no question for a name takes another
# way either, whether the server answers, is silent or is gone.
# Needs Linux, sudo and python3. Everything happens in two network namespaces it deletes again.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
blood build btorrent.vpn_check.main -o "$work/check" >/dev/null
in=btv-in out=btv-out
clean() { sudo pkill -f "$work/watch.py" || true; sudo pkill -f "$work/socks.py" || true; for p in $(pgrep -f "python3 -I $work/dns.py"); do sudo kill -KILL $p || true; done; sudo rm -rf "/etc/netns/$in"; sudo pkill -f "$work/check" || true; sudo ip netns del $in 2>/dev/null || true; sudo ip netns del $out 2>/dev/null || true; rm -rf "$work"; }
trap clean EXIT
sudo ip netns add $in; sudo ip netns add $out
i() { sudo ip -n $in "$@"; }
o() { sudo ip -n $out "$@"; }
link() {
  sudo ip link add "$1" netns $in type veth peer name "$1" netns $out
  o addr add "10.$2.0.1/24" dev "$1"; o link set "$1" up
  o addr add "fd0$2::1/64" dev "$1" nodad
}
# The addresses go when an interface does, so they are set each time. The routes come $4 seconds later.
up() {
  i link set "$1" up
  i addr replace "10.$2.0.2/24" dev "$1"; i addr replace "fd0$2::2/64" dev "$1" nodad
  sleep "${4:-0}"
  i route replace default via "10.$2.0.1" dev "$1" metric "$3"; i route replace default via "fd0$2::1" dev "$1" metric "$3"
}
o link set lo up; i link set lo up
o addr add 10.9.9.9/32 dev lo; o addr add fd09::9/128 dev lo nodad
link net0 1; up net0 1 100

cat > "$work/watch.py" <<'P'
import socket, struct
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
far = (socket.inet_aton("10.9.9.9"), socket.inet_pton(socket.AF_INET6, "fd09::9"))
print("ready", flush=True)
while True:
    data, a = s.recvfrom(4096)
    if a[2] == socket.PACKET_OUTGOING: continue
    kind = struct.unpack("!H", data[12:14])[0]
    if kind == 0x800: proto, to, mark, own = data[23], data[30:34], data[15] >> 2, socket.inet_ntoa(data[26:30])
    elif kind == 0x86dd: proto, to, mark, own = data[20], data[38:54], (struct.unpack("!H", data[14:16])[0] >> 6) & 63, socket.inet_ntop(socket.AF_INET6, data[22:38])
    else: continue
    # The rest is for routers and neighbours. The system itself sends neither TCP nor UDP here, and IGMP only
    # for groups that a program joined.
    what = {2: "igmp", 6: "tcp", 17: "udp"}.get(proto)
    at = 34 if kind == 0x800 else 54
    if what in ("tcp", "udp") and data[at + 2:at + 4] == b"\0\x35": print(a[0], "dns", flush=True)
    # A late packet for a connection that is gone finds no socket, and the system itself refuses it, by any way it likes. A
    # connection of ours would have shown its first packet as well.
    if what == "tcp" and data[at + 13] & 4 and a[0] == "net0": print("system", a[0], "tcp reset from", own, flush=True); continue
    if what: print(a[0], what if to in far else "near-" + what, "v4" if kind == 0x800 else "v6", "dscp%d" % mark, own, "flags%02x" % data[at + 13] if what == "tcp" else "", flush=True)
P
# A SOCKS 5 proxy that gives everyone a relay, takes what comes to it and reaches nobody.
cat > "$work/socks.py" <<'P'
import socket, threading
relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); relay.bind(("10.9.9.9", 1081))
def sink():
    while True: relay.recv(65535)
threading.Thread(target=sink, daemon=True).start()
door = socket.create_server(("10.9.9.9", 1080), backlog=64)
def serve(c):
    try:
        c.recv(512); c.sendall(b"\5\0")
        q = c.recv(512)
        if q[1] == 3:
            c.sendall(b"\5\0\0\1" + socket.inet_aton("10.9.9.9") + (1081).to_bytes(2, "big"))
            while c.recv(512): pass
        else: c.sendall(b"\5\5\0\1" + bytes(6))
    except (OSError, IndexError): pass
    c.close()
while True: threading.Thread(target=serve, args=(door.accept()[0],), daemon=True).start()
P
sudo ip netns exec $out python3 -I "$work/socks.py" &
sudo ip netns exec $out python3 -I "$work/watch.py" > "$work/seen" &
until [ -s "$work/seen" ]; do sleep 0.1; done
count() { grep -c "^$1 $2" "$work/seen" || true; } # by the start of the line
# step WHAT some|none|proxy|near: whether anything should reach vpn0, with a proxy nobody else, and with near only neighbours may. Nothing may reach net0.
step() {
  sleep 1
  local tcp udp near; tcp=$(count vpn0 tcp); udp=$(count vpn0 udp); near=$(count vpn0 near)
  sleep 3
  tcp=$(($(count vpn0 tcp) - tcp)); udp=$(($(count vpn0 udp) - udp)); near=$(($(count vpn0 near) - near))
  local on_net; on_net=$(count net0 "")
  echo "  $1: $tcp TCP and $udp UDP packets on vpn0 and $near to routers and neighbours, $on_net on net0"
  # Whoever is behind vpn0 must not learn the addresses of net0.
  if grep -qE "^vpn0 .* (10\.1\.0\.2|fd01::2) " "$work/seen"; then echo "FAILED: a packet on vpn0 came from an address of net0"; sort "$work/seen" | uniq -c; exit 1; fi
  if [ "$on_net" != 0 ] || { [ "$2" = some ] && { [ $tcp = 0 ] || [ $udp = 0 ] || [ $near = 0 ]; }; } || { [ "$2" = proxy ] && { [ $tcp = 0 ] || [ $udp = 0 ] || [ $near != 0 ]; }; } || { [ "$2" = near ] && [ $((tcp + udp)) != 0 ]; } || { [ "$2" = none ] && [ $((tcp + udp + near)) != 0 ]; }; then echo FAILED; sort "$work/seen" | uniq -c; exit 1; fi
}
go() { sudo ip netns exec $in setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups "$work/check" "$@" 2> "$work/said" & }
run() { # LISTEN EXITS FAR METRIC [PROXY]: the system prefers net0, whose metric is 100, when METRIC is higher
  local some=some; [ -z "${5:-}" ] || some=proxy
  echo "listen_interfaces=$1 outgoing_interfaces=$2 to $3, metric $4${5:+, proxy $5}"
  i link del vpn0 2>/dev/null || true
  link vpn0 2; up vpn0 2 "$4"
  go "$1" "$2" "$3" 40 ${5:+"$5"}
  local pid=$!
  step "vpn0 is up" $some
  i link set vpn0 down; step "vpn0 is down" none
  up vpn0 2 "$4"; step "vpn0 is up again" $some
  i route del default dev vpn0; i -6 route del default dev vpn0; sleep 1; i link del vpn0; step "vpn0 is gone" none
  # The system would connect from the address of net0 then, and the answer would come there.
  link vpn0 2; i link set vpn0 up; step "a new vpn0 has no address yet" near
  # A VPN gives its interface an address first and the route after it.
  up vpn0 2 "$4" 2; step "a new vpn0 is there" $some
  sudo pkill -f "$work/check" || true; wait $pid || true
  sort "$work/said" | uniq -c
}
run 0.0.0.0:6881,[::]:6881 vpn0 10.9.9.9 50
run 0.0.0.0:6881,[::]:6881 vpn0 10.9.9.9 200
run vpn0:6881 vpn0 10.9.9.9 50
run vpn0:6881 vpn0 '[fd09::9]' 200
run 0.0.0.0:6881 10.2.0.2 10.9.9.9 200
# The peers and trackers are at 10.9.9.8 then, and nothing may go there.
run 0.0.0.0:6881 vpn0 10.9.9.8 50 10.9.9.9
run 0.0.0.0:6881 vpn0 10.9.9.8 200 10.9.9.9
run vpn0:6881 10.2.0.2 10.9.9.8 200 10.9.9.9
echo "how packets looked:"; sort "$work/seen" | uniq -c
# `peer_dscp` is 1 unless a program sets it, and marks what goes to peers over TCP and all of UDP.
for way in "tcp v4" "udp v4" "tcp v6" "udp v6"; do [ "$(count vpn0 "$way dscp1")" != 0 ] || { echo "FAILED: no $way packet has the mark"; exit 1; }; done
[ "$(count vpn0 "udp v4 dscp0")" = 0 ] || { echo "FAILED: a UDP packet has no mark"; exit 1; }

# Without the setting a session does take the other way, so the watcher would have seen it.
i link del vpn0
go 0.0.0.0:6881 "" 10.9.9.9 4
wait $! || true
# The system tells routers a second time that it left a group.
sleep 3
{ [ "$(count net0 tcp)" != 0 ] && [ "$(count net0 near)" != 0 ]; } || { echo "FAILED: the watcher sees nothing"; exit 1; }
echo "ok: nothing told to use vpn0 went through net0, and the system itself refused $(count system net0) late packets there"

# Behind a proxy it takes net0 as well, but only to the proxy. The peers and trackers are at 10.9.9.8 now, where every
# packet would count as one to a neighbour, like those of port mapping and local discovery.
tcp=$(count net0 tcp) udp=$(count net0 udp) near=$(count net0 near)
go 0.0.0.0:6881 "" 10.9.9.8 6 10.9.9.9
sleep 7
tcp=$(($(count net0 tcp) - tcp)) udp=$(($(count net0 udp) - udp)) near=$(($(count net0 near) - near))
echo "behind a proxy: $tcp TCP and $udp UDP packets to it, $near to anyone else"
if [ $tcp = 0 ] || [ $udp = 0 ] || [ $near != 0 ]; then echo FAILED; sort "$work/seen" | uniq -c; sort "$work/said" | uniq -c; exit 1; fi
echo "ok: a session behind a proxy speaks to nobody else"

# Names. The system would ask 10.1.0.1, over net0. The server in `dns_servers` is behind vpn0 and says that every name is
# 10.9.9.9, so a TCP packet there means that a name was found.
cat > "$work/dns.py" <<'P'
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("10.9.9.9", 53))
while True:
    q, who = s.recvfrom(2048)
    end = q.index(b"\0", 12) + 5
    v4 = q[end - 4:end - 2] == b"\0\1"
    s.sendto(q[:2] + b"\x81\x80\0\1" + (b"\0\1" if v4 else b"\0\0") + bytes(4) + q[12:end] + (b"\xc0\x0c\0\1\0\1\0\0\0\x3c\0\4" + socket.inet_aton("10.9.9.9") if v4 else b""), who)
P
# signal NAME: to the server. `sudo pkill -f` would hit its own sudo.
signal() { sudo kill -"$1" $(pgrep -f "python3 -I $work/dns.py"); }
answer() { sudo ip netns exec $out python3 -I "$work/dns.py" & }
sudo mkdir -p "/etc/netns/$in"; echo "nameserver 10.1.0.1" | sudo tee "/etc/netns/$in/resolv.conf" >/dev/null
# names WHAT found|asked|none
names() {
  sleep 1.5
  local dns tcp on_net; dns=$(count vpn0 dns); tcp=$(count vpn0 tcp); on_net=$(count net0 "")
  sleep 3
  dns=$(($(count vpn0 dns) - dns)); tcp=$(($(count vpn0 tcp) - tcp)); on_net=$(($(count net0 "") - on_net))
  echo "  $1: $dns questions and $tcp TCP packets on vpn0, $on_net packets on net0"
  case "$2" in found) [ $dns != 0 ] && [ $tcp != 0 ];; asked) [ $dns != 0 ] && [ $tcp = 0 ];; none) [ $((dns + tcp)) = 0 ];; esac && [ $on_net = 0 ] || { echo FAILED; tail -40 "$work/seen"; exit 1; }
}
seek() { sudo ip netns exec $in setpriv --reuid "$(id -u)" --regid "$(id -g)" --clear-groups env DNS_SERVERS="$1" "$work/check" vpn0:6881 "$2" 10.9.9.9 "$3" 2>/dev/null & }
for exits in vpn0 10.2.0.2; do
  echo "names over $exits, with dns_servers=10.9.9.9"
  link vpn0 2; up vpn0 2 200
  # Questions to the server have to be able to take net0 as well, or nothing would be shown.
  answer
  seek 10.9.9.9 $exits 60; pid=$!
  names "the server answers" found
  signal STOP; names "the server is silent" asked
  i link set vpn0 down; names "vpn0 is down while it is asked" none
  up vpn0 2 200; names "vpn0 is up again" asked
  signal KILL; names "the server is gone" asked
  answer; names "the server is back" found
  i route del default dev vpn0; i -6 route del default dev vpn0; i link del vpn0; names "vpn0 is gone" none
  link vpn0 2; up vpn0 2 200; names "a new vpn0 is there" found
  sudo pkill -f "$work/check" || true; wait $pid || true
  signal KILL; i link del vpn0
done
link vpn0 2; up vpn0 2 200
before=$(count net0 dns)
seek "" vpn0 4; wait $! || true
[ "$(count net0 dns)" != "$before" ] || { echo "FAILED: the system's own questions were not seen"; exit 1; }
echo "ok: with dns_servers no question went through net0, and without it the system's did"
