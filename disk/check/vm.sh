#!/usr/bin/env bash
# Runs run.sh in a small virtual machine, for a system whose own kernel does not know btrfs, as many cloud
# machines have. It starts Ubuntu's kernel, sees the files of this machine without being able to change them, and
# has a disk of its own. Needs qemu-system-x86, busybox-static, cpio, zstd, btrfs-progs and Ubuntu's package lists.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The kernel is fetched once.
version=$(apt-cache depends linux-image-virtual | sed -n 's/.*Depends: linux-image-\([0-9]\)/\1/p' | head -1)
kernel=${XDG_CACHE_HOME:-$HOME/.cache}/btorrent-vm/$version
if [ ! -e "$kernel/ready" ]; then
  mkdir -p "$kernel"
  (cd "$kernel" && apt-get download "linux-image-$version" "linux-modules-$version" >/dev/null && for d in *.deb; do dpkg-deb -x "$d" .; done && rm ./*.deb && touch ready)
fi

root=$work/root
mkdir -p "$root"/{bin,real,disk,modules} "$work/disk/bin" "$work/disk/disk/check"
cp /bin/busybox "$root/bin/"
modules="netfs 9pnet 9pnet_virtio 9p raid6_pq xor libcrc32c xxhash_generic btrfs"
for m in $modules; do find "$kernel/lib/modules" -name "$m.ko.zst" -exec zstd -dqf {} -o "$root/modules/$m.ko" \; ; done
cat > "$root/init" <<I
#!/bin/busybox sh
/bin/busybox --install -s /bin
mkdir -p /proc /sys && mount -t proc none /proc && mount -t sysfs none /sys
for m in $modules; do insmod /modules/\$m.ko; done
mount -t 9p -o trans=virtio,version=9p2000.L,ro real /real
mount -t proc none /real/proc && mount -t sysfs none /real/sys && mount -t devtmpfs none /real/dev && mount -t tmpfs none /real/run && mount -t tmpfs none /real/tmp
mkdir /real/tmp/disk && mount -t ext4 /real/dev/vda /real/tmp/disk
echo "vm: starts"
chroot /real /usr/bin/env -i HOME=/tmp CI=true PATH=/tmp/disk/bin:/usr/sbin:/usr/bin:/sbin:/bin bash /tmp/disk/disk/check/run.sh
echo "vm: exit \$?"
poweroff -f
I
chmod +x "$root/init"
(cd "$root" && find . | cpio -o -H newc --quiet) > "$work/initrd"

# The program is built here. In there, blood only hands it over.
blood build btorrent.disk_check.main -o "$work/disk/bin/check" >/dev/null
cp disk/check/run.sh "$work/disk/disk/check/"
printf '#!/bin/sh\ncp /tmp/disk/bin/check "$4"\n' > "$work/disk/bin/blood"
printf '#!/bin/sh\nexec "$@"\n' > "$work/disk/bin/sudo"
printf '#!/bin/sh\ngrep -qw "$1" /proc/filesystems\n' > "$work/disk/bin/modprobe"
chmod +x "$work/disk/bin"/*
/usr/sbin/mkfs.ext4 -q -d "$work/disk" "$work/image" 2G >/dev/null

timeout 600 qemu-system-x86_64 -accel kvm -accel tcg -cpu max -m 1024 -nographic -no-reboot -nic none \
  -kernel "$kernel/boot/vmlinuz-$version" -initrd "$work/initrd" -append "console=ttyS0 quiet loglevel=0 panic=-1" \
  -drive "file=$work/image,format=raw,if=virtio" \
  -virtfs local,path=/,mount_tag=real,security_model=none,readonly=on,multidevs=remap </dev/null > "$work/said" 2>&1 || true
tr -d '\r' < "$work/said" | sed -n '/vm: starts/,$p' | sed 's/.*vm: starts/in a virtual machine:/; /^vm: exit/d'
grep -q '^vm: exit 0' "$work/said" || { echo FAILED; tail -40 "$work/said"; exit 1; }
