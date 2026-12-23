#!/usr/bin/env bash
# Shows what the disk settings do on real file systems. Needs Linux, and a folder on a disk, which is
# the one this is started in. With btrfs-progs, sudo and a kernel that knows btrfs it also makes a
# btrfs file system in a file and looks at files that are written in place.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d -p "${1:-.}")
clean() { mountpoint -q "$work/btrfs" 2>/dev/null && sudo umount "$work/btrfs"; rm -rf "$work"; }
trap clean EXIT
blood build btorrent.disk_check.main -o "$work/check" >/dev/null
mkdir "$work/cache" "$work/cut" "$work/btrfs"
"$work/check" cache "$work/cache" || { echo FAILED; exit 1; }
(trap '' XFSZ; ulimit -f 10; exec "$work/check" cut "$work/cut") || { echo FAILED; exit 1; }
if ! command -v mkfs.btrfs >/dev/null || ! sudo modprobe btrfs 2>/dev/null; then
  [ -z "${CI:-}" ] || { echo "FAILED: no btrfs here"; exit 1; }
  echo "no btrfs here, so files written in place are not looked at"
  exit
fi
truncate -s 256M "$work/image"
mkfs.btrfs -q "$work/image"
sudo mount -o loop "$work/image" "$work/btrfs"
sudo chown "$(id -u)" "$work/btrfs"
"$work/check" place "$work/btrfs"
marks() { lsattr "$work/btrfs/$1/a" | cut -d' ' -f1; }
echo "marks: $(marks copied) as usual, $(marks in-place) with disk_disable_copy_on_write"
case "$(marks copied)" in *C*) echo FAILED; exit 1;; esac
case "$(marks in-place)" in *C*) ;; *) echo FAILED; exit 1;; esac
