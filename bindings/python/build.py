#!/usr/bin/env python3
"""Builds the library this module runs on, with the `blood` on the path.

    build.py           puts it into the module, which then works from this folder
    build.py <path>    puts it there; BTORRENT_LIBRARY tells the module where to look

Builds wait for one another, because Blood gives up on one when another starts.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SUFFIX = {"darwin": ".dylib", "win32": ".dll"}.get(sys.platform, ".so")


def main(args):
    out = os.path.abspath(args[0]) if args else os.path.join(HERE, "libtorrent", "libbtorrent" + SUFFIX)
    os.makedirs(os.path.join(ROOT, ".blood"), exist_ok=True)
    with open(os.path.join(ROOT, ".blood", "library.lock"), "w") as lock:
        if sys.platform != "win32":
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        return subprocess.call(["blood", "build", "btorrent.c", "--emit", "cdylib", "-o", out], cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
