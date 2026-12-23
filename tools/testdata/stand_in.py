#!/usr/bin/env python3
"""In place of the programs that libtorrent's benchmark scripts start. A link to this file has the name of
such a program. Each run adds a line to the file $STAND_IN_LOG and leaves what that program would leave.

    python3 stand_in.py <script> <libtorrent's folder, with python3.patch applied> <new folder> [argument..]

runs one of the scripts among such links, in the new folder, and prints what it did: its output, the programs
it started and the files it left. With `-` for libtorrent's folder it runs the program $OURS instead.

    python3 stand_in.py record <libtorrent's folder, with python3.patch applied> [name..]

writes tools/testdata/scripts/<name>.txt for the lines of scripts.tsv: a name, the script, the folder in scripts
to read in place of /proc, the programs that fail, and the arguments.
"""
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPTS = {"benchmark_checking": "tools", "run_benchmark": "tools", "test_filesystems": "tools", "run_benchmarks": "examples"}
# Reads another folder in place of /proc, also for the process that is measured.
SITE = """import io, builtins, os, re
real, proc = io.open, os.environ["STAND_IN_PROC"]
def open(path, *a, **k):
    name = re.sub(r"^/proc/[0-9]+/", "/proc/pid/", str(path))
    if name.startswith("/proc/"):
        path = name.replace("/proc", proc, 1) if "w" not in "".join(map(str, a)) else os.devnull
    return real(path, *a, **k)
io.open = builtins.open = open
"""
NAMES = ["b2", "blood", "perf", "sudo", "losetup", "udevadm", "mount", "umount", "chmod", "mkfs.ext4", "mkfs.btrfs", "zpool", "fallocate", "sync"]


def put(path, text):
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def after(args, *names):
    for i, a in enumerate(args):
        if a in names:
            return args[i + 1]
    return ""


def until_interrupted():
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    time.sleep(60)
    sys.exit(3)


def play(name, args):
    fails = os.environ.get("STAND_IN_FAILS", "").split(",")
    if name == "sudo":
        play(args[0], args[1:])
    elif name == "client_test":
        put(after(args, "-f"), open(f"{HERE}/scripts/events.log").read())
        if after(args, "-O"):
            put(after(args, "-O"), open(f"{HERE}/disk_latency/plain.log").read())
        if "checking_benchmark.torrent" not in args:
            until_interrupted()
        time.sleep(0.2)
    elif name == "connection_tester":
        torrent = after(args, "-t")
        if args[0] == "gen-torrent":
            put(torrent, "torrent\n")
            if after(args, "-V") in ("2", "h"):
                put(torrent + ".merkle", "trees\n")
        elif args[0] == "gen-data":
            put(f"{after(args, '-P')}/{os.path.basename(torrent)[:-8]}/data", "data\n")
        else:
            print("rate sent: 123.5 MB/s received: 45.25 MB/s", flush=True)
            time.sleep(0.4)
    elif name == "perf" and args[0] == "record":
        out = [a[9:] for a in args if a.startswith("--output=")]
        put(out[0] if out else after(args, "-o"), open(f"{HERE}/perf_call_tree/small.txt").read())
        if "perf" in fails:
            print("no access")
            sys.exit(255)
        if out:
            os.execv(args[3], args[3:])
        until_interrupted()
    elif name == "perf" and args[0] == "script":
        print(open(after(args, "-i", "--input")).read(), end="")
    elif name == "perf":
        print("profile")
    elif name == "losetup" and args[0] == "--find":
        print("/dev/loop7")
    elif name == "fallocate":
        put(args[-1], "image\n")
    if name in fails:
        sys.exit(1)


def settle(text, folder):
    text = re.sub(r"(?m)^('perf script' \+ parsing:) [0-9.]+s", r"\1 TIME", text)
    text = text.replace(os.path.realpath(folder), "@")
    text = re.sub(r"(127\.0\.0\.1:|0\.0\.0\.0:|-p )\d+(?!\S)", r"\1PORT", text)
    text = re.sub(r'(0\.0\.0\.0:)\d+"', r'\1PORT"', text)
    text = re.sub(r"  \$ (b2|blood) .*", "  $ BUILD", text)
    text = re.sub(r"runtime [\d.]+", "runtime TIME", text)
    return re.sub(r"(perf.data -p )(\d+|PORT)", r"\1PID", text)


def run(script, libtorrent, folder, args, proc="", fails=""):
    os.makedirs(f"{folder}/bin")
    for part in ("tools", "examples", "test"):
        os.makedirs(f"{folder}/{part}")
    me = os.path.realpath(__file__)
    for name in NAMES:
        os.symlink(me, f"{folder}/bin/{name}")
    for name in ("examples/client_test", "examples/connection_tester", "test/test_filesystem"):
        os.symlink(me, f"{folder}/{name}")
    where = f"{folder}/{SCRIPTS[script]}"
    before = set()
    if libtorrent == "-":
        command = [os.environ["OURS"]]
    else:
        for name in os.listdir(f"{libtorrent}/tools"):
            if name.endswith(".py"):
                os.symlink(os.path.realpath(f"{libtorrent}/tools/{name}"), f"{folder}/tools/{name}")
        # A copy, since scripts look for the other folders beside where they are.
        text = open(f"{libtorrent}/{SCRIPTS[script]}/{script}.py").read()
        target = f"{where}/{script}.py"
        if os.path.lexists(target):
            os.remove(target)
        put(target, text)
        command = [sys.executable, "-u", "-B", target]
    for root, _, files in os.walk(folder):
        before.update(os.path.join(root, f) for f in files)
    out = []
    log = f"{os.path.realpath(folder)}/log"
    env = dict(os.environ, PATH=f"{os.path.realpath(folder)}/bin:{os.environ['PATH']}", STAND_IN_LOG=log, COLUMNS="80", PYTHONDONTWRITEBYTECODE="1")
    if fails:
        env["STAND_IN_FAILS"] = fails
    if proc:
        put(f"{folder}/site/sitecustomize.py", SITE)
        before.add(f"{folder}/site/sitecustomize.py")
        env.update(STAND_IN_PROC=proc, PYTHONPATH=f"{os.path.realpath(folder)}/site")
    ran = subprocess.run(command + args, cwd=where, env=env, input="\n" * 7, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out.append(f"exit {ran.returncode}\n--- out\n{settle(ran.stdout, folder)}--- err\n{settle(ran.stderr, folder)}--- programs\n")
    out.append(settle(open(log).read() if os.path.exists(log) else "", folder))
    out.append("--- files\n")
    pictures = ["--- pictures\n"]
    for root, dirs, files in sorted(os.walk(folder)):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in sorted(files):
            path = os.path.join(root, f)
            short = os.path.relpath(path, folder)
            if path in before or short == "log" or os.path.islink(path):
                continue
            if f.endswith(".png"):
                pictures.append(f"{short}\n")
            elif f.endswith("memory_stats.log"):
                # How many lines it has depends on how fast the machine is.
                out.append(f"{short}\n")
            else:
                out.append(f"{short} {hashlib.sha1(settle(open(path, errors="replace").read(), folder).encode()).hexdigest()}\n")
    return "".join(out + sorted(pictures))


def record(libtorrent, only):
    for line in open(f"{HERE}/scripts.tsv"):
        name, script, proc, fails, *args = line.rstrip("\n").split("\t")
        if line.startswith("#") or (only and name not in only):
            continue
        with tempfile.TemporaryDirectory() as folder:
            put(f"{HERE}/scripts/{name}.txt", run(script, libtorrent, f"{folder}/run", args, f"{HERE}/scripts/{proc}", fails))


if __name__ == "__main__":
    name = os.path.basename(sys.argv[0])
    if name == "stand_in.py" and sys.argv[1] == "record":
        record(sys.argv[2], sys.argv[3:])
    elif name == "stand_in.py":
        print(run(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]), end="")
    else:
        if name not in ("b2", "blood", "sync"):
            with open(os.environ["STAND_IN_LOG"], "a") as f:
                f.write(" ".join([name] + sys.argv[1:]) + "\n")
        play(name, sys.argv[1:])
