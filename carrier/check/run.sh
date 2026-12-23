#!/usr/bin/env bash
# Checks the layers against real programs: libtorrent for encrypted handshakes, Dante for SOCKS 4
# and 5 and tinyproxy for CONNECT. Needs danted, tinyproxy, python3 and sudo.
#   run.sh <peer>
# <peer> is a libtorrent program, kept outside this repository:
#   peer <port> <in policy> <out policy> <level> <prefer rc4> [<port to connect to>]
# It seeds the 1 MiB main.blood describes and prints "hash <info hash>" and its alerts.
set -euo pipefail
peer=$(realpath "$1")
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
clean() { sudo pkill -f "danted -f $work" || true; kill $(jobs -p) 2>/dev/null || true; rm -rf "$work"; }
trap clean EXIT
blood build btorrent.carrier_check.main -o "$work/check" >/dev/null
port=20000
bad=0

# start POLICY LEVEL PREFER [PORT]: libtorrent on $port, sets $hash and $running.
start() {
  rm -f "$work/peer"
  "$peer" $port "$1" "$1" "$2" "$3" ${4:-} > "$work/peer" 2>&1 & running=$!
  until grep -q 'listening on \[TCP' "$work/peer" 2>/dev/null; do sleep 0.05; done
  hash=$(awk '/^hash/{print $2}' "$work/peer")
}
stop() { kill $running; wait $running 2>/dev/null || true; }
# expect NAME WANTED: compares $work/got.
expect() {
  local got; got=$(tr '\n' ';' < "$work/got")
  case "$got" in *"$2"*) echo "ok      $1: $got" ;; *) echo "FAILED  $1: $got, wanted $2"; bad=1 ;; esac
}
# chosen LEVEL LEVEL PREFER: what an encrypted handshake should end in.
chosen() {
  case $(($1 & $2)) in
    0) echo "" ;;
    1) echo "handshake done, clear;block is right" ;;
    2) echo "handshake done, rc4;block is right" ;;
    3) [ "$3" = 1 ] && echo "handshake done, rc4;block is right" || echo "handshake done, clear;block is right" ;;
  esac
}

for theirs in 1 2 3; do for ours in 1 2 3; do for prefer in 0 1; do
  want=$(chosen $theirs $ours $prefer)
  port=$((port + 2))
  start 0 $theirs $prefer
  timeout 20 "$work/check" out 127.0.0.1:$port "$hash" $ours > "$work/got" 2>&1 || true
  expect "to libtorrent, levels $ours and $theirs, prefer $prefer" "${want:-the other side closed}"
  stop
  timeout 20 "$work/check" in 127.0.0.1:$((port + 1)) "$hash" $ours $prefer > "$work/got" 2>&1 & ours_runs=$!
  sleep 0.1
  start 0 $theirs $prefer $((port + 1))
  wait $ours_runs || true
  expect "from libtorrent, levels $theirs and $ours, prefer $prefer" "${want:-unsupported encryption mode}"
  stop
done; done; done

id me >/dev/null 2>&1 || sudo useradd -M -s /usr/sbin/nologin me
echo 'me:pw' | sudo chpasswd
dante() {
  cat > "$work/$1.conf" <<C
internal: 127.0.0.1 port = $2
external: 127.0.0.1
socksmethod: $3
user.privileged: root
user.notprivileged: nobody
client pass { from: 0.0.0.0/0 to: 0.0.0.0/0 }
socks pass { from: 0.0.0.0/0 to: 0.0.0.0/0 }
C
  sudo danted -f "$work/$1.conf" > "$work/$1.log" 2>&1 &
}
chmod 755 "$work"
dante open 21080 none
dante password 21081 username
web() { printf 'Port %s\nListen 127.0.0.1\nTimeout 60\n%s\n' "$1" "$2" > "$work/web$1"; tinyproxy -d -c "$work/web$1" > "$work/web$1.log" 2>&1 & }
web 21082 ""
web 21083 "BasicAuth me pw"
python3 -I -c '
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 21090))
while True:
    b, a = s.recvfrom(4096); s.sendto(b, a)' &
sleep 1

port=$((port + 2))
start 1 2 1
through() { timeout 20 "$work/check" out 127.0.0.1:$port "$hash" 2 "$2" 127.0.0.1:$3 > "$work/got" 2>&1 || true; expect "$1" "$4"; }
right="handshake done, rc4;block is right"
through "SOCKS 4 through Dante" 1 21080 "$right"
through "SOCKS 5 through Dante" 2 21080 "$right"
through "SOCKS 5 with a password through Dante" 3 21081 "$right"
through "SOCKS 5 without the password Dante wants" 2 21081 "SOCKS unsupported authentication method"
through "CONNECT through tinyproxy" 4 21082 "$right"
through "CONNECT with a password through tinyproxy" 5 21083 "$right"
through "CONNECT without the password tinyproxy wants" 4 21083 "Operation not supported"
stop
port=$((port + 2))
through "SOCKS 5 to a port nobody listens on" 2 21080 "Connection refused"
for p in 21080 21081; do
  timeout 20 "$work/check" udp 127.0.0.1:$p 127.0.0.1:21090 > "$work/got" 2>&1 || true
  expect "UDP through Dante on $p" "echo came back"
done
[ $bad = 0 ] && echo "everything agrees"
exit $bad
