#!/usr/bin/env python3
"""Runs libtorrent's own Python tests on this module.

    run.py                 runs the tests named in passing.txt, and fails unless every one of them passes
    run.py <name>...       the same, for the names that start with one of these, such as alert_test
    run.py --all           runs every test, and shows what happened to it
    run.py --record        runs every test three times, and writes the ones that always pass to passing.txt
    run.py --used          shows which of the module's names the passing tests use

Tests of one class share a process and nothing else does, so a test that hangs or crashes takes only its
own class along. One test expects a peer to call from the port it listens on, which is so over uTP, and
libtorrent calls over uTP first. So its sessions get libtorrent's order where the module has a setting for it. A test that libtorrent skips is run too and counts as passed when it passes: many are
skipped for a bug of libtorrent's. BTORRENT_LIBRARY names the library to test.
"""

import collections
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PASSING = os.path.join(HERE, "passing.txt")
LIMIT = 120

# What passing.txt has and macOS or Windows can't run, and why. It is left out there, and run.py says so.
_NAME = "macOS' disk takes no file name that isn't UTF-8"
_LINUX = "it builds a network of its own with Linux's unshare"
_THEIRS = "libtorrent's own test skips itself there"
NOT_ON_MACOS = {
    "tests.alert_test.Socks5AlertTest.test_socks5_alert": _THEIRS,
    "tests.client_test.TestClient.test_download_from_web_seed": _THEIRS,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_non_unicode_bytes": _NAME,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_surrogate_bytes": _NAME,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_surrogate_str": _NAME,
    "tests.more_test.PathTest.test_download": _NAME,
    "tests.more_test.PathTest.test_torrent": _NAME,
    "tests.torrent_handle_test.MoveStorageTest.test_non_unicode_bytes": _NAME,
    "tests.torrent_handle_test.MoveStorageTest.test_non_unicode_str": _NAME,
    "tests.torrent_handle_test.MoveStorageTest.test_surrogate_bytes": _NAME,
    "tests.torrent_handle_test.MoveStorageTest.test_surrogate_str": _NAME,
    "tests.torrent_info_test.ConstructorTest.test_filename_non_unicode_str": _NAME,
    "tests.more_test.RouterTest.test_lsd_error": _LINUX,
    "tests.more_test.RouterTest.test_mappings": _LINUX,
}

_BYTES = "Windows' names are UTF-16 and have no such bytes"
_HALF = "Blood's files take no name with half of a UTF-16 pair"
_NO_LIMIT = "Windows has no limit on the size of a process's files"
NOT_ON_WINDOWS = {
    "tests.alert_test.FileErrorAlertTest.test_file_error_alert": _THEIRS,
    "tests.alert_test.FileErrorAlertTest.test_deprecated": "it is the same as test_file_error_alert, which skips itself there",
    "tests.alert_test.TorrentErrorAlertTest.test_torrent_error_alert": _THEIRS,
    "tests.client_test.TestClient.test_download_from_web_seed": _THEIRS,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_non_unicode_bytes": _BYTES,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_non_unicode_str": _BYTES,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_surrogate_bytes": _HALF,
    "tests.create_torrent_test.SetPieceHashesTest.test_path_surrogate_str": _HALF,
    "tests.more_test.AlertsTest.test_udp_error": "it finds the session's socket through /dev/fd",
    "tests.more_test.FixedTest.test_full_pipe": "Windows can't wait for a pipe as for a socket",
    "tests.more_test.FullDiskTest.test_goes_on_by_itself": _NO_LIMIT,
    "tests.more_test.FullDiskTest.test_goes_on_when_told": _NO_LIMIT,
    "tests.more_test.PathTest.test_download": _BYTES,
    "tests.more_test.PathTest.test_torrent": _BYTES,
    "tests.more_test.RouterTest.test_lsd_error": _LINUX,
    "tests.more_test.RouterTest.test_mappings": _LINUX,
    "tests.session_test.AddTorrentParamsTest.test_save_path_non_unicode_bytes": _BYTES,
    "tests.session_test.AddTorrentParamsTest.test_save_path_non_unicode_str": _BYTES,
    "tests.session_test.AlertHandlingTest.test_set_alert_fd_pipe": _THEIRS,
    "tests.torrent_handle_test.MoveStorageTest.test_non_unicode_bytes": _BYTES,
    "tests.torrent_handle_test.MoveStorageTest.test_non_unicode_str": _BYTES,
    "tests.torrent_handle_test.MoveStorageTest.test_surrogate_bytes": _HALF,
    "tests.torrent_handle_test.MoveStorageTest.test_surrogate_str": _HALF,
    "tests.torrent_info_test.ConstructorTest.test_filename_non_unicode_str": _BYTES,
}


class Told(unittest.TestResult):
    """Prints what happened to each test, as soon as it is known."""

    used = None

    def tell(self, test, what, why=""):
        if self.used is not None:
            why = " ".join(sorted(self.used))
        print("RESULT " + json.dumps([test.id(), what, why]), flush=True)

    def startTest(self, test):
        super().startTest(test)
        self.bad = None
        if self.used is not None:
            self.used.clear()

    def note(self, test, what, err):
        if self.bad is None:
            self.bad = what
            self.tell(test, what, "%s: %s" % (err[0].__name__, str(err[1]).split("\n")[0][:200]))

    def addSuccess(self, test):
        if self.bad is None:
            self.tell(test, "passed")

    def addError(self, test, err):
        self.note(test, "failed", err)

    def addFailure(self, test, err):
        self.note(test, "failed", err)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.note(test, "failed", err)

    def addSkip(self, test, reason):
        self.tell(test, "skipped", reason)

    def addExpectedFailure(self, test, err):
        self.tell(test, "failed", "it expects to fail")

    def addUnexpectedSuccess(self, test):
        self.tell(test, "passed")


def watch(used):
    """Notes every name of the module that a test asks for, as `name` or `class.name`."""
    import types

    import libtorrent

    def asked_by_test():
        return os.path.dirname(sys._getframe(2).f_code.co_filename) == HERE

    class Module(types.ModuleType):
        def __getattribute__(self, name):
            if not name.startswith("_") and asked_by_test():
                used.add(name)
            return super().__getattribute__(name)

    def watched(cls):
        plain = cls.__getattribute__

        def get(self, name):
            if not name.startswith("__") and asked_by_test():
                for c in type(self).__mro__:
                    if name in c.__dict__:
                        used.add(c.__name__ + "." + name)
                        break
            return plain(self, name)

        return get

    for x in list(vars(libtorrent).values()):
        if isinstance(x, type) and x.__module__.startswith("libtorrent") and not issubclass(x, int):
            x.__getattribute__ = watched(x)
    libtorrent.__class__ = Module


def in_order():
    """Has the sessions that a test makes call peers over uTP first, as libtorrent does."""
    import libtorrent
    from tests import lib

    given, order = lib.get_isolated_settings, {"peer_transport_order": 0}
    try:
        libtorrent.session_params(order)
    except (KeyError, TypeError):
        return
    lib.get_isolated_settings = lambda: dict(given(), **order)


def wait_for_folders():
    """Has a test's folder tried again when it can't be removed. Windows removes none with an open file, and a session
    closes those of a removed torrent a moment later. After ten seconds it fails as before."""
    plain = tempfile.TemporaryDirectory.cleanup

    def cleanup(self):
        end = time.monotonic() + 10
        while True:
            try:
                return plain(self)
            except OSError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.05)

    tempfile.TemporaryDirectory.cleanup = cleanup


def run_here(name):
    """Runs one class in this process."""
    unittest.skip = lambda reason: lambda test: test
    import warnings

    warnings.simplefilter("ignore")
    told = Told()
    if sys.platform == "win32":
        wait_for_folders()
    if name.endswith(".IncomingConnectionAlertTest"):
        in_order()
    suite = unittest.defaultTestLoader.loadTestsFromName(name)
    if os.environ.get("BTORRENT_WATCH"):
        told.used = set()
        watch(told.used)
    suite.run(told)


def classes():
    """Every test there is, by class."""
    out = collections.OrderedDict()

    def walk(s):
        for t in s:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                name, _, _ = t.id().rpartition(".")
                out.setdefault(name, []).append(t.id())

    walk(unittest.defaultTestLoader.discover(HERE, "*_test.py", os.path.dirname(HERE)))
    return out


def run_apart(name, tests):
    """Runs one class in a process of its own. Answers with what happened to each of its tests."""
    found = {t: ("lost", "the process ended before it said") for t in tests}
    command = [sys.executable, os.path.abspath(__file__), "--class", name]
    try:
        p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=LIMIT, cwd=os.path.dirname(HERE))
        out = p.stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or b""
    for line in out.decode("utf-8", "replace").splitlines():
        at = line.find("RESULT ")
        if at >= 0:
            test, what, why = json.loads(line[at + 7 :])
            found[test] = (what, why)
    return found


def main(args):
    # Behind PYTHONPATH, so that another module can be put to the same tests.
    sys.path.append(os.path.dirname(HERE))
    os.chdir(os.path.dirname(HERE))
    if args[:1] == ["--class"]:
        run_here(args[1])
        return 0
    everything = args[:1] in (["--all"], ["--record"])
    if args[:1] == ["--used"]:
        os.environ["BTORRENT_WATCH"] = "1"
    with open(PASSING) as f:
        wanted = {line.strip() for line in f if line.strip() and not line.startswith("#")}
    absent = {"darwin": NOT_ON_MACOS, "win32": NOT_ON_WINDOWS}.get(sys.platform, {})
    for t in sorted(wanted.intersection(absent)):
        print("skipped here: %s: %s" % (t, absent[t]))
    wanted.difference_update(absent)
    names = tuple("tests." + a for a in args if not a.startswith("--"))
    if names:
        wanted = {t for t in wanted if t.startswith(names)}
        if not wanted and not everything:
            print("passing.txt has no such test")
            return 1
    known = classes()
    todo = {
        c: t for c, t in known.items()
        if (everything and (not names or c.startswith(names) or any(x.startswith(names) for x in t))) or wanted.intersection(t)
    }
    missing = [] if everything else sorted(wanted.difference(*known.values()))
    found = {}
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 1) as pool:
        for r in pool.map(lambda c: run_apart(c, todo[c]), list(todo) * (3 if args[:1] == ["--record"] else 1)):
            found.update({t: x for t, x in r.items() if t not in found or x[0] != "passed"})
    if args[:1] == ["--used"]:
        used = {}
        for t in sorted(found):
            if t in wanted and found[t][0] == "passed":
                for name in found[t][1].split():
                    used.setdefault(name, t)
        for name in sorted(used):
            print(name, used[name])
        return 0
    wrong = 0
    for t in missing:
        wrong += 1
        print("gone     %s" % t)
    for t in sorted(found):
        what, why = found[t]
        if t in wanted and what != "passed":
            wrong += 1
        if what != "passed" and (everything or t in wanted):
            print("%-8s %s  %s" % (what, t, why))
    good = sum(1 for t in found if found[t][0] == "passed" and (everything or t in wanted))
    print("%d of %d passed" % (good, len(found) if everything else len(wanted)))
    if args[:1] == ["--record"]:
        if names:
            print("--record takes no names")
            return 1
        with open(PASSING, "w") as f:
            f.write("# The tests of libtorrent's that this module passes. run.py fails when one of them does not.\n")
            f.writelines(t + "\n" for t in sorted(found) if found[t][0] == "passed")
        return 0
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
