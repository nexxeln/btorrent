"""What the checks share: their list, the addresses there are, torrents, and how two accounts are compared."""

import concurrent.futures
import difflib
import hashlib
import re

from node import Node, OURS, THEIRS

CHECKS = []

# Addresses of the loopback interface here. They look public, because both libraries treat local ones differently.
SEED, LEECH, SERVER = "5.6.7.1", "5.6.7.2", "5.6.7.9"
SEED6, LEECH6, SERVER6 = "2a01::1", "2a01::2", "2a01::9"


def check(name, waits=None):
    """Puts a function on the list. It returns the lines that say what is wrong, or nothing. A check that
    `waits` for something btorrent does not do yet runs only when its name is asked for."""

    def add(function):
        CHECKS.append((name, function, waits))
        return function

    return add


def bencode(x):
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, str):
        x = x.encode()
    if isinstance(x, bytes):
        return b"%d:%s" % (len(x), x)
    if isinstance(x, (list, tuple)):
        return b"l" + b"".join(map(bencode, x)) + b"e"
    keyed = sorted((k.encode() if isinstance(k, str) else k, v) for k, v in x.items())
    return b"d" + b"".join(bencode(k) + bencode(v) for k, v in keyed) + b"e"


def noise(size, salt=0):
    """Bytes that are the same in every run."""
    return hashlib.shake_128(b"btorrent %d" % salt).digest(size)


class Torrent:
    """A v1 torrent of made-up files: `files` are names and sizes, and one file alone has no folder."""

    def __init__(self, files=(("one", 100000),), piece=16384, name="folder", **more):
        self.files = [(n, noise(size, i)) for i, (n, size) in enumerate(files)]
        data = b"".join(b for _, b in self.files)
        self.piece, self.pieces = piece, [hashlib.sha1(data[i : i + piece]).digest() for i in range(0, len(data), piece)]
        info = {"piece length": piece, "pieces": b"".join(self.pieces)}
        if len(files) == 1:
            info.update({"name": files[0][0], "length": len(data)})
        else:
            info.update({"name": name, "files": [{"path": n.split("/"), "length": len(b)} for n, b in self.files]})
        info.update(more.pop("info", {}))
        self.data, self.hash = data, hashlib.sha1(bencode(info)).digest()
        self.bytes = bencode(dict({"info": info}, **more))


def both(function, same, *arguments, **settings):
    """Runs `function` on a node of each library and compares the two lists of lines it gives, after `same`
    replaced what may differ. Returns what is wrong."""
    told = []
    for library in (THEIRS, OURS):
        with Node(library, **settings) as node:
            told.append([same(line) for line in node.do(function, *arguments)])
    return differ(*told)


def differ(theirs, ours):
    if theirs == ours:
        return []
    lines = list(difflib.unified_diff(theirs, ours, "libtorrent", "btorrent", lineterm="", n=1))
    return lines or ["the same lines in another order"]


def beside(function, *arguments):
    """Runs `function` for each library at the same time, and compares the lines it gives."""
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        return differ(*pool.map(lambda library: function(library, *arguments), (THEIRS, OURS)))


def words(alert, *skip):
    """An alert as one line, with all its fields."""
    left = {k: v for k, v in alert.items() if k not in ("what", "category", "message", "at") + skip}
    return "%s [%d] %s %r" % (alert["what"], alert["category"], alert["message"], sorted(left.items()))


def masked(text, *rules):
    for pattern, by in rules:
        text = re.sub(pattern, by, text)
    return text
