"""Asks a libtorrent module many questions and writes down the answers, one per line of JSON.

    probes.py record    with libtorrent's own module on the path, writes testdata/answers.jsonl.gz
    probes.py check     with ours, compares. Fails when an answer differs and testdata/differ.txt does
                        not list its question's name.
    probes.py names     prints the names whose every answer is the same

Every question names what it asks about, so the answers say which names behave the same.
"""

import datetime
import difflib
import errno
import gzip
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time
import warnings

import libtorrent as lt

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata")
OUT = []
HIDE = {}


def plain(x, depth=0):
    """A value as JSON, the same for the same value in both modules."""
    if x is None or isinstance(x, bool):
        return x
    if type(x) is int or type(x) is float:
        return x
    if isinstance(x, int):
        return repr(x)
    if isinstance(x, str):
        for k, v in HIDE.items():
            x = x.replace(k, v)
        return x
    if isinstance(x, (bytes, bytearray)):
        return type(x).__name__ + ":" + bytes(x).hex()
    if isinstance(x, (list, tuple)):
        return [type(x).__name__] + [plain(y, depth) for y in x]
    if isinstance(x, dict):
        return {"dict": [[plain(k, depth), plain(v, depth)] for k, v in x.items()]}
    if isinstance(x, datetime.timedelta):
        return "timedelta:%r" % x.total_seconds()
    if isinstance(x, datetime.datetime):
        return "datetime"
    if isinstance(x, (lt.sha1_hash, lt.sha256_hash)):
        return type(x).__name__ + ":" + str(x)
    if isinstance(x, lt.torrent_handle):
        return "torrent_handle:" + str(x.is_valid())
    if isinstance(x, lt.error_code):
        return ["error_code", x.value(), x.category().name(), x.message()]
    if isinstance(x, lt.error_category):
        return "error_category:" + x.name()
    if isinstance(x, type):
        return "class:" + x.__name__
    if hasattr(x, "__next__"):
        return ["iterator"] + [plain(y, depth) for y in x]
    name = type(x).__name__
    if depth > 2:
        return name
    out = {}
    for n in sorted(k for k in dir(type(x)) if not k.startswith("_")):
        if isinstance(getattr(type(x), n), (property,)) or type(getattr(type(x), n)).__name__ == "property":
            try:
                out[n] = plain(getattr(x, n), depth + 1)
                if n in ("have_pieces", "verified_pieces"):
                    out[n] = out[n][:1] + [i for i, y in enumerate(out[n][1:]) if y]
                if n == "unfinished_pieces":
                    out[n] = {k: [i for i, y in enumerate(v) if y] for k, v in getattr(x, n).items()}
            except Exception as e:
                out[n] = failure(e)
    return {name: out}


def failure(e):
    kind = type(e).__name__
    # Boost has a TypeError of its own, whose text shows the C++ signature.
    if isinstance(e, TypeError):
        return {"raises": "TypeError"}
    # Python names a property in this message only when the class was written in Python.
    text = re.sub(r"property '[^']*' of", "property of", str(e))
    for k, v in HIDE.items():
        text = text.replace(k, v)
    return {"raises": kind, "says": text}


# What our module warns of and libtorrent's leaves out, though it calls the name outdated. libtorrent's own
# tests want these warnings.
FORGOTTEN = {
    x + " is deprecated"
    for x in (
        "alert.category_t.stats_notification", "http_seeds", "info_hash", "merkle_tree", "name as bytes", "trackerid as bytes", "stats_alert",
        "save_state()", "load_state()", "get_dht_settings()", "set_dht_settings()", "set_alert_notify()", "socket_type_t.udp",
        "session_flags_t.add_default_plugins", "save_state_flags_t.save_dht_settings",
        *("stats_channel.%s_%s" % (way, what) for way in ("upload", "download") for what in ("payload", "protocol", "ip_protocol")),
    )
}


def first_difference(a, b, at=""):
    """Where two answers part, and what each has there."""
    if type(a) is type(b) and isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return first_difference(x, y, "%s[%d]" % (at, i))
        return at, "%d items" % len(a), "%d items" % len(b)
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                return first_difference(a.get(k), b.get(k), at + "." + k)
    return at, a, b


def shown(x):
    return re.sub(r" at 0x[0-9a-f]+|<function.*?>", "", repr(x))[:80]


def note(about, do, question=""):
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        try:
            answer = plain(do())
        except Exception as e:
            answer = failure(e)
    said = sorted({str(w.message) for w in seen if issubclass(w.category, DeprecationWarning)})
    for k, v in HIDE.items():
        question = question.replace(k, v)
    OUT.append([about, question, answer] + ([said] if said else []))


def ask(x, name, *a, **k):
    """Calls or reads one member of an object."""
    owner = next((c for c in type(x).__mro__ if name in vars(c)), type(x)).__name__

    def do():
        m = getattr(x, name)
        return m(*a, **k) if callable(m) else m

    note(owner + "." + name, do, ", ".join([shown(y) for y in a] + ["%s=%s" % (n, shown(v)) for n, v in k.items()]))


def put(x, name, value):
    def do():
        setattr(x, name, value)
        return getattr(x, name)

    note(type(x).__name__ + "." + name, do, "= " + shown(value))


def call(name, *a, **k):
    note(name, lambda: getattr(lt, name)(*a, **k), ", ".join(map(shown, a)))


def make(name, *a, **k):
    """A new object, or None when it cannot be made."""
    note(name + ".__init__", lambda: type(getattr(lt, name)(*a, **k)), ", ".join(map(shown, a)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return getattr(lt, name)(*a, **k)
        except Exception:
            return None


def properties(cls):
    return [n for n in sorted(dir(cls)) if not n.startswith("_") and type(getattr(cls, n)).__name__ == "property"]


ODD = [None, True, -1, 0, 1, 1 << 31, 1 << 63, 1 << 70, 1.5, "", "text", b"bytes", bytearray(b"ba"), [], [1], ["a"], [b"a"], (), (1, 2), ("127.0.0.1", 80), {}, {1: "a"}, object()]


# Names


def names():
    for n in sorted(k for k in dir(lt) if not k.startswith("_") or k == "__version__"):
        x = getattr(lt, n)
        if isinstance(x, type):
            note(n, lambda: [x.__name__, x.__module__, [b.__name__ for b in x.__bases__ if b.__name__ not in ("instance", "object", "enum", "int")]])
            for m in sorted(k for k in dir(x) if not k.startswith("_")):
                v = getattr(x, m)
                if isinstance(v, int):
                    note(n + "." + m, lambda: [int(v), str(v), repr(v)])
                elif m in ("names", "values") and isinstance(v, dict):
                    note(n + "." + m, lambda: v)
                elif isinstance(v, type):
                    note(n + "." + m, lambda: v)
                    for k in sorted(k for k in dir(v) if not k.startswith("_")):
                        if isinstance(getattr(v, k), int):
                            note(n + "." + m + "." + k, lambda: int(getattr(v, k)))
        elif not callable(x):
            note(n, lambda: x)
    e = lt.socket_type_t
    for v in (0, 1, 3, 99, -1, "x"):
        note("socket_type_t", lambda: [repr(e(v)), str(e(v)), e(v) == v, hash(e(v)) == hash(v)])
    note("operation_name", lambda: [lt.operation_name(lt.operation_t(i)) for i in range(45)])


# Hashes, errors, bencoding


def hashes():
    a, b = b"abcdefghij0123456789", bytes(range(236, 256))
    for name, size in (("sha1_hash", 20), ("sha256_hash", 32), ("peer_id", 20)):
        for given in ((), (a,), (a + a,), (a.decode() + "x" * 12,), ("\xff" * size,), (b"short",), (5,), (a, a), (bytearray(a + a),), (None,)):
            make(name, *given)
        cls = getattr(lt, name)
        for d in (cls(), cls((b + b)[:size]), cls((a + a)[:size])):
            for m in ("to_string", "to_bytes", "is_all_zeros", "__str__", "__hash__"):
                ask(d, m)
            for other in (cls(), cls((a + a)[:size]), 5, None):
                for m in ("__eq__", "__ne__", "__lt__"):
                    ask(d, m, other)
            note(name + ".__hash__", lambda: hash(d))
            ask(d, "clear")
            ask(d, "is_all_zeros")
    one, two = lt.sha1_hash(a), lt.sha256_hash(a + b[:12])
    for given in ((), (one,), (two,), (one, two), (two, one), (None,), (a,)):
        h = make("info_hash_t", *given)
        if h is None:
            continue
        for m in ("v1", "v2", "has_v1", "has_v2", "get_best", "__hash__"):
            ask(h, m)
        for v in (lt.protocol_version.V1, lt.protocol_version.V2, 0, "V1"):
            ask(h, "has", v)
            ask(h, "get", v)
        for other in (lt.info_hash_t(one), lt.info_hash_t(two), 5):
            for m in ("__eq__", "__ne__", "__lt__"):
                ask(h, m, other)
        put(h, "v1", lt.sha1_hash())


def errors():
    kinds = ("generic", "system", "libtorrent", "upnp", "http", "socks", "bdecode", "i2p")
    for k in kinds:
        call(k + "_category")
        c = getattr(lt, k + "_category")()
        ask(c, "name")
        for i in list(range(-1, 215)) + [401, 402, 501, 714, 715, 716, 718, 725, 726, 727, 728, 729, 732, 9999]:
            ask(c, "message", i)
        ask(c, "message", "x")
        ask(c, "message", 1 << 40)
        for o in kinds:
            other = getattr(lt, o + "_category")()
            ask(c, "__eq__", other)
            ask(c, "__ne__", other)
    make("error_category")
    e = make("error_code")
    for m in ("value", "message", "category", "clear", "__getinitargs__", "__getstate__"):
        ask(e, m)
    ask(e, "assign", 2, lt.generic_category())
    for m in ("value", "message", "category", "__getstate__"):
        ask(e, m)
    for bad in ((2,), (2, 2), ("x", lt.system_category()), (1 << 40, lt.system_category())):
        ask(e, "assign", *bad)
    ask(e, "clear")
    ask(e, "message")
    make("error_code", 5, lt.libtorrent_category())
    make("error_code", 5)
    for state in ((7, "libtorrent"), (7, "http error"), (7, "UPnP error"), (7, "bdecode error"), (7, "asio.misc"), (1, 2, 3)):
        note("error_code.__setstate__", lambda: (e.__setstate__(state), e.message(), e.category().name()))
    import pickle

    note("error_code.__reduce__", lambda: pickle.loads(pickle.dumps(e)))


def coding():
    for x in ODD[:-1] + [
        {"b": 1, "a": [b"x", {"z": 0, b"y": -5}]}, {b"k": None}, {"é": "é"}, {"a": 1, b"a": 2}, [1.5], (1, -1, 300), (b"a",), -(1 << 63), {(1, 2): 3}, [[], {}],
    ]:
        call("bencode", x)
    call("bencode", object())
    for b in (
        b"", b"i5e", b"i-5e", b"i05e", b"i-0e", b"ie", b"i5", b"5:hello", b"5:hell", b"-1:", b"le", b"l", b"li1ei2ee", b"de", b"d1:ai1ee", b"d1:bi1e1:ai2ee",
        b"d1:ai1e1:ai2ee", b"di1ei2ee", b"i99999999999999999999e", b"i9223372036854775807e", b"i-9223372036854775808e", b"i5ejunk", b"x", b"d1:a", b"l" * 200 + b"e" * 200,
        "i5e", bytearray(b"i5e"), None,
    ):
        call("bdecode", b)


# Files


def files():
    fs = make("file_storage")

    def look(fs):
        for m in ("is_valid", "num_files", "name", "total_size", "size_on_disk", "num_pieces", "piece_length", "v2"):
            ask(fs, m)
        for i in (-1, 0, 1, 2, 3, 99, "x"):
            for m in ("file_path", "file_name", "file_size", "file_offset", "file_flags", "file_absolute_path", "symlink", "hash", "root", "piece_size"):
                if m != "root" or i == "x" or 0 <= i < fs.num_files():
                    ask(fs, m, i)

    look(fs)
    for a, k in (
        (("dir/a.txt", 100), {}), (("dir/sub/b.txt", 40000, 1, 77), {}), (("dir/link", 0, 8, 5, "sub/b.txt"), {}), (("", 5), {}), (("dir/d", 0), {}),
        ((b"dir/e", 7), {}), (("/abs/f", 9), {}), (("dir/g", "5"), {}), (("dir/h",), {}), ((5, 5), {}), (("other/i", 11), {"flags": 4, "mtime": 9}), (("dir/k", 1 << 50), {}),
    ):
        if a[1:] and a[1] == 1 << 50:
            continue
        ask(fs, "add_file", *a, **k)
    fs.set_piece_length(16384)
    fs.set_num_pieces(3)
    look(fs)
    for i in range(fs.num_files()):
        for m in ("file_path", "file_name", "file_size", "file_offset", "file_flags", "file_absolute_path", "symlink", "piece_index_at_file"):
            ask(fs, m, i)
        ask(fs, "file_path", i, "/save")
        ask(fs, "file_path", i, "save/")
    for i in (0, 1, 99, 100, 101, 16383, 16384, 40099, 40100, 40110, 40126):
        ask(fs, "file_index_at_offset", i)
    for i in (0, 1, 2):
        ask(fs, "file_index_at_piece", i)
        ask(fs, "last_file_index_at_piece", i)
    ask(fs, "file_index_for_root", lt.sha256_hash())
    ask(fs, "file_index_for_root", lt.sha256_hash(b"a" * 32))
    ask(fs, "rename_file", 0, "dir/new")
    ask(fs, "file_path", 0)
    ask(fs, "rename_file", 1, "elsewhere")
    ask(fs, "file_path", 1)
    ask(fs, "set_name", "top")
    ask(fs, "name")
    ask(fs, "file_path", 0)
    ask(fs, "set_name", b"bytes")
    ask(fs, "set_piece_length", "x")
    ask(fs, "set_num_pieces", 1 << 40)
    one = lt.file_storage()
    one.add_file("single.bin", 50000, 4)
    look(one)
    one.set_piece_length(16384)
    one.set_num_pieces(4)
    look(one)
    r = make("renamed_files")
    layout = lt.file_storage()
    for i in range(3):
        layout.add_file("t/f%d" % i, 10)
    for a in ((layout, 1, "t/x"), (layout, 0, "/abs/y"), (layout, 2, "bare"), (layout, 9, "z"), (layout, 0, 5)):
        ask(r, "rename_file", *a)
    n = lt.filenames(layout, r)
    make("filenames", layout, r)
    make("filenames", 1, 2)
    for i in (0, 1, 2):
        for m in ("file_path", "file_name", "file_absolute_path"):
            ask(r, m, layout, i)
            ask(n, m, i)
        ask(r, "file_path", layout, i, "/save")
        ask(n, "file_path", i, "/save")
        for m in ("file_flags", "file_size", "file_offset", "symlink", "root"):
            ask(n, m, i)
    for m in ("num_files", "num_pieces", "piece_length"):
        ask(n, m)
    ask(r, "export_filenames", layout)
    ask(r, "import_filenames", layout, {0: "t/p", 7: "t/q", 1: b"t/r"})
    ask(r, "export_filenames", layout)
    ask(r, "import_filenames", layout, [])
    for cls in ("file_slice", "peer_request", "stats_metric", "open_file_state"):
        x = make(cls)
        for p in properties(getattr(lt, cls)):
            if p in ("last_use", "open_mode"):
                continue
            ask(x, p)
            put(x, p, 5)
    note("peer_request.__eq__", lambda: lt.peer_request() == lt.peer_request())


# Torrents


def hash_of(i):
    return hashlib.sha1(b"%d" % i).digest()


def infos():
    base = {b"info": {b"name": b"t", b"piece length": 16384, b"pieces": hash_of(1) + hash_of(2) + hash_of(3), b"length": 40000}}
    many = {
        b"info": {
            b"name": b"many", b"piece length": 16384, b"pieces": hash_of(1) + hash_of(2) + hash_of(3), b"private": 1, b"source": b"src", b"ssl-cert": b"cert",
            b"collections": [b"one", b"two"], b"similar": [hash_of(8), hash_of(9)],
            b"files": [
                {b"length": 100, b"path": [b"a.txt"], b"mtime": 9, b"attr": b"x"}, {b"length": 16284, b"path": [b".pad", b"16284"], b"attr": b"p"},
                {b"length": 20000, b"path": [b"d", b"b.txt"], b"attr": b"h"}, {b"length": 0, b"path": [b"l"]},
            ],
        },
        b"announce": b"http://a/announce", b"announce-list": [[b"http://b/announce", b"http://c/announce"], [b"udp://d:80"]], b"comment": b"words", b"created by": b"me",
        b"creation date": 1234567, b"nodes": [[b"router", 6881], [b"1.2.3.4", 5]], b"url-list": [b"http://seed/", b"http://seed2/x"], b"httpseeds": [b"http://h/"],
        b"collections": [b"three"], b"similar": [hash_of(7)],
    }
    maker = lt.create_torrent([lt.create_file_entry("v2/a", 40000), lt.create_file_entry("v2/b", 5)], 16384, lt.create_torrent.v2_only)
    maker.set_creation_date(5)
    return base, many


def torrents(folder):
    base, many = infos()
    for given in (
        (), (5,), (b"",), (b"junk",), ({},), ({b"info": {}},), ({b"info": 5},), (lt.sha1_hash(b"a" * 20),), (lt.sha256_hash(b"b" * 32),), (lt.info_hash_t(lt.sha1_hash(b"a" * 20)),),
        (base, {}), (base, {"max_pieces": 1}), (lt.bencode(base), {"max_buffer_size": 10}), (lt.bencode(base), {"max_decode_depth": 1}), (lt.bencode(base), {"max_decode_tokens": 2}),
        (base, {"nonsense": 1}), (base, 5), ("/nope",), (folder,), (None,),
    ):
        make("torrent_info", *given)
    for field, value in (
        (b"name", None), (b"name", 5), (b"name", b""), (b"name", b"a/../b"), (b"name", b"\xff\xfe"), (b"piece length", 0), (b"piece length", -1), (b"piece length", 1 << 40),
        (b"pieces", b""), (b"pieces", b"x" * 19), (b"pieces", None), (b"length", -1), (b"length", None), (b"length", 5), (b"files", []), (b"files", [{b"length": 1}]),
        (b"files", [{b"length": 40000, b"path": [b"..", b"up"]}]), (b"files", [{b"length": 40000, b"path": []}]), (b"meta version", 3), (b"file tree", {}),
    ):
        info = dict(base[b"info"])
        if value is None:
            del info[field]
        else:
            info[field] = value
        if field == b"files":
            del info[b"length"]

        def read():
            ti = lt.torrent_info({b"info": info})
            return [ti.name(), ti.num_files(), ti.layout().file_path(0), ti.piece_length(), ti.num_pieces(), str(ti.info_hash())]

        note("torrent_info.__init__", read)
    path = os.path.join(folder, "many.torrent")
    with open(path, "wb") as f:
        f.write(lt.bencode(many))
    for d in (base, many, path, lt.sha1_hash(b"a" * 20)):
        ti = lt.torrent_info(d)
        for m in (
            "name", "comment", "creator", "creation_date", "total_size", "size_on_disk", "piece_length", "num_pieces", "num_files", "info_hash", "info_hashes", "similar_torrents",
            "collections", "ssl_cert", "is_valid", "priv", "is_i2p", "is_merkle_torrent", "metadata", "metadata_size", "info_section", "nodes", "web_seeds", "merkle_tree", "trackers",
        ):
            if m == "trackers":
                note("torrent_info.trackers", lambda: [[t.url, t.tier, t.source, t.verified, t.fail_limit, t.trackerid] for t in ti.trackers()])
            elif m not in ("nodes",) or d is not None:
                ask(ti, m)
        for i in (-1, 0, 1, 2, 3, 50):
            ask(ti, "piece_size", i) if 0 <= i < ti.num_pieces() else None
            ask(ti, "hash_for_piece", i)
        if ti.num_files():
            for a in ((0, 0, 100), (0, 50, 30000), (1, 0, 16384), (2, 0, 16384), (2, 7000, 9000)):
                ask(ti, "map_block", *a)
            for i in range(ti.num_files()):
                for a in ((0, 10), (5, 40000)):
                    ask(ti, "map_file", i, *a)
        for m in ("files", "orig_files", "layout"):
            note("torrent_info." + m, lambda: [getattr(ti, m)().file_path(i) for i in range(getattr(ti, m)().num_files())])
        ask(ti, "add_tracker", "http://new/", 1)
        ask(ti, "add_tracker", "http://new/", 0)
        ask(ti, "add_tracker", "http://first/", 0, lt.tracker_source.source_tex)
        ask(ti, "add_tracker", b"http://bytes/")
        ask(ti, "add_tracker", "http://x/", 1, 2)
        note("torrent_info.trackers", lambda: [[t.url, t.tier, t.source] for t in ti.trackers()])
        ask(ti, "add_url_seed", "http://w/")
        ask(ti, "add_url_seed", "http://w/", "auth", [("a", "b")])
        ask(ti, "add_http_seed", "http://w/")
        ask(ti, "web_seeds")
        ask(ti, "set_web_seeds", [{"url": "http://z/", "auth": "q"}])
        ask(ti, "web_seeds")
        ask(ti, "set_web_seeds", [{"url": "http://z/"}])
        ask(ti, "add_node", "host", 5)
        ask(ti, "nodes")
        ask(ti, "set_merkle_tree", [b"short"])
        if ti.num_files():
            ask(ti, "rename_file", 0, "renamed/x")
            note("torrent_info.rename_file", lambda: [ti.files().file_path(0), ti.orig_files().file_path(0), ti.name()])
            other = lt.file_storage()
            other.add_file("one/way", ti.total_size())
            ask(ti, "remap_files", other)
            note("torrent_info.remap_files", lambda: [ti.files().file_path(0), ti.files().num_files(), ti.num_files(), ti.name()])
        copy = lt.torrent_info(ti)
        note("torrent_info.__init__", lambda: [copy.name(), copy.num_files(), [t.url for t in copy.trackers()], copy.web_seeds(), copy.nodes()])
    for b in (lt.bencode(base), lt.bencode(many), b"", b"junk"):
        for limits in ((), ({"max_pieces": 2},)):
            call("load_torrent_buffer", b, *limits)
    call("load_torrent_file", path)
    call("load_torrent_file", path, {"max_buffer_size": 5})
    call("load_torrent_file", "/nope")
    call("load_torrent_file", b"/nope")
    call("load_torrent_parsed", 5)


def params():
    p = make("add_torrent_params")
    fields = [n for n in properties(lt.add_torrent_params) if n not in ("info_hash", "info_hashes", "ti")]
    for n in fields:
        ask(p, n)
        for x in ODD:
            q = lt.add_torrent_params()
            put(q, n, x)
    for n in ("info_hash", "info_hashes", "ti"):
        ask(p, n)
        for x in (None, 5, b"a" * 20, lt.sha1_hash(b"a" * 20), lt.info_hash_t(lt.sha1_hash(b"a" * 20))):
            q = lt.add_torrent_params()
            put(q, n, x)
    put(p, "unknown_name", 5)
    base, many = infos()

    def full():
        a = lt.load_torrent_buffer(lt.bencode(many))
        a.save_path = "/save"
        a.name = "shown"
        a.trackers = ["http://1/", "http://2/", "http://3/"]
        a.tracker_tiers = [0, 2]
        a.trackerid = "id"
        a.url_seeds = ["http://s/"]
        a.http_seeds = ["http://h/"]
        a.dht_nodes = [("node", 9)]
        a.peers = [("1.2.3.4", 5), ("::1", 6)]
        a.banned_peers = [("9.9.9.9", 9)]
        a.file_priorities = [0, 1, 7, 4]
        a.piece_priorities = [1, 0, 7]
        a.renamed_files = {0: "x/y", 2: "z"}
        a.have_pieces = [True, False, True]
        a.verified_pieces = [False, True]
        a.unfinished_pieces = {1: [True]}
        a.max_uploads = 5
        a.max_connections = 6
        a.upload_limit = 7
        a.download_limit = 8
        a.total_uploaded = 9
        a.total_downloaded = 10
        a.active_time = 11
        a.finished_time = 12
        a.seeding_time = 13
        a.added_time = 14
        a.completed_time = 15
        a.last_seen_complete = 16
        a.last_download = 17
        a.last_upload = 18
        a.num_complete = 19
        a.num_incomplete = 20
        a.num_downloaded = 21
        a.storage_mode = lt.storage_mode_t.storage_mode_allocate
        a.part_file_dir = "parts"
        a.root_certificate = "root"
        a.comment = "c"
        a.created_by = "b"
        a.creation_date = 22
        return a

    simple = lt.add_torrent_params()
    simple.info_hashes = lt.info_hash_t(lt.sha1_hash(b"a" * 20))
    plain_one = lt.load_torrent_buffer(lt.bencode(base))
    for a in (lt.add_torrent_params(), simple, plain_one, full()):
        call("write_resume_data", a)
        call("write_resume_data_buf", a)
        note("read_resume_data", lambda: lt.read_resume_data(lt.write_resume_data_buf(a)))
        call("write_torrent_file", a)
        call("write_torrent_file_buf", a)
        for f in (0, 1, 2, 4, 7):
            call("write_torrent_file", a, f)
        call("make_magnet_uri", a)
    for f in range(26):
        a = lt.add_torrent_params()
        a.info_hashes = simple.info_hashes
        a.flags = 1 << f
        note("read_resume_data", lambda: lt.read_resume_data(lt.write_resume_data_buf(a)).flags)
    for b in (b"", b"junk", b"de", b"d11:file-format3:abce", b"i5e", 5, "de"):
        call("read_resume_data", b)
    call("read_resume_data", lt.write_resume_data_buf(simple), {"max_pieces": 1})
    call("make_magnet_uri", lt.torrent_info(many))
    call("make_magnet_uri", lt.torrent_info(base))
    call("make_magnet_uri", 5)
    call("make_magnet_uri", lt.torrent_handle())
    v1, v2 = "61" * 20, "1220" + "62" * 32
    for m in (
        "magnet:?xt=urn:btih:" + v1, "magnet:?xt=urn:btmh:" + v2, "magnet:?xt=urn:btih:%s&xt=urn:btmh:%s" % (v1, v2), "magnet:?xt=urn:btih:MFRGGZDFMZTWQ2LKMFRGGZDFMZTWQ2LK",
        "magnet:?xt=urn:btih:%s&dn=a+b%%20c&tr=http://t/&tr.1=http://u/&ws=http://w/&so=0-2,4,9&x.pe=1.2.3.4:5&x.pe=[::1]:6&x.pe=host:7&dht=n:8&dht=bad" % v1,
        "magnet:?", "magnet:", "", "http://x", "magnet:?xt=urn:btih:zz", "magnet:?dn=x", b"magnet:?xt=urn:btih:" + v1.encode(), 5, "magnet:?xt=urn:btih:%s&dn=%%ff" % v1,
        "magnet:?xt=urn:btih:%s&so=5-2,-1,x" % v1,
    ):
        call("parse_magnet_uri", m)
        call("parse_magnet_uri_dict", m)
    a = make("announce_entry", "http://t/")
    make("announce_entry", 5)
    make("announce_entry")
    for n in properties(lt.announce_entry):
        ask(a, n)
        for x in (5, 256, -1, "text", b"b", None):
            put(a, n, x)
    ask(a, "trim")
    ask(a, "reset")


def making(folder):
    data = os.path.join(folder, "data")
    os.makedirs(os.path.join(data, "sub", ".hid"))
    for name, size in (("a.bin", 20000), ("sub/b.bin", 40000), ("sub/.hid/c", 5), (".dot", 1), ("empty", 0)):
        with open(os.path.join(data, name), "wb") as f:
            f.write(hash_of(size) * (size // 20) + b"z" * (size % 20))
        os.utime(os.path.join(data, name), (1000, 2000))
    os.chmod(os.path.join(data, "a.bin"), 0o755)
    os.symlink("a.bin", os.path.join(data, "link"))
    os.utime(os.path.join(data, "link"), (1000, 2000), follow_symlinks=False)
    show = lambda l: sorted([f.filename, f.size, 0 if os.path.islink(os.path.join(folder, f.filename)) else f.mtime, f.symlink] for f in l)
    for a in ((), (0,), (lt.create_torrent.symlinks,), (lambda p: "sub" not in p,), (lambda p: ".dot" not in p, lt.create_torrent.symlinks)):
        note("list_files", lambda: show(lt.list_files(data, *a)))
    note("list_files", lambda: show(lt.list_files(data, flags=lt.create_torrent.symlinks)))
    call("list_files", "/nope")
    call("list_files", 5)

    def added(*a):
        fs = lt.file_storage()
        lt.add_files(fs, data, *a)
        return sorted([fs.file_path(i), fs.file_size(i), fs.file_flags(i)] for i in range(fs.num_files()))

    note("add_files", added)
    note("add_files", lambda: added(lambda p: "sub" not in p))
    note("add_files", lambda: added(lambda p: True, lt.create_torrent.symlinks))
    for a in (("a/b", 5), ("a", 5, 2, 7, "l"), (b"x", 1), ("a",), ("a", "b"), ("", 0), ("a", -5)):
        e = make("create_file_entry", *a)
        if e is not None:
            for n in ("filename", "size", "mtime", "symlink"):
                ask(e, n)
                put(e, n, 5)
    entries = sorted(lt.list_files(data, flags=lt.create_torrent.symlinks), key=lambda f: f.filename)
    for x in (0, 32, 64, 128, 4, 8, 256, 512, 12, 64 | 128, 64 | 8, 4 | 8 | 128, 32 | 4):
        for size in (0, 16384, 32768):

            def whole():
                t = lt.create_torrent(entries, size, x)
                t.set_creation_date(77)
                told = []
                lt.set_piece_hashes(t, folder, lambda i: told.append(i))
                return [t.generate(), told, t.num_pieces(), t.piece_length(), [t.piece_size(i) for i in range(t.num_pieces())]]

            note("create_torrent.generate", whole, "%d, %d" % (x, size))
    make("create_torrent", [], 0)
    make("create_torrent", [lt.create_file_entry("a", 5)], 100)
    make("create_torrent", [lt.create_file_entry("a", 5)], 16385)
    make("create_torrent", [lt.create_file_entry("a", 5)], -1)
    make("create_torrent", [lt.create_file_entry("a", 0)], 0)
    make("create_torrent", [5], 0)
    make("create_torrent", 5)
    make("create_torrent")
    for path in ("/abs/dir/f", "a//b", "a/", "x/y/z"):
        note("create_torrent.files", lambda: [lt.create_torrent([lt.create_file_entry(path, 5)], 16384).files().file_path(0)])
    t = lt.create_torrent([lt.create_file_entry("d/a", 20000), lt.create_file_entry("d/b", 5)], 16384, 64)
    ask(t, "set_creation_date", "x")
    ask(t, "set_creation_date", 9)
    for m, a in (
        ("add_url_seed", ("http://u/",)), ("add_url_seed", (b"http://u/",)), ("add_http_seed", ("http://h/",)), ("add_node", ("n", 5)), ("add_node", (5, 5)), ("add_tracker", ("http://1/", 1)),
        ("add_tracker", ("http://0/",)), ("add_tracker", (b"http://b/", 3)), ("add_tracker", (5,)), ("set_comment", ("words",)), ("set_comment", (5,)), ("set_creator", ("me",)),
        ("set_priv", (True,)), ("priv", ()), ("set_root_cert", ("cert",)), ("add_collection", ("col",)), ("add_similar_torrent", (lt.sha1_hash(b"s" * 20),)), ("add_similar_torrent", (5,)),
        ("num_pieces", ()), ("piece_length", ()), ("piece_size", (0,)), ("piece_size", (1,)), ("set_hash", (0, b"a" * 20)), ("set_hash", (1, b"b" * 25)), ("set_hash", (1, b"short")),
        ("set_hash", (9, b"a" * 20)), ("set_hash", (-1, b"a" * 20)), ("set_hash", (0, "a" * 20)), ("set_file_hash", (0, b"f" * 20)), ("set_file_hash", (9, b"f" * 20)), ("set_file_hash", (0, b"f")), ("generate", ()), ("generate_buf", ()),
    ):
        ask(t, m, *a)
    note("create_torrent.generate", lambda: lt.create_torrent([lt.create_file_entry("a", 5)], 16384).generate())
    base, many = infos()
    for d in (base, many):

        def again():
            t = lt.create_torrent(lt.torrent_info(d))
            t.set_creation_date(3)
            t.set_comment("changed")
            t.add_tracker("http://more/", 9)
            return [t.generate(), t.num_pieces(), t.priv()]

        note("create_torrent.__init__", again)
    call("set_piece_hashes", 5, "x")
    note("set_piece_hashes", lambda: lt.set_piece_hashes(lt.create_torrent([lt.create_file_entry("a", 5)], 0, 0), "/nope"))


# Small things


def small():
    for a in (("LT", 2, 1, 2, 0), ("LT", 0, 10, 35, 36), (b"AB", 1, 2, 3, 4), ("ABC", 1, 2, 3, 4), ("A", 1, 1, 1, 1), ("AB", -1, 0, 0, 0), ("AB", 1), (5, 1, 1, 1, 1)):
        call("generate_fingerprint", *a)
        call("generate_fingerprint_bytes", *a)
    f = make("ip_filter")
    ask(f, "export_filter")
    for a in (
        ("1.0.0.0", "1.255.255.255", 1), ("1.2.0.0", "1.2.255.255", 0), ("::1", "::ff", 5), ("1.0.0.0", "::1", 1), ("x", "y", 1), ("1.1.1.1", "1.1.1.1", 1 << 31),
        ("0.0.0.0", "0.0.0.255", 7), ("255.0.0.0", "255.255.255.255", 7), ("2.0.0.0", "2.0.0.0", 1), ("2.0.0.1", "2.0.0.1", 1), (5, 5, 5), ("::ffff:1.2.3.4", "::ffff:1.2.3.9", 3),
    ):
        ask(f, "add_rule", *a)
        ask(f, "export_filter")
    for a in ("1.0.0.0", "1.2.3.4", "1.3.0.0", "::5", "::", "9.9.9.9", "2.0.0.1", "0.0.0.3", "255.1.1.1", "x", 5, b"1.0.0.0", "01.0.0.0", "fe80::1%lo"):
        ask(f, "access", a)
    for d in (
        {}, {"alert_mask": 5}, {"alert_mask": 0xFFFFFFFF}, {"alert_mask": True}, {"enable_dht": 1}, {"enable_dht": 0}, {"enable_dht": None}, {"user_agent": b"x"}, {"user_agent": "é"},
        {"enable_dht": False, "alert_mask": 1, "user_agent": "z", "aio_threads": 3}, {b"alert_mask": 1}, {"nope": 1}, {"alert_mask": "x"}, {"user_agent": 5}, {5: 5}, {"alert_mask": 1 << 70},
    ):
        note("session_params.settings", lambda: lt.session_params(d).settings)

        def later():
            p = lt.session_params()
            p.settings = d
            return p.settings

        note("session_params.settings", later)
    ours = ("user_agent", "peer_fingerprint", "handshake_client_version")
    note("default_settings", lambda: {k: v for k, v in lt.default_settings().items() if k not in ours})
    call("min_memory_usage")
    call("high_performance_seed")
    p = make("session_params")
    make("session_params", 5)
    make("session_params", {}, 5)
    for n in ("disk_io_constructor",):
        ask(p, n)
    p = lt.session_params({"alert_mask": 7, "enable_dht": False, "user_agent": "me", "dht_max_peers": 9})
    p.ip_filter.add_rule("1.0.0.0", "1.0.0.9", 1)
    for x in [0xFFFFFFFF] + [1 << i for i in range(14)]:
        call("write_session_params", p, x)
        call("write_session_params_buf", p, x)
        note("read_session_params", lambda: (lambda q: [q.settings, q.ip_filter.export_filter()])(lt.read_session_params(lt.write_session_params_buf(p), x)))
    for b in (b"", b"de", b"i5e", {}, {"settings": {"alert_mask": 5, "nope": 6, "user_agent": 7}}, {"dht": {"max_peers": 3}}, 5):
        note("read_session_params", lambda: lt.read_session_params(b).settings, shown(b))
    s = make("dht_settings")
    for n in properties(lt.dht_settings):
        ask(s, n)
        for x in (5, True, "x", 1 << 40):
            put(s, n, x)
    make("dht_state")
    c = make("peer_class_type_filter")
    t = lt.peer_class_type_filter_socket_type_t
    for m, a in (("apply", (t.tcp_socket, 6)), ("add", (t.tcp_socket, 0)), ("disallow", (t.tcp_socket, 1)), ("apply", (t.tcp_socket, 6)), ("remove", (t.tcp_socket, 0)), ("allow", (t.tcp_socket, 1)), ("apply", (t.tcp_socket, 6)), ("apply", (t.utp_socket, 6)), ("add", (0, 0)), ("add", (t.i2p_socket, 40))):
        ask(c, m, *a)
    note("session_stats_metrics", lambda: [[m.name, m.value_index, m.type] for m in lt.session_stats_metrics()])
    for n in ("net.recv_bytes", "nope", b"net.recv_bytes", 5):
        call("find_metric_idx", n)
    make("alert")
    x = lt.torrent_status()
    make("torrent_status")
    for n in properties(lt.torrent_status):
        if n not in ("active_duration", "finished_duration", "seeding_duration"):
            ask(x, n)
            put(x, n, 5)
    note("torrent_status.__eq__", lambda: x == lt.torrent_status())
    x = make("peer_info")
    for n in ("client", "pid", "pieces", "ip", "local_endpoint", "remote_endpoint", "i2p_destination"):
        ask(x, n)
    h = make("torrent_handle")
    for n in sorted(k for k in dir(lt.torrent_handle) if not k.startswith("_") and callable(getattr(lt.torrent_handle, k))):
        if n not in ("set_metadata",):
            ask(h, n)
    ask(h, "__hash__")
    note("torrent_handle.__eq__", lambda: [h == lt.torrent_handle(), h != lt.torrent_handle(), h < lt.torrent_handle()])


# A session with torrents of its own


def until(ready, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.01)
    return False


QUIET = {"enable_dht": False, "enable_lsd": False, "enable_natpmp": False, "enable_upnp": False, "listen_interfaces": "127.0.0.1:0", "dht_bootstrap_nodes": ""}
STEADY = (
    "is_seeding is_finished has_metadata progress progress_ppm current_tracker total_failed_bytes total_redundant_bytes num_seeds num_peers num_complete num_incomplete list_seeds"
    " list_peers connect_candidates pieces verified_pieces num_pieces total_done total total_wanted_done total_wanted distributed_full_copies distributed_fraction distributed_copies block_size"
    " num_uploads num_connections uploads_limit connections_limit upload_limit download_limit storage_mode up_bandwidth_queue down_bandwidth_queue all_time_upload all_time_download has_incoming"
    " errc error_file name save_path last_seen_complete need_save_resume need_save_resume_data moving_storage info_hash info_hashes last_upload last_download flags state torrent_file renamed_files"
    " total_download total_upload total_payload_download total_payload_upload download_rate upload_rate download_payload_rate upload_payload_rate queue_position announcing_to_trackers announcing_to_lsd"
    " announcing_to_dht"
).split()


def sessions(folder):
    base, many = infos()
    note("session.__init__", lambda: type(lt.session(QUIET)))
    for bad in ((5,), ({"nope": 1},), ({"alert_mask": "x"},)):
        make("session", *bad)
    s = lt.session(dict(QUIET, alert_mask=lt.alert_category.status | lt.alert_category.storage | lt.alert_category.error))
    ours = ("user_agent", "peer_fingerprint", "handshake_client_version")
    note("session.get_settings", lambda: {k: v for k, v in s.get_settings().items() if k not in ours})
    ask(s, "apply_settings", {"alert_queue_size": 500, "seeding_piece_quota": 3, "auto_sequential": False, "user_agent": "probe"})
    note("session.get_settings", lambda: [s.get_settings()[k] for k in ("alert_queue_size", "seeding_piece_quota", "auto_sequential", "user_agent")])
    for bad in ({"nope": 1}, 5, {"alert_mask": "x"}):
        ask(s, "apply_settings", bad)
    for m in ("is_dht_running", "is_paused", "get_torrents", "ssl_listen_port", "is_listening"):
        ask(s, m)
    note("session.listen_port", lambda: s.listen_port() > 0)
    ask(s, "find_torrent", lt.sha1_hash(b"a" * 20))
    ask(s, "find_torrent", lt.sha256_hash(b"a" * 32))
    ask(s, "find_torrent", 5)
    ask(s, "get_ip_filter")
    ask(s, "get_dht_settings")
    note("session.get_ip_filter", lambda: s.get_ip_filter().export_filter())
    for given in (5, {}, {"save_path": folder}, {"save_path": folder, "nope": 1}, lt.add_torrent_params(), {"info_hash": b"short", "save_path": folder}):
        ask(s, "add_torrent", given)
        ask(s, "async_add_torrent", given)
    names = [os.path.join(folder, "seed"), os.path.join(folder, "part")]
    data = b"".join(hash_of(i) for i in range(2000))
    good = {b"info": {b"name": b"full.bin", b"piece length": 16384, b"length": len(data), b"pieces": b"".join(hashlib.sha1(data[i : i + 16384]).digest() for i in range(0, len(data), 16384))}}
    for n in names:
        os.makedirs(n)
    with open(os.path.join(names[0], "full.bin"), "wb") as f:
        f.write(data)

    def add(d, where, **k):
        a = lt.load_torrent_buffer(lt.bencode(d))
        a.save_path = where
        a.flags = lt.torrent_flags.apply_ip_filter
        for n, v in k.items():
            setattr(a, n, v)
        return s.add_torrent(a)

    checked = lambda h: until(lambda: str(h.status().state) in ("seeding", "downloading", "finished"))
    for key in (b"ssl-cert", b"similar", b"collections"):
        del many[b"info"][key]
    many = {b"info": many[b"info"], b"comment": b"words"}
    full = add(good, names[0])
    part = add(many, names[1], file_priorities=[4, 4, 0, 4], max_uploads=5, max_connections=7, upload_limit=1000, download_limit=2000, name="shown")
    bare = lt.parse_magnet_uri("magnet:?xt=urn:btih:" + "63" * 20 + "&dn=wanted")
    bare.save_path = folder
    bare.flags = lt.torrent_flags.paused
    bare = s.add_torrent(bare)
    note("torrent_handle.status", lambda: [checked(full), checked(part)])
    bare.add_tracker({"url": "http://127.1.2.3", "tier": 3, "fail_limit": 2})
    asked = bare.trackers()
    for t in asked:
        for e in t["endpoints"]:
            e["local_address"] = (e["local_address"][0], e["local_address"][1] > 0)
    note("torrent_handle.trackers", lambda: asked)
    time.sleep(0.3)
    for h in (full, part, bare):
        st = h.status()
        for n in STEADY:
            ask(st, n)
        note("torrent_status.next_announce", lambda: st.next_announce // datetime.timedelta(seconds=1))
        note("torrent_status.added_time", lambda: abs(st.added_time - time.time()) < 60)
        for n in ("active_duration", "finished_duration", "seeding_duration"):
            note("torrent_status." + n, lambda: type(getattr(st, n)))
        for x in range(9):
            note("torrent_handle.status", lambda: (lambda t: [t.pieces, t.verified_pieces, t.distributed_copies])(h.status(1 << x)))
        for m in (
            "is_valid", "info_hash", "info_hashes", "flags", "upload_limit", "download_limit", "max_uploads", "max_connections", "get_peer_info", "get_download_queue", "file_progress",
            "piece_availability", "get_piece_priorities", "get_file_priorities", "queue_position", "http_seeds", "get_renamed_files", "need_save_resume_data", "torrent_file",
        ):
            ask(h, m)
        ask(h, "file_progress", 1)
        for i in (-1, 0, 1, 2, 9):
            ask(h, "have_piece", i)
            ask(h, "piece_priority", i)
            ask(h, "file_priority", i)
        call("make_magnet_uri", h)
    for m, a in (
        ("set_upload_limit", (5000,)), ("upload_limit", ()), ("set_download_limit", (6000,)), ("download_limit", ()), ("set_upload_limit", (0,)), ("upload_limit", ()), ("set_upload_limit", (-1,)), ("upload_limit", ()),
        ("piece_priority", (0, 7)), ("piece_priority", (0,)), ("prioritize_pieces", ([1, 2, 3],)), ("get_piece_priorities", ()), ("prioritize_pieces", ([(0, 0), (2, 6)],)), ("get_piece_priorities", ()),
        ("piece_priority", (0, 9)), ("piece_priority", (0, 300)), ("prioritize_files", ([1, 0, 2, 3],)), ("set_max_uploads", (1,)), ("set_max_connections", (1,)), ("set_max_uploads", ("x",)),
        ("set_flags", (lt.torrent_flags.sequential_download,)), ("flags", ()), ("unset_flags", (lt.torrent_flags.sequential_download,)), ("flags", ()), ("set_flags", (lt.torrent_flags.disable_pex | 512, 512)), ("flags", ()),
        ("set_flags", (0, 512)), ("flags", ()), ("set_flags", ("x",)), ("connect_peer", (("x", 5),)), ("connect_peer", (5,)), ("add_http_seed", ("http://x/",)), ("remove_http_seed", ("http://x/",)),
        ("add_tracker", (5,)), ("add_tracker", ({},)), ("clear_piece_deadlines", ()), ("reset_piece_deadline", (0,)), ("move_storage", (5,)), ("rename_file", (0, 5)), ("force_reannounce", ("x", "y")),
    ):
        ask(part, m, *a)
    until(lambda: part.get_file_priorities() == [1, 0, 2, 3], 3)
    ask(part, "get_file_priorities")
    part.file_priority(1, 5)
    until(lambda: part.file_priority(1) == 5, 3)
    ask(part, "file_priority", 1)
    ask(part, "rename_file", 0, "many/other.txt")
    until(lambda: part.get_renamed_files().export_filenames(part.torrent_file().layout()) != {}, 3)
    note("torrent_handle.get_renamed_files", lambda: part.get_renamed_files().export_filenames(part.torrent_file().layout()))
    ask(part, "pause")
    ask(part, "flags")
    ask(part, "resume")
    ask(part, "flags")
    ask(part, "move_storage", os.path.join(folder, "moved"))
    until(lambda: part.status().save_path.endswith("moved"), 5)
    note("torrent_status.save_path", lambda: part.status().save_path)
    ask(full, "force_recheck")
    until(lambda: not full.status().is_seeding, 0.3)
    until(lambda: full.status().is_seeding, 20)
    note("torrent_handle.force_recheck", lambda: full.status().state)
    note("session.get_torrents", lambda: len(s.get_torrents()))
    note("session.find_torrent", lambda: s.find_torrent(full.info_hash()) == full)
    note("torrent_handle.__eq__", lambda: [full == full, full == part, full != part, full == 5, hash(full) == hash(s.find_torrent(full.info_hash()))])
    note("session.add_torrent", lambda: add(good, names[0]) == full)
    note("session.add_torrent", lambda: add(good, names[0], flags=lt.torrent_flags.duplicate_is_error))
    s.pop_alerts()
    full.save_resume_data(lt.torrent_handle.save_info_dict)
    kept = []
    until(lambda: kept.extend(a for a in s.pop_alerts() if isinstance(a, lt.save_resume_data_alert)) or kept, 5)
    if kept:
        a = kept[0]
        HIDE[a.torrent_name] = "NAME"
        for m in ("what", "category", "torrent_name", "message", "handle"):
            ask(a, m)
        p = a.params
        for n in properties(lt.add_torrent_params):
            if n not in ("added_time", "completed_time", "active_time", "seeding_time", "finished_time", "last_seen_complete"):
                note("save_resume_data_alert.params", lambda: getattr(p, n), n)
    gone = part.info_hash()
    ask(s, "remove_torrent", part)
    until(lambda: not part.is_valid(), 5)
    for m in ("is_valid", "info_hash", "status", "flags", "pause", "trackers"):
        ask(part, m)
    ask(s, "find_torrent", gone)
    ask(s, "remove_torrent", 5)
    ask(s, "remove_torrent", lt.torrent_handle())
    ask(s, "add_extension", "ut_pex")
    ask(s, "add_extension", 5)
    note("session.save_state", lambda: sorted(s.save_state()))
    note("session.save_state", lambda: {k: v for k, v in s.save_state(1)[b"settings"].items()})
    ask(s, "load_state", {b"settings": {b"alert_queue_size": 321}})
    note("session.load_state", lambda: s.get_settings()["alert_queue_size"])
    note("session.session_state", lambda: s.session_state(1).settings)
    for m, a in (("dht_get_mutable_item", (b"k", b"s")), ("dht_put_mutable_item", (b"k", b"p", b"d", b"s")), ("add_dht_node", (5,)), ("set_ip_filter", (5,)), ("set_dht_settings", (5,)), ("create_peer_class", (5,))):
        ask(s, m, *a)


# Two sessions that send each other a file


def rough(x):
    """What stays the same about a value that depends on timing or on ports."""
    if isinstance(x, tuple) and len(x) == 2 and isinstance(x[0], str):
        return [x[0], type(x[1]).__name__]
    return type(x).__name__


# What an alert tells that is the same on every run. The rest is compared by its type.
SURE = {
    "piece_finished_alert": "handle", "torrent_finished_alert": "handle", "read_piece_alert": "piece size buffer error", "file_completed_alert": "index",
    "file_progress_alert": "files", "piece_availability_alert": "piece_availability", "torrent_deleted_alert": "info_hash info_hashes",
    "torrent_removed_alert": "info_hash info_hashes", "url_seed_alert": "error", "tracker_error_alert": "error times_in_row version",
    "tracker_announce_alert": "event version", "add_torrent_alert": "error", "torrent_delete_failed_alert": "error info_hash info_hashes", "torrent_conflict_alert": "handle",
    "invalid_request_alert": "request handle", "peer_error_alert": "error op handle", "peer_ban_alert": "handle",
    "unwanted_block_alert": "block_index piece_index handle",
}
CALLS = {"url_seed_alert": "server_url error_message", "tracker_error_alert": "tracker_url", "tracker_announce_alert": "tracker_url"}
EXPECTED = (
    "add_torrent_alert block_downloading_alert block_finished_alert block_uploaded_alert file_completed_alert file_progress_alert peer_connect_alert peer_info_alert"
    " piece_availability_alert piece_finished_alert piece_info_alert read_piece_alert state_changed_alert torrent_deleted_alert torrent_finished_alert torrent_removed_alert"
    " tracker_announce_alert tracker_error_alert tracker_list_alert url_seed_alert incoming_connection_alert"
).split()


def ask_alert(a):
    cls = type(a)
    name = cls.__name__
    if name == "piece_finished_alert":
        note("alert.__str__", lambda: str(a) == a.message())
        note("alert.timestamp", lambda: rough(a.timestamp()))
    for n in sorted(k for k in dir(cls) if not k.startswith("_") and k not in ("message", "timestamp")):
        x = getattr(cls, n)
        whose = next(c for c in cls.__mro__ if n in vars(c)).__name__ + "." + n
        if type(x).__name__ == "property":
            note(whose, lambda: getattr(a, n) if n in SURE.get(name, "").split() else rough(getattr(a, n)), name)
        elif n in CALLS.get(name, "").split() or n in ("what", "category"):
            note(whose, lambda: getattr(a, n)(), name)


def swarm(folder):
    data = b"".join(hash_of(i) for i in range(30000))
    info = {b"name": b"sent.bin", b"piece length": 32768, b"length": len(data), b"pieces": b"".join(hashlib.sha1(data[i : i + 32768]).digest() for i in range(0, len(data), 32768))}
    places = [os.path.join(folder, "from"), os.path.join(folder, "to")]
    for p in places:
        os.makedirs(p)
    with open(os.path.join(places[0], "sent.bin"), "wb") as f:
        f.write(data)
    mask = lt.alert_category.all & ~(lt.alert_category.session_log | lt.alert_category.torrent_log | lt.alert_category.peer_log | lt.alert_category.picker_log | lt.alert_category.dht_log)
    both = [lt.session(dict(QUIET, alert_mask=mask, close_redundant_connections=False, enable_outgoing_utp=False, enable_incoming_utp=False, allow_multiple_connections_per_ip=True)) for _ in places]
    told = []
    both[1].set_alert_notify(lambda: told.append(1))
    seen = [{}, {}]

    def look():
        for s, had in zip(both, seen):
            # libtorrent's alerts last until the next pop_alerts, so each is asked at once.
            for a in s.pop_alerts():
                if type(a).__name__ in EXPECTED and type(a).__name__ not in had:
                    start = len(OUT)
                    ask_alert(a)
                    had[type(a).__name__] = OUT[start:]
                    del OUT[start:]

    def hear(which, *names):
        until(lambda: look() or all(n in seen[which] for n in names), 10)

    handles = []
    for s, where in zip(both, places):
        a = lt.load_torrent_buffer(lt.bencode({b"info": info}))
        a.save_path, a.flags = where, lt.torrent_flags.apply_ip_filter
        handles.append(s.add_torrent(a))
    seed, taker = handles
    until(lambda: seed.status().is_seeding)
    until(lambda: str(taker.status().state) == "downloading")
    # A web seed with an address nobody can use.
    taker.add_url_seed("test://test")
    hear(1, "url_seed_alert")
    taker.connect_peer(("127.0.0.1", both[0].listen_port()))
    until(lambda: taker.status().is_seeding, 20)
    note("session.set_alert_notify", lambda: until(lambda: told))
    until(lambda: look() or (taker.get_peer_info() and seed.get_peer_info()), 5)
    # Long enough for both sides to say what they have to and for the rates to settle.
    time.sleep(2.5)
    sure = "source connection_type num_hashfails failcount downloading_piece_index downloading_block_index downloading_progress downloading_total download_queue_length upload_queue_length num_pieces progress progress_ppm pieces".split()
    for h in handles:
        note("torrent_handle.get_peer_info", lambda: len(h.get_peer_info()))
        for x in h.get_peer_info()[:1]:
            for n in properties(lt.peer_info):
                note("peer_info." + n, lambda: getattr(x, n) if n in sure else rough(getattr(x, n)), "seed" if h is seed else "taker")
            lasting = lt.peer_info.outgoing_connection | lt.peer_info.handshake | lt.peer_info.connecting | lt.peer_info.supports_extensions | lt.peer_info.seed | lt.peer_info.snubbed | lt.peer_info.on_parole
            note("peer_info.flags", lambda: x.flags & (lasting | 1 << 16 | 1 << 17 | 1 << 18), "seed" if h is seed else "taker")
    for m in ("post_peer_info", "post_trackers", "post_piece_availability", "post_download_queue", "post_file_progress"):
        ask(taker, m)
    ask(taker, "read_piece", 1)
    hear(1, "peer_info_alert", "tracker_list_alert", "piece_availability_alert", "piece_info_alert", "file_progress_alert", "read_piece_alert")
    # A tracker where nobody listens.
    taker.add_tracker({"url": "http://127.0.0.1:1/announce"})
    taker.force_reannounce()
    hear(1, "tracker_announce_alert", "tracker_error_alert")
    again = lt.load_torrent_buffer(lt.bencode({b"info": info}))
    again.save_path, again.flags = places[1], lt.torrent_flags.duplicate_is_error
    seen[1].pop("add_torrent_alert", None)
    both[1].async_add_torrent(again)
    hear(1, "add_torrent_alert")
    hidden = both[1].get_torrents()[0]
    both[1].remove_torrent(taker, lt.session.delete_files)
    hear(1, "torrent_deleted_alert", "torrent_removed_alert")
    ask(both[1], "reopen_network_sockets")
    look()
    for name in EXPECTED:
        note(name, lambda: name in seen[0] or name in seen[1])
        OUT.extend(seen[1].get(name) or seen[0].get(name) or [])
    del hidden


def conflict(folder):
    """Two torrents that turn out to be one: a hybrid torrent, added by its v1 and by its v2 hash."""
    with open(os.path.join(folder, "both.bin"), "wb") as f:
        f.write(b"both" * 10000)
    maker = lt.create_torrent([lt.create_file_entry("both.bin", 40000)], 16384)
    lt.set_piece_hashes(maker, folder)
    whole = lt.torrent_info(maker.generate())
    s = lt.session(dict(QUIET, alert_mask=lt.alert_category.all & ~(lt.alert_category.session_log | lt.alert_category.torrent_log)))
    handles = []
    for h in (lt.info_hash_t(whole.info_hashes().v1), lt.info_hash_t(whole.info_hashes().v2)):
        a = lt.add_torrent_params()
        a.info_hashes, a.save_path = h, folder
        handles.append(s.add_torrent(a))
    handles[0].set_metadata(whole.info_section())
    found = []

    def look():
        for a in s.pop_alerts():
            if type(a).__name__ == "torrent_conflict_alert" and not found:
                found.append(1)
                note("torrent_conflict_alert.conflicting_torrent", lambda: a.conflicting_torrent == handles[1])
                note("torrent_conflict_alert.conflicting_torrent", lambda: a.handle == handles[0], "the other one")
                for n in ("name", "info_hashes", "info_section", "num_files", "num_pieces", "total_size"):
                    note("torrent_conflict_alert.metadata", lambda: getattr(a.metadata, n)(), n)
                ask_alert(a)
        return found

    note("torrent_conflict_alert", lambda: until(look))
    for i, h in enumerate(handles):
        note("torrent_conflict_alert", lambda: h.status().errc.value(), "error of %d" % i)


class Crook:
    """A peer that does what no real one would."""

    def __init__(self, session, info_hash, name):
        self.s = socket.create_connection(("127.0.0.1", session.listen_port()), 5)
        self.s.settimeout(0.05)
        self.came = b""
        self.s.sendall(b"\x13BitTorrent protocol" + bytes(7) + b"\x04" + info_hash + name.ljust(20, b"-"))
        self.shaken = False
        self.asked = []

    def tell(self, kind, *numbers, tail=b""):
        body = bytes([kind]) + b"".join(n.to_bytes(4, "big") for n in numbers) + tail
        self.s.sendall(len(body).to_bytes(4, "big") + body)

    def hear(self):
        """Notes the blocks the session asks for."""
        try:
            self.came += self.s.recv(65536)
        except OSError:
            pass
        if not self.shaken and len(self.came) >= 68:
            self.shaken, self.came = True, self.came[68:]
        while self.shaken and len(self.came) >= 4 and len(self.came) >= 4 + int.from_bytes(self.came[:4], "big"):
            size = int.from_bytes(self.came[:4], "big")
            body, self.came = self.came[4 : 4 + size], self.came[4 + size :]
            if body[:1] == b"\x06":
                self.asked.append(tuple(int.from_bytes(body[i : i + 4], "big") for i in (1, 5, 9)))
        return self.asked


def crooked(folder):
    """What a session tells of peers that send nothing, send nonsense and ask for what is not there."""
    # One piece of two blocks, so that a single peer is asked for all of it.
    data = b"".join(hash_of(i) for i in range(4096))[:32768]
    info = {b"name": b"bent.bin", b"piece length": 32768, b"length": len(data), b"pieces": b"".join(hashlib.sha1(data[i : i + 32768]).digest() for i in range(0, len(data), 32768))}
    mask = lt.alert_category.all & ~(lt.alert_category.session_log | lt.alert_category.torrent_log | lt.alert_category.peer_log | lt.alert_category.picker_log | lt.alert_category.dht_log)
    s = lt.session(dict(QUIET, alert_mask=mask, enable_outgoing_utp=False, enable_incoming_utp=False, allow_multiple_connections_per_ip=True, piece_timeout=1, request_timeout=1))
    a = lt.load_torrent_buffer(lt.bencode({b"info": info}))
    a.save_path, a.flags = os.path.join(folder, "bent"), lt.torrent_flags.apply_ip_filter
    h = s.add_torrent(a)
    until(lambda: str(h.status().state) == "downloading")
    digest = hashlib.sha1(lt.bencode(info)).digest()

    def look(names, had):
        for a in s.pop_alerts():
            name = type(a).__name__
            if name in names and name not in had:
                start = len(OUT)
                ask_alert(a)
                had[name] = OUT[start:]
                del OUT[start:]
        return len(had) == len(names)

    def sees(names, step):
        had = {}
        until(lambda: step() and False or look(names, had), 15)
        return had

    def compare(name, step):
        had = sees([name], step)
        note(name, lambda: name in had)
        OUT.extend(had.get(name, []))

    def ready(name):
        p = Crook(s, digest, name)
        p.tell(14)
        p.tell(1)
        until(lambda: p.hear())
        return p

    # Asks for a piece that is not there, before it says that it wants anything.
    p = Crook(s, digest, b"-XX0001-asks")
    until(lambda: p.hear() or p.shaken)
    p.tell(6, 0, 16384, 16384)
    compare("invalid_request_alert", p.hear)
    p.s.close()
    # Takes requests and never answers.
    p = ready(b"-XX0001-waits")
    had = sees(["peer_snubbed_alert", "block_timeout_alert"], p.hear)
    for name in ("peer_snubbed_alert", "block_timeout_alert"):
        note(name, lambda: name in had)
        OUT.extend(had.get(name, []))
    p.s.close()
    # A piece without a byte.
    p = ready(b"-XX0001-empty")
    p.tell(7, *p.asked[0][:2])
    compare("peer_error_alert", p.hear)
    p.s.close()
    # A message that is not one.
    p = Crook(s, digest, b"-XX0001-bent")
    until(lambda: p.hear() or p.shaken)
    p.tell(6, 1)
    compare("peer_error_alert", p.hear)
    p.s.close()
    # Data that is wrong, for all it is asked.
    p = ready(b"-XX0001-lies")
    done = []

    def lie():
        for block in p.hear():
            if block not in done:
                done.append(block)
                try:
                    p.tell(7, *block[:2], tail=b"x" * block[2])
                except OSError:
                    pass

    compare("peer_ban_alert", lie)
    p.s.close()
    # A block nobody asked for, from a peer that lets us have none.
    p = Crook(s, digest, b"-XX0001-gives")
    p.tell(14)
    until(lambda: p.hear() or p.shaken)
    p.tell(7, 0, 16384, tail=data[16384:])
    compare("unwanted_block_alert", p.hear)
    p.s.close()


# What only our answers have, and libtorrent's instead. It forgets the scripts that serve pieces (BEP 17) when it
# writes resume data, and overlooks them in torrent files. All else in these answers has to be the same.
_LIST = '["list", "bytes:%s"]' % b"http://h/".hex()
KEPT = {
    "write_resume_data": (', ["bytes:%s", %s]' % (b"httpseeds".hex(), _LIST), ""),
    "write_resume_data_buf": (b"9:httpseedsl9:http://h/e".hex(), ""),
    **{
        name: ('"http_seeds": ["list", "http://h/"]', '"http_seeds": ["list"]')
        for name in ("read_resume_data", "load_torrent_file", "load_torrent_buffer")
    },
}


def without_kept(line):
    """Our answer as it would be without those, and whether it had them."""
    if line[0] not in KEPT:
        return line, False
    ours, theirs = KEPT[line[0]]
    text = json.dumps(line)
    return json.loads(text.replace(ours, theirs, 1)), ours in text


def own(x):
    """An answer with this system's number and words for the errors in it."""
    if isinstance(x, dict):
        return {k: own(v) for k, v in x.items()}
    if not isinstance(x, list):
        return x
    if len(x) == 4 and x[0] == "error_code" and x[2] in ("generic", "system"):
        number = {111: errno.ECONNREFUSED, 125: errno.ECANCELED}.get(x[1], x[1])
        return ["error_code", number, x[2], os.strerror(number)]
    return [own(y) for y in x]


def in_own_words(lines):
    """The recorded answers, with this system's words for its errors in place of Linux's."""
    kind = ""
    for line in lines:
        if line[0].endswith("_category"):
            kind = line[0]
        if line[0] == "error_category.message" and kind in ("generic_category", "system_category") and isinstance(line[2], str):
            line[2] = os.strerror(int(line[1]))
        elif line[0] == "error_code.message" and line[2] == "Success":
            line[2] = os.strerror(0)
        else:
            line[2:] = own(line[2:])
    return lines


def main():
    warnings.simplefilter("ignore")
    what = sys.argv[1] if len(sys.argv) == 2 else ""
    if what not in ("record", "check", "names"):
        print(__doc__)
        return 2
    # A Mac's own folder for this has a name so long that it would be cut short in a question.
    folder = tempfile.mkdtemp(dir="/private/tmp" if sys.platform == "darwin" else None)
    HIDE[folder] = "FOLDER"
    try:
        for part in (names, hashes, errors, coding, files, lambda: torrents(folder), params, lambda: making(folder), small, lambda: sessions(folder), lambda: swarm(folder), lambda: crooked(folder), lambda: conflict(folder)):
            part()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    answers = os.path.join(DATA, "answers.jsonl.gz")
    if what == "record":
        text = "".join(json.dumps(line, sort_keys=True) + "\n" for line in OUT)
        with open(answers, "wb") as f:
            f.write(gzip.compress(text.encode(), 9, mtime=0))
        return 0
    with gzip.open(answers, "rt") as f:
        theirs = [json.loads(line) for line in f]
    if sys.platform != "linux":
        theirs = in_own_words(theirs)
    with open(os.path.join(DATA, "differ.txt")) as f:
        known = {line.split()[0] for line in f if line.strip() and not line.startswith("#")}
    ours, kept = [], set()
    for line in OUT:
        line, had = without_kept(json.loads(json.dumps(line)))
        ours.append(line)
        if had:
            kept.add(line[0])
    for name in sorted(set(KEPT) - kept):
        print("FORGOTTEN by %s: the scripts that serve pieces" % name)
    same = 0
    wrong = set()
    pairs = difflib.SequenceMatcher(None, [a[0] + "(" + a[1] for a in theirs], [b[0] + "(" + b[1] for b in ours], False).get_opcodes()
    for tag, a, z, b, y in pairs:
        if tag != "equal":
            for x in theirs[a:z] + ours[b:y]:
                wrong.add(x[0])
                if what == "check" and x[0] not in known:
                    print("ASKED DIFFERENTLY %s(%s)" % (x[0], x[1]))
            continue
        for x, w in zip(theirs[a:z], ours[b:y]):
            said = [m for m in (w[3] if len(w) > 3 else []) if m in (x[3] if len(x) > 3 else []) or m not in FORGOTTEN]
            if x == w[:3] + ([said] if said else []):
                same += 1
                continue
            wrong.add(x[0])
            if what == "check" and x[0] not in known:
                where, p, q = first_difference(x[2:], w[2:])
                print("DIFFERENT %s(%s) %s\t%s\t%s" % (x[0], x[1], where, json.dumps(p)[:200], json.dumps(q)[:200]))
    if what == "names":
        asked = {}
        for x in theirs:
            asked[x[0]] = asked.get(x[0], 0) + 1
        for name in asked:
            if name not in wrong:
                print("%s %d" % (name, asked[name]))
        return 0
    for name in sorted((known & {x[0] for x in theirs}) - wrong):
        print("SAME NOW %s, so take it out of differ.txt" % name)
    print("%d of %d answers are the same" % (same, len(theirs)))
    return 1 if wrong - known or kept != set(KEPT) else 0


if __name__ == "__main__":
    sys.exit(main())
