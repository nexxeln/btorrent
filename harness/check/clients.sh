#!/usr/bin/env bash
# btorrent downloads from and seeds to real libtorrent, transmission and aria2, one at a time and then all in
# one swarm. Every client ends with the same files, compared byte for byte. Needs Linux, sudo, transmission-daemon,
# transmission-cli and aria2. LIBTORRENT is the reference client of docs/harness.md; without it libtorrent is left
# out. An argument picks the cases whose name contains it. Everything happens in a network of its own.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ -z "${INSIDE:-}" ]; then
  work=$(mktemp -d /dev/shm/btorrent-clients.XXXX)
  trap 'sudo rm -rf "$work"' EXIT
  blood build btorrent.harness.main -o "$work/harness" >/dev/null
  blood build btorrent.tools.make_torrent.main -o "$work/make_torrent" >/dev/null
  blood build btorrent.tools.torrent2magnet.main -o "$work/torrent2magnet" >/dev/null
  sudo env INSIDE=1 WORK="$work" LIBTORRENT="${LIBTORRENT:-}" unshare -n --kill-child -pf --mount-proc bash "$0" "$@"
  exit
fi

ip link set lo up
for n in 1 2 3 4 5 6; do ip addr add 10.7.0.$n/32 dev lo; done
cd "$WORK"
tracker=http://10.7.0.1:6969/announce
mkdir -p src/film/extras
head -c 21000000 /dev/urandom > src/film/film.bin
head -c 3000001 /dev/urandom > src/film/extras/one.bin
head -c 16384 /dev/urandom > src/film/extras/two.bin
printf x > src/film/extras/tiny.txt
transmission-create -o v1.torrent -t $tracker -s 64 src/film >/dev/null
./make_torrent src/film -o hybrid.torrent -t $tracker -s 65536 >/dev/null
./make_torrent src/film -o v2.torrent -t $tracker -s 65536 -2 >/dev/null
for k in v1 hybrid v2; do ./torrent2magnet $k.torrent > $k.magnet; done

# Runs a client in the background: <client> <seed|fetch> <address> <torrent or magnet> <folder> <any|rc4> [more]
run() {
  local who=$1 role=$2 at=$3 source=$4 dir=$5 enc=$6; shift 6
  mkdir -p "$dir"
  # Without the address, the system connects to 10.7.0.2 from 10.7.0.2. libtorrent, whose address that is, has
  # banned it by then, because the tracker told it of itself.
  local forced=(outgoing_interfaces=$at); [ "$enc" = rc4 ] && forced+=(out_enc_policy=0 in_enc_policy=0 allowed_enc_level=2)
  case $who in
    btorrent) ./harness client "$source" "$dir" $at:6881 "${forced[@]}" "$@" ;;
    libtorrent) if [ $role = seed ]; then "$LIBTORRENT" seed "$source" "$dir" $at:6881 "${forced[@]}" "$@"; else "$LIBTORRENT" fetch "$source" "$dir" $at:6881 0 "${forced[@]}" "$@"; fi ;;
    transmission)
      mkdir -p "$dir.conf"
      cat > "$dir.conf/settings.json" <<J
{ "bind-address-ipv4": "$at", "peer-port": 6881, "dht-enabled": false, "lpd-enabled": false, "utp-enabled": false, "port-forwarding-enabled": false,
  "encryption": $([ "$enc" = rc4 ] && echo 2 || echo 1), "rpc-bind-address": "$at", "rpc-port": 9091, "rpc-whitelist-enabled": false, "download-dir": "$WORK/$dir",
  "incomplete-dir-enabled": false, "message-level": 5, "trash-original-torrent-files": false, "ratio-limit-enabled": false }
J
      transmission-daemon -f -g "$dir.conf" & local d=$!
      for _ in $(seq 50); do transmission-remote $at:9091 -a "$source" >/dev/null 2>&1 && break; sleep 0.1; done
      wait $d ;;
    aria2)
      aria2c --dir="$dir" --interface=$at --listen-port=6881 --enable-dht=false --enable-dht6=false --bt-enable-lpd=false --disable-ipv6=true --seed-ratio=0.0 --file-allocation=none \
        --check-integrity=$([ $role = seed ] && echo true || echo false) --allow-overwrite=true --bt-tracker-connect-timeout=5 $([ "$enc" = rc4 ] && echo --bt-require-crypto=true --bt-min-crypto-level=arc4) "$source" ;;
  esac
}
source_of() { if [ $2 = magnet ]; then cat $1.magnet; else echo $1.torrent; fi; }
# Padding is no file to btorrent and libtorrent, but the others keep it.
same() { diff -rq -x .pad src/film "$1/film" >/dev/null 2>&1; }
# This shell is the first process of its own process namespace, which it does not kill this way.
stop() { kill -9 -1 2>/dev/null || true; wait 2>/dev/null || true; }
failed=0

# Writes the padding files of the hybrid torrent.
pads() { mkdir -p $1/.pad; for n in $(grep -aoE '4:\.pad[0-9]+:[0-9]+' hybrid.torrent | sed 's/.*://' | sort -u); do head -c $n /dev/zero > $1/.pad/$n; done; }

# <seed> <client that downloads> <v1|hybrid|v2> <torrent|magnet> <any|rc4>
one() {
  local name="$1 to $2, $3, $4, $5"
  [[ "$name" == *"$want"* ]] || return 0
  rm -rf from to from.conf to.conf; rm -f from.log to.log; mkdir from; cp -r src/film from/
  if [ $3 = hybrid ] && [ $1 != libtorrent ] && [ $1 != btorrent ]; then pads from/film; fi
  ./harness tracker 10.7.0.1:6969 10.7.0.2:6881 >/dev/null 2>&1 &
  run $1 seed 10.7.0.2 $3.torrent from $5 > from.log 2>&1 &
  # The one that downloads learns of the seed once, so the seed has to be there first.
  for _ in $(seq 100); do ss -Hltn "src 10.7.0.2:6881" | grep -q . && break; sleep 0.1; done
  sleep 0.7
  local start=$(date +%s%N) ok=
  run $2 fetch 10.7.0.3 "$(source_of $3 $4)" to $5 > to.log 2>&1 &
  # With nobody else there, Transmission takes 75 s to ask for anything, and 140 s with a magnet link, of
  # libtorrent as of btorrent.
  for _ in $(seq 1800); do if same to; then ok=1; break; fi; sleep 0.1; done
  if [ $ok ]; then echo "ok   $name: $((($(date +%s%N) - start) / 1000000)) ms"; else
    echo "FAILED $name"; failed=1
    for l in from to; do echo "-- $l"; tail -n ${LINES_SHOWN:-8} $l.log | cut -c1-300; done
  fi
  stop
}

# All clients want the same torrent at once. btorrent has to give some of it to others.
together() {
  local name="all together, $1"
  [[ "$name" == *"$want"* ]] || return 0
  rm -rf from from.conf; mkdir from; cp -r src/film from/
  local all=(btorrent "${others[@]}") at=() i ok
  for i in "${!all[@]}"; do at+=(10.7.0.$((i + 3)):6881); done
  ./harness tracker 10.7.0.1:6969 10.7.0.2:6881 "${at[@]}" >/dev/null 2>&1 &
  run btorrent seed 10.7.0.2 $1.torrent from any > from.log 2>&1 &
  sleep 1
  local start=$(date +%s%N)
  for i in "${!all[@]}"; do
    rm -rf to$i to$i.conf to$i.log
    run ${all[$i]} fetch 10.7.0.$((i + 3)) $1.torrent to$i any > to$i.log 2>&1 &
  done
  for _ in $(seq 900); do
    ok=1; for i in "${!all[@]}"; do same to$i || ok=; done
    [ $ok ] && break; sleep 0.1
  done
  local gave=$(grep -a uploaded to0.log | tail -n 1 | cut -d' ' -f2)
  if [ $ok ] && [ "${gave:-0}" -gt 0 ]; then echo "ok   $name: $((($(date +%s%N) - start) / 1000000)) ms, of $(grep -a uploaded from.log | tail -n 1 | cut -d' ' -f2) bytes from the seed and $gave from btorrent"; else
    echo "FAILED $name"; failed=1
    for i in "${!all[@]}"; do echo "-- ${all[$i]}: $(same to$i && echo whole)"; tail -n 5 to$i.log | cut -c1-300; done
  fi
  stop
}

want=${1:-}
others=(transmission aria2); [ -n "$LIBTORRENT" ] && others=(libtorrent "${others[@]}")
for who in "${others[@]}"; do
  kinds=(v1 hybrid); [ $who = libtorrent ] && kinds+=(v2)
  for kind in "${kinds[@]}"; do for source in torrent magnet; do for enc in any rc4; do
    one $who btorrent $kind $source $enc
    one btorrent $who $kind $source $enc
  done; done; done
done
together v1
together hybrid
exit $failed
