#!/usr/bin/env bash
# btorrent as a macOS and a Windows program, from Linux. The macOS one is compiled and no more: it is never linked and
# never runs. The Windows one is linked against MinGW's libraries and runs in Wine beside a Linux one. Both have to do the
# same: make a torrent, download it over TCP and uTP, rename and move it, start again from what was saved, check it,
# and upload it to the other. A C program has to print there what it prints on libtorrent. docs/platforms.md has the runs on
# real machines, which were by hand.
#
# Needs wine and wine64, mingw-w64-x86-64-dev, gcc-mingw-w64-x86-64-win32-runtime and clang-20 with lld.
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
seeds=()
clean() { for p in ${seeds[@]+"${seeds[@]}"}; do kill "$p" 2>/dev/null || true; done; wineserver -k 2>/dev/null || true; rm -rf "$work"; }
trap clean EXIT
export BLOOD_CC=${BLOOD_CC:-clang-20} BLOOD_CPU=generic WINEDEBUG=-all WINEPREFIX=$work/wine

echo "== compiles for macOS"
# Blood checks here that nothing it calls is for another system alone.
for p in btorrent.platform_check.main btorrent.tools.simple_client.main; do
  blood build "$p" --emit ir --target aarch64-apple-darwin -o "$work/ir" >/dev/null
  echo "$p"
done

# Blood links for Microsoft's names. MinGW has the same libraries under its own.
lib=$work/lib; mkdir "$lib"
from=/usr/x86_64-w64-mingw32/lib
for l in kernel32 advapi32 iphlpapi synchronization bcrypt ws2_32 ucrt; do ln -s "$from/lib$l.a" "$lib/$l.lib"; done
ln -s "$from/libvcruntime140_app.a" "$lib/vcruntime.lib"
for l in legacy_stdio_definitions oldnames; do printf '!<arch>\n' > "$lib/$l.lib"; done
# What Microsoft's runtime has and MinGW's lacks: a check that the stack has room, and a few names.
cat > "$work/stack.s" <<'S'
.globl __chkstk
.globl ___chkstk_ms
__chkstk:
___chkstk_ms:
  push %rcx
  push %rax
  cmp $0x1000, %rax
  lea 24(%rsp), %rcx
  jb 2f
1: sub $0x1000, %rcx
  testq %rcx, (%rcx)
  sub $0x1000, %rax
  cmp $0x1000, %rax
  ja 1b
2: sub %rax, %rcx
  testq %rcx, (%rcx)
  pop %rax
  pop %rcx
  ret
S
cat > "$work/names.s" <<'S'
.section .drectve,"yn"
.ascii " /alternatename:__image_base__=__ImageBase /alternatename:_DllMainCRTStartup=DllMainCRTStartup"
.text
.globl _setjmp
_setjmp:
  xor %edx, %edx
  jmp __intrinsic_setjmpex
.data
.globl _fltused
_fltused: .long 1
.balign 8
.globl __CTOR_LIST__
__CTOR_LIST__: .quad -1, 0
.globl __DTOR_LIST__
__DTOR_LIST__: .quad -1, 0
S
for f in stack names; do "$BLOOD_CC" -c --target=x86_64-pc-windows-msvc "$work/$f.s" -o "$work/$f.o"; done
"${BLOOD_CC/clang/llvm-ar}" -M <<A
create $lib/msvcrt.lib
addlib $from/libmingw32.a
addlib $from/libmingwex.a
addmod $from/crt2.o
addmod $from/dllcrt2.o
addmod $work/stack.o
addmod $work/names.o
save
end
A

same() { # WHAT ONE OTHER
  if cmp -s "$2" "$3"; then echo "the same: $1"; else echo "NOT the same: $1"; diff "$2" "$3" | head -20; exit 1; fi
}

echo "== a C program in Wine"
(cd bindings/c && LIB=$lib blood build btorrent.c --emit cdylib --target x86_64-pc-windows-msvc -o "$work/btorrent.dll" >/dev/null)
# The compiler asks for gcc's own library, of which this program needs only the check of the stack.
for l in gcc gcc_eh; do printf '!<arch>\n' > "$work/lib$l.a"; done
"$BLOOD_CC" --target=x86_64-w64-mingw32 --sysroot=/usr/x86_64-w64-mingw32 -fuse-ld=lld -L"$work" -I bindings/c/include \
  "$work/stack.o" bindings/c/tests/calls.c "$work/btorrent.lib" -o "$work/calls.exe"
(cd "$work" && mkdir calls && cd calls && wine ../calls.exe 2>/dev/null | tr -d '\r' > ../calls.txt)
same "what it prints, on btorrent for Windows and on libtorrent" "$work/calls.txt" bindings/c/tests/calls.txt

echo "== runs on Linux and in Wine"
blood build btorrent.platform_check.main -o "$work/here" >/dev/null
LIB=$lib blood build btorrent.platform_check.main --symbols --target x86_64-pc-windows-msvc -o "$work/there.exe" > "$work/there.log" 2>&1 || { cat "$work/there.log"; exit 1; }
here() { "$work/here" "$@"; }
there() { wine "$work/there.exe" "$@"; }
cd "$work"
mkdir -p films/deep/er
head -c 9000000 /dev/urandom > films/first.bin
head -c 70000 /dev/urandom > "films/deep/er/zwölf, 十二.bin"
: > films/deep/empty
here make "$work/films" here.torrent > here.txt
there make "Z:${work//\//\\}\\films" there.torrent > there.txt
cat here.txt
same "the files in the torrent" here.txt there.txt
# Only the time it was made may differ.
for w in here there; do sed -E 's/13:creation datei[0-9]+e//' $w.torrent > $w.bare; done
same "the torrent" here.bare there.bare

here trust here.trust > here.txt
there trust there.trust > there.txt
echo "allowed false, trusted false, longer than it is false" | cmp - here.txt
echo "allowed true, trusted true, longer than it is false" | cmp - there.txt
echo "only Windows takes a file's length for written"

port=7300
ready() {
  for _ in $(seq 900); do if grep -q uploads "$1"; then return; fi; sleep 0.1; done
  echo "$1 never got ready"; cat "$1"; where_it_waits; exit 1
}
# Which functions each thread of the Windows program is in. Wine gives the addresses and the linker's list the names.
where_it_waits() {
  local id; id=$(winedbg --command "info proc" 2>/dev/null | tr -d '\r=>' | awk '/there.exe/ { print $1; exit }')
  if [ -z "$id" ]; then echo "the Windows program has ended"; return; fi
  "${BLOOD_CC/clang/llvm-pdbutil}" dump -publics "$work/there.pdb" > "$work/names.txt" 2>/dev/null || true
  timeout 60 winedbg --command "bt all" "0x$id" 2>/dev/null | tr -d '\r' | python3 -c '
import bisect, re, sys
text = open(sys.argv[1], errors="replace").read()
all = sorted((int(at), name) for name, at in re.findall(r"S_PUB32 .*?`(.*)`\n.*addr = 0001:(\d+)", text))
for line in sys.stdin:
    m = re.search(r"in there \(\+0x([0-9a-f]+)\)", line)
    # The code begins 0x1000 bytes into the program.
    i = bisect.bisect(all, (int(m[1], 16) - 0x1000, chr(0x10ffff))) - 1 if m else -1
    print("  " + re.sub(r"(_[0-9a-f]{12,}|[$]).*", "", all[i][1].replace("blood$", "")) if i >= 0 else line.rstrip()[:120])
' "$work/names.txt" | head -600 || true
}
for way in tcp utp; do
  port=$((port + 10))
  seed=127.0.0.1:$port
  # What is complete is there from the start, so it only uploads.
  mkdir -p "seed-$way" && cp -r films "seed-$way/"
  # Not through `here`: that would be a shell around the program, and killing it would leave the program on its port.
  "$work/here" get here.torrent "$work/seed-$way" "$seed" $way - 600 > seed-$way.txt &
  seeds+=($!)
  ready seed-$way.txt
  up=127.0.0.1:$((port + 1))
  there get here.torrent "there-$way" "$up" $way "$seed" 600 > there-$way.txt &
  other=$!
  here get here.torrent "here-$way" "127.0.0.1:$((port + 2))" $way "$seed" 0 > here-$way.txt
  cat here-$way.txt
  ready there-$way.txt
  same "every step over $way" here-$way.txt there-$way.txt
  for w in here there; do
    (cd "$w-$way" && find . -type f | sort | xargs -d '\n' sha256sum) > $w.files
  done
  same "the files over $way" here.files there.files
  here get here.torrent "back-$way" "127.0.0.1:$((port + 3))" $way "$up" 0 > back.txt
  same "a download from Wine over $way" here-$way.txt back.txt
  wineserver -k; wait $other || true
done
echo ok
