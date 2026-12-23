#!/usr/bin/env bash
# Runs btorrent beside libtorrent 2.1.2: the same calls on both, and each as the other's peer. Builds
# libtorrent's Python module first, in LIBTORRENT or .blood/libtorrent-2.1.2, unless it is there already.
#   libtorrent.sh [TEXT]...   only the checks with one of these in their name
# Needs cmake, ninja-build, g++, libssl-dev, libboost-dev, libboost-python-dev and python3-dev. Everything
# runs on a network of its own that leads nowhere.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ "${1:-}" = --inside ]; then
  shift
  ip link set lo up
  for i in $(seq 9); do ip addr add 5.6.7.$i/32 dev lo; ip addr add 2a01::$i/128 dev lo nodad; done
  for a in 23.45.67.89 5.6.200.1 5.99.1.1 198.41.0.4 5.6.201.7; do ip addr add $a/32 dev lo; done
  exec python3 harness/check/beside.py "$@"
fi
there=$(realpath -m "${LIBTORRENT:-.blood/libtorrent-2.1.2}")
module=$there/build/bindings/python
if ! ls "$module"/libtorrent.*.so >/dev/null 2>&1; then
  mkdir -p "$there"
  curl -fsSL -o "$there/source.tar.gz" https://github.com/arvidn/libtorrent/releases/download/v2.1.2/libtorrent-rasterbar-2.1.2.tar.gz
  echo "3362546d9cd71b9e49ee6cac7d3f1f914ce9cdb217c86b63d5b22cbed0334dbc  $there/source.tar.gz" | sha256sum -c --quiet
  tar xzf "$there/source.tar.gz" -C "$there" --strip-components=1
  cmake -S "$there" -B "$there/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
    -DPython3_EXECUTABLE="$(command -v python3)" -Dpython-bindings=ON -Dwebtorrent=OFF >/dev/null
  cmake --build "$there/build" | tail -1
fi
export LIBTORRENT_MODULE=$module BTORRENT_MODULE=$PWD/bindings/python
[ -n "${BTORRENT_LIBRARY:-}" ] || python3 bindings/python/build.py >/dev/null
unshare -rnm bash harness/check/libtorrent.sh --inside "$@"
