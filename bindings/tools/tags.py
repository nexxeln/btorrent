#!/usr/bin/env python3
"""Writes bindings/c/tags.blood: the setting that each tag of include/libtorrent_settings.h stands for."""

import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
C = os.path.join(os.path.dirname(HERE), "c")
# The old name libtorrent still has a tag for.
RENAMED = {"peer_tos": "peer_dscp"}


def main():
    groups = []
    with open(os.path.join(C, "include", "libtorrent_settings.h")) as f:
        for name, base in re.findall(r"^\tSET_(\w+)(?: = (0x\w+))?,", f.read(), re.M):
            if base:
                groups.append((int(base, 16), []))
            name = name.lower()
            groups[-1][1].append(RENAMED.get(name, name))
    out = ["/// Written by `bindings/tools/tags.py`. Do not edit.", "namespace btorrent.c", ""]
    out.append("/// The setting a tag of `include/libtorrent_settings.h` stands for.")
    out.append("fn setting_name(tag: i32) -> Option<str> {")
    out.append("    match tag {")
    for base, names in groups:
        for i, name in enumerate(names):
            out.append('        0x%x => .Some("%s"),' % (base + i, name))
    out += ["        _ => .None,", "    }", "}", ""]
    with open(os.path.join(C, "tags.blood"), "w") as f:
        f.write("\n".join(out))


if __name__ == "__main__":
    main()
