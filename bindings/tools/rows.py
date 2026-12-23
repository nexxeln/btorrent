#!/usr/bin/env python3
"""Sets the state of every row in parity/rows/bindings.tsv from what the module is seen to do.

    BTORRENT_LIBRARY=<library> python3 bindings/tools/rows.py

A test of libtorrent's is verified when it is in passing.txt. A name is verified when the module answers
every question of tests/probes.py about it as libtorrent's does, or when a passing test uses it and
differ.txt does not list it. A name that differ.txt lists as a bug of libtorrent's is verified when the
test named there passes. A name that
libtorrent 2.1.2's module does not have is verified when replaced.txt names its successor and that is
verified. A name that exists here without such a proof is built.

A function of the C interface is verified when tests/calls.c calls it, whose output is compared with what
it prints on libtorrent's library.
"""

import collections
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ROWS = os.path.join(ROOT, "parity", "rows", "bindings.tsv")
TESTS = os.path.join(ROOT, "bindings", "python", "tests")
RAN = "bindings/c/python_tests.blood: libtorrent's own Python tests pass on the module"
ANSWERED = "bindings/c/python_tests.blood: the Python module answers as libtorrent's does"
PRINTED = "bindings/c/c_tests.blood: a C program prints the same as on libtorrent"
FIXED = "; %s shows it, and docs/better.md has libtorrent's bug"
WHAT = "Python name"


def lines(*command):
    out = subprocess.run([sys.executable, *command], check=True, stdout=subprocess.PIPE, cwd=ROOT).stdout
    return dict(line.split(None, 1) for line in out.decode().splitlines())


def successors():
    """Patterns and what replaces them, in the order they are tried."""
    out = []
    with open(os.path.join(HERE, "replaced.txt")) as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                old, _, new = line.partition("=")
                out.append((re.compile(re.escape(old.strip()).replace(r"\*", "(.*)") + "$"), new.strip()))
    return out


def main():
    os.environ["PYTHONPATH"] = os.path.join(ROOT, "bindings", "python")
    sys.path.insert(0, os.environ["PYTHONPATH"])
    import libtorrent as lt

    same = lines(os.path.join(TESTS, "probes.py"), "names")
    used = lines(os.path.join(TESTS, "run.py"), "--used")
    with open(os.path.join(TESTS, "passing.txt")) as f:
        passing = {line.strip() for line in f if not line.startswith("#")}
    after = successors()
    wrong = []
    with open(os.path.join(TESTS, "testdata", "differ.txt")) as f:
        differs = {line.split()[0]: line.split()[1] for line in f if line.strip() and not line.startswith("#")}

    def exists(name):
        x = lt
        for part in name.split("."):
            x = getattr(x, part, None) if x is lt or part in dir(x) else None
            if x is None:
                return False
        return True

    def proof(name):
        if not exists(name):
            return None
        if name in differs:
            return RAN if "tests." + differs[name] in passing else ""
        return ANSWERED if name in same else RAN if name in used else ""

    def shown(name):
        return FIXED % differs[name] if name in differs else ""

    def judge(name):
        """The row's state, proof and description."""
        if exists(name):
            p = proof(name)
            return ("verified", p, WHAT + shown(name)) if p else ("built", "-", WHAT)
        for old, new in after:
            m = old.match(name)
            if m:
                if not new:
                    return "missing", "-", WHAT + " libtorrent 2.1.2's module does not have; nothing took its place"
                now = new.replace("*", m.group(1) if m.groups() else "")
                if not exists(now):
                    wrong.append("%s: replaced.txt names %s, which does not exist" % (name, now))
                p = proof(now)
                what = "%s libtorrent 2.1.2's module does not have; it is now %s" % (WHAT, now)
                return ("verified", p, what + shown(now)) if p else ("built", "-", what)
        wrong.append("%s is not in the module and not in replaced.txt" % name)
        return "missing", "-", WHAT

    with open(os.path.join(ROOT, "bindings", "c", "include", "libtorrent.h")) as f:
        declared = set(re.findall(r"^(?:LIBTORRENT_C_DECL|static inline) .*?(\w+)\(", f.read(), re.M))
    with open(os.path.join(ROOT, "bindings", "c", "tests", "calls.c")) as f:
        called = set(re.findall(r"(\w+)\(", f.read()))

    count = collections.Counter()
    left = []
    with open(ROWS) as f:
        out = [f.readline()]
        for line in f:
            row = line.rstrip("\n").split("\t")
            if row[0].startswith("python.test."):
                there = row[0][len("python.test.") :] in {t[len("tests.") :] for t in passing}
                row[1], row[4] = ("verified", RAN) if there else ("missing", "-")
            elif row[0].startswith("python."):
                row[1], row[4], row[5] = judge(row[0][len("python.") :])
                if row[1] == "built":
                    left.append(row[0][len("python.") :])
            elif row[0].startswith("c."):
                name = row[0][len("c.") :]
                if name in declared:
                    row[1], row[4] = ("verified", PRINTED) if name in called else ("built", "-")
                else:
                    row[5] = "a word from a comment in the header, which has no such function"
            count[row[1]] += 1
            out.append("\t".join(row) + "\n")
    if wrong:
        sys.exit("\n".join(wrong))
    with open(ROWS, "w") as f:
        f.writelines(out)
    print(dict(count))
    print("built, without a proof: " + " ".join(left))


if __name__ == "__main__":
    main()
