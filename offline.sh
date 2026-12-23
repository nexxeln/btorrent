#!/usr/bin/env bash
# Runs a command where there is no network but loopback, and fails when the command asked for a name
# outside .test and .invalid. No test of ours may ever talk to a public DHT router or tracker.
# With --any-name first, for programs that have to start a session with default settings, names are not
# judged, but then it refuses to run where it cannot cut the network off.
set -euo pipefail
judge=1
if [ "${1:-}" = --any-name ]; then judge=0; shift; fi
if [ "${1:-}" != --inside ]; then
    if ! unshare -rnm true 2>/dev/null; then
        echo "offline.sh: this system gives us no network of our own" >&2
        [ $judge = 1 ] || exit 1
        exec "$@"
    fi
    dir=$(mktemp -d)
    trap 'rm -rf "$dir"' EXIT
    unshare -rnm "$0" --inside "$dir" "$(id -u)" "$(id -g)" $judge "$@"
    exit
fi
dir=$2 uid=$3 gid=$4 judge=$5
shift 5
echo "nameserver 127.0.0.1" > "$dir/resolv.conf"
mount --bind "$dir/resolv.conf" /etc/resolv.conf
ip link set lo up
touch "$dir/names"
# A name server that knows no name and writes down each one it is asked for.
python3 -I - "$dir" <<'EOF' &
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("127.0.0.1", 53))
open(sys.argv[1] + "/ready", "w").close()
while True:
    ask, who = s.recvfrom(2048)
    at, name = 12, []
    while ask[at]:
        name.append(ask[at + 1:at + 1 + ask[at]].decode("latin1"))
        at += 1 + ask[at]
    with open(sys.argv[1] + "/names", "a") as f:
        print(".".join(name), file=f)
    s.sendto(ask[:2] + b"\x81\x83" + ask[4:6] + bytes(6) + ask[12:at + 5], who)
EOF
server=$!
trap 'kill $server' EXIT
for _ in $(seq 100); do [ -e "$dir/ready" ] && break; sleep 0.05; done
[ -e "$dir/ready" ]
status=0
unshare -U --map-user="$uid" --map-group="$gid" "$@" || status=$?
names=$(grep -vE '\.(test|invalid|local)$' "$dir/names" | sort -u || true)
if [ $judge = 1 ] && [ -n "$names" ]; then
    echo "offline.sh: these names were looked up, which only a layer of a test may answer:" $names >&2
    exit 1
fi
exit $status
