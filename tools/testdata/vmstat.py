#!/usr/bin/env python3
"""Writes tools/testdata/vmstat/expected.log: what libtorrent's vmstat.py makes of the samples beside it.

    python3 vmstat.py <libtorrent's tools folder>
"""
import builtins
import os
import sys

sys.path.insert(0, sys.argv[1])
import vmstat

here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vmstat")
real_open = builtins.open
samples = [line.split() for line in real_open(f"{here}/times")]
out = {}
for folder, now in samples:
    builtins.open = lambda p, *a: real_open(p.replace("/proc/1/", f"{here}/{folder}/"), *a)
    vmstat.monotonic = lambda: float(now)
    vmstat.capture_sample(1, 0.0, out)
builtins.open = real_open
keys = vmstat.print_output_to_file(out, f"{here}/expected.log")
with real_open(f"{here}/expected.log", "a") as f:
    f.write(",".join(keys) + "\n")
