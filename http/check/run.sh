#!/usr/bin/env bash
# Checks that Fetches takes answers over TLS only from servers that prove their name, and notices
# when one is cut off. Needs python3 and openssl.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
clean() { kill $(jobs -p) 2>/dev/null || true; rm -rf "$work"; }
trap clean EXIT
blood build btorrent.http_check.main -o "$work/check" >/dev/null
root() { openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 -subj "/CN=$1" -keyout "$work/$1.key" -out "$work/$1.pem" 2>/dev/null; }
leaf() {
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$1" -keyout "$work/$1.key" -out "$work/$1.csr" 2>/dev/null
  printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' "$3" > "$work/ext"
  openssl x509 -req -in "$work/$1.csr" -CA "$work/$2.pem" -CAkey "$work/$2.key" -CAcreateserial -days 30 -extfile "$work/ext" -out "$work/$1.pem" 2>/dev/null
}
root ours; root theirs
leaf right ours "DNS:localhost,IP:127.0.0.1"; leaf wrong ours DNS:elsewhere.test; leaf stranger theirs DNS:localhost
port=24400
python3 http/check/server.py "$work" $port > "$work/log" 2>&1 &
until grep -q ready "$work/log"; do sleep 0.05; done
bad=0
expect() {
  local got; got=$("$work/check" "$work/ours.pem" "$2" || true)
  case "$got" in *"$3"*) echo "ok      $1: $got" ;; *) echo "FAILED  $1: $got, wanted $3"; bad=1 ;; esac
}
expect "right name" "https://localhost:$port/" "200, 5 bytes"
expect "right address" "https://127.0.0.1:$port/" "200, 5 bytes"
expect "another name" "https://localhost:$((port + 1))/" "certificate verify failed"
expect "another root" "https://localhost:$((port + 2))/" "certificate verify failed"
expect "cut off" "https://localhost:$((port + 3))/" "stream truncated"
expect "700 kB" "https://localhost:$((port + 4))/" "200, 700000 bytes"
exit $bad
