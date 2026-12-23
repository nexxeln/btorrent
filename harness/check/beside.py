#!/usr/bin/env python3
"""Runs btorrent beside libtorrent 2.1.2 and compares, or lets the two talk to each other. See docs/harness.md.

    beside.py              runs every check
    beside.py <text>...    runs the checks with one of these in their name

libtorrent.sh starts it, on a network of its own.
"""

import concurrent.futures
import importlib
import sys
import time
import traceback

import tell

PARTS = ["trackers", "peers", "sessions", "routers", "dhts", "early", "settings", "i2p", "i2pd", "proxies", "webseeds", "encryption", "connecting"]


def main(args):
    for part in PARTS:
        importlib.import_module(part)
    chosen = [c for c in tell.CHECKS if (any(a in c[0] for a in args) if args else not c[2])]
    if not chosen:
        print("no check has such a name")
        return 1

    def run(check):
        name, function, _ = check
        start = time.monotonic()
        try:
            wrong = function() or []
        except Exception:
            wrong = traceback.format_exc().splitlines()
        return name, wrong, time.monotonic() - start

    bad = 0
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for name, wrong, took in pool.map(run, chosen):
            print("%-7s %4.1f s  %s" % ("FAILED" if wrong else "ok", took, name), flush=True)
            for line in wrong[:60]:
                print("    " + line[:600])
            bad += bool(wrong)
    for name, _, waits in tell.CHECKS:
        if waits and not args:
            print("not run          %s (waits for %s)" % (name, waits))
    print("%d of %d checks passed" % (len(chosen) - bad, len(chosen)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
