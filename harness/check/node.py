"""Sessions of btorrent and of libtorrent 2.1.2, each in a process of its own, driven by one program.

Both have a Python module called `libtorrent` with the same names, so the same lines drive either. A `Node`
is one such process. `node.do(function, ...)` runs a function of one of the modules in this folder there,
with the `Host` as its first argument. What is sent and what comes back is pickled, so it has to be plain values.
"""

import importlib
import os
import pickle
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OURS, THEIRS = "btorrent", "libtorrent"
QUIET = {
    "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False, "dht_bootstrap_nodes": "",
    "listen_interfaces": "127.0.0.1:0", "alert_mask": 0x7FFFFFFF, "alert_queue_size": 200000, "user_agent": "tester/1.0",
    "peer_fingerprint": "-XX1230-", "allow_multiple_connections_per_ip": True,
}


class Host:
    """What a function sent to a node works with: the module, its session, its torrents and all alerts so far."""

    def __init__(self, settings):
        import libtorrent

        self.lt, self.torrents, self.alerts = libtorrent, [], []
        self.session = libtorrent.session(dict(QUIET, **settings))

    def hear(self):
        for a in self.session.pop_alerts():
            self.alerts.append(plain(a))
        return self.alerts

    def wait(self, ready, limit=20):
        """Listens until `ready(alerts)` is true. Says whether it became so."""
        end = time.monotonic() + limit
        while True:
            if ready(self.hear()):
                return True
            if time.monotonic() > end:
                return False
            self.session.wait_for_alert(50)


def value(x):
    """Something of the module's as plain Python, or None when it has no meaning elsewhere."""
    if isinstance(x, (bool, int, float, str, bytes, type(None))):
        return x if type(x) in (bool, int, float, str, bytes, type(None)) else int(x)
    if isinstance(x, (tuple, list)):
        return [value(i) for i in x]
    if isinstance(x, dict):
        return {k: value(i) for k, i in x.items()}
    name = type(x).__name__
    if name == "error_code":
        return [x.category().name(), x.value(), x.message()]
    if name in ("sha1_hash", "sha256_hash"):
        return x.to_bytes()
    return None


def plain(a):
    """An alert: its kind, category and text, and every field that both modules can hand out."""
    out = {"what": a.what(), "category": int(a.category()), "message": a.message(), "at": time.monotonic()}
    for name in dir(type(a)):
        if name.startswith("_") or name in ("what", "category", "message", "timestamp", "category_t", "handle", "params", "msg"):
            continue
        try:
            x = getattr(a, name)
            x = value(x() if callable(x) else x)
        except (TypeError, RuntimeError, ValueError, NotImplementedError):
            continue
        if x is not None:
            out[name] = x
    return out


class Node:
    """A session of `library`, on this machine or on another one of the check's network."""

    def __init__(self, library, machine=None, **settings):
        self.library = library
        self.log = tempfile.TemporaryFile()
        path = os.environ["LIBTORRENT_MODULE" if library == THEIRS else "BTORRENT_MODULE"]
        self.process = subprocess.Popen(
            (["nsenter", "--net=/run/netns/" + machine] if machine else []) + [sys.executable, os.path.join(HERE, "node.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.log, env=dict(os.environ, PYTHONPATH=path),
        )
        self._ask(settings)

    def _ask(self, x):
        send(self.process.stdin, x)
        answer = receive(self.process.stdout)
        if answer is None:
            self.log.seek(0)
            raise RuntimeError("%s ended: %s" % (self.library, self.log.read().decode("utf-8", "replace")[-2000:]))
        good, x = answer
        if not good:
            raise RuntimeError("%s: %s" % (self.library, x))
        return x

    def do(self, function, *arguments, **named):
        return self._ask((function.__module__, function.__name__, arguments, named))

    def close(self):
        self.process.kill()
        self.process.wait()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def send(f, x):
    b = pickle.dumps(x)
    f.write(struct.pack("<Q", len(b)) + b)
    f.flush()


def receive(f):
    head = f.read(8)
    return pickle.loads(f.read(struct.unpack("<Q", head)[0])) if len(head) == 8 else None


def main():
    # What the libraries print must not get between the answers.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    host = None
    while True:
        x = receive(sys.stdin.buffer)
        if x is None:
            os._exit(0)
        try:
            if host is None:
                host = Host(x)
                answer = None
            else:
                module, name, arguments, named = x
                answer = getattr(importlib.import_module(module), name)(host, *arguments, **named)
            send(out, (True, answer))
        except Exception as e:
            import traceback

            traceback.print_exc()
            send(out, (False, "%s: %s at %s" % (type(e).__name__, e, traceback.extract_tb(e.__traceback__)[-1])))


if __name__ == "__main__":
    main()
