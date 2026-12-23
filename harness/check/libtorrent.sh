#!/usr/bin/env bash
# Runs btorrent beside libtorrent 2.1.2: the same calls on both, and each as the other's peer. Builds
# libtorrent's Python module first, in LIBTORRENT or .blood/libtorrent-2.1.2, unless it is there already.
#   libtorrent.sh [TEXT]...   only the checks with one of these in their name
#   libtorrent.sh --build     builds the module and checks nothing
# Needs cmake, ninja-build, g++, libssl-dev, libboost-dev, libboost-python-dev and python3-dev. The checks with
# real I2P routers also need libboost-json, libboost-url, libboost-program-options and libminiupnpc17. Everything
# runs on a network of its own that leads nowhere.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ "${1:-}" = --inside ]; then
  shift
  ip link set lo up
  for i in $(seq 9); do ip addr add 5.6.7.$i/32 dev lo; ip addr add 2a01::$i/128 dev lo nodad; done
  for a in 23.45.67.89 5.6.200.1 5.99.1.1 198.41.0.4 5.6.201.7; do ip addr add $a/32 dev lo; done
  ip route add prohibit 7.9.9.9
  # A network with routers, which routers.py plays on a machine of their own.
  mount -t tmpfs none /run && ip netns add far && ip link add near type veth peer name near netns far
  ip addr add 7.7.7.1/24 dev near && ip link set near up && ip route add default via 7.7.7.200
  for i in {200..210}; do ip -n far addr add 7.7.7.$i/24 dev near; done
  ip -n far link set near up && ip -n far route add 239.0.0.0/8 dev near
  # Two machines behind firewalls that let nothing in but answers, with this one in the middle.
  echo 1 > /proc/sys/net/ipv4/ip_forward
  for n in 1 2; do
    ip netns add wall$n && ip link add wall$n type veth peer name out netns wall$n
    ip addr add 7.8.$n.1/24 dev wall$n && ip link set wall$n up
    ip -n wall$n link set lo up && ip -n wall$n addr add 7.8.$n.2/24 dev out && ip -n wall$n link set out up && ip -n wall$n route add default via 7.8.$n.1
    wall="ip netns exec wall$n iptables"
    $wall -A INPUT -i lo -j ACCEPT && $wall -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT && $wall -P INPUT DROP
  done
  names=$(mktemp)
  { cat /etc/hosts; echo "5.6.7.9 server.test"; } > "$names"
  mount --bind "$names" /etc/hosts && rm "$names"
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
[ "${1:-}" != --build ] || exit 0
# The router i2pd. It is only unpacked, because its package would start one that joins the public network.
if [ -z "${I2PD:-}" ]; then
  I2PD=$PWD/.blood/i2pd-3.0.0/usr/bin/i2pd
  if [ ! -e "$I2PD" ]; then
    deb=$(mktemp)
    curl -fsSL -o "$deb" https://github.com/PurpleI2P/i2pd/releases/download/3.0.0/i2pd_3.0.0-1noble1_amd64.deb
    echo "b6e19c57c08c8ad4bb99b9e7e75066c789b58c66253302c8ad85d407d1c30fe9  $deb" | sha256sum -c --quiet
    dpkg -x "$deb" .blood/i2pd-3.0.0 && rm "$deb"
  fi
fi
if "$I2PD" --version >/dev/null 2>&1; then export I2PD; else echo "i2pd does not run here, so the checks with real I2P routers are left out"; unset I2PD; fi
export LIBTORRENT_MODULE=$module BTORRENT_MODULE=$PWD/bindings/python
[ -n "${BTORRENT_LIBRARY:-}" ] || python3 bindings/python/build.py >/dev/null
unshare -rnm bash harness/check/libtorrent.sh --inside "$@"
