"""Calls into btorrent's shared library, and the bencoding the calls are made of."""

import ctypes
import os
import sys

from . import _wire

_u64 = ctypes.c_uint64
_p64 = ctypes.POINTER(_u64)

CLOSED = -3
REFUSED = -1


def _find():
    named = os.environ.get("BTORRENT_LIBRARY")
    if named:
        return named
    end = {"darwin": "dylib", "win32": "dll"}.get(sys.platform, "so")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "libbtorrent." + end)


lib = ctypes.CDLL(_find())
lib.bt_session_open.argtypes = [ctypes.c_char_p, ctypes.c_size_t, _p64, _p64, _p64]
lib.bt_session_call.argtypes = [_u64, ctypes.c_char_p, ctypes.c_size_t, _p64, _p64]
lib.bt_call.argtypes = [ctypes.c_char_p, ctypes.c_size_t, _p64, _p64]
lib.bt_take.argtypes = [_u64, ctypes.c_char_p, ctypes.c_size_t]
lib.bt_session_close.argtypes = [_u64]
lib.bt_wait_alerts.argtypes = [_u64, _u64]
lib.bt_take_alerts.argtypes = [_u64, _p64, _p64]


def encode(x):
    """Bencodes ints, bytes, text, lists and dictionaries."""
    out = []
    _encode(x, out.append)
    return b"".join(out)


def _encode(x, put):
    if isinstance(x, int):
        put(b"i%de" % x)
    elif isinstance(x, (bytes, bytearray)):
        put(b"%d:" % len(x))
        put(bytes(x))
    elif isinstance(x, str):
        x = x.encode()
        put(b"%d:" % len(x))
        put(x)
    elif isinstance(x, dict):
        put(b"d")
        for k in sorted(x):
            _encode(k, put)
            _encode(x[k], put)
        put(b"e")
    else:
        put(b"l")
        for y in x:
            _encode(y, put)
        put(b"e")


def decode(b):
    """Reads bencoded bytes that are known to be sound."""
    top = []
    stack = [top]
    i = 0
    n = len(b)
    while i < n and not (len(stack) == 1 and top):
        c = b[i]
        if c == 0x69:
            j = b.index(b"e", i)
            stack[-1].append(int(b[i + 1 : j]))
            i = j + 1
        elif c == 0x6C or c == 0x64:
            stack.append([c == 0x64])
            i += 1
        elif c == 0x65:
            done = stack.pop()
            if done.pop(0):
                done = dict(zip(done[::2], done[1::2]))
            stack[-1].append(done)
            i += 1
        else:
            j = b.index(b":", i)
            end = j + 1 + int(b[i:j])
            stack[-1].append(b[j + 1 : end])
            i = end
    return top[0] if top else None


def _end(b, i):
    """Where the value that starts at `i` ends."""
    depth = 0
    while True:
        c = b[i]
        if c == 0x69:
            i = b.index(b"e", i) + 1
        elif c == 0x6C or c == 0x64:
            depth += 1
            i += 1
        elif c == 0x65:
            depth -= 1
            i += 1
        else:
            j = b.index(b":", i)
            i = j + 1 + int(b[i:j])
        if depth == 0:
            return i


def spans(b):
    """The entries of a bencoded dictionary with the values left as they are, byte for byte."""
    out = {}
    i = 1
    while b[i] != 0x65:
        at = _end(b, i)
        end = _end(b, at)
        out[decode(b[i:at])] = b[at:end]
        i = end
    return out


def joined(entries):
    return b"d" + b"".join(b"%d:%b%b" % (len(k), k, entries[k]) for k in sorted(entries)) + b"e"


def _reply(reply, size):
    if not reply.value:
        return None
    room = ctypes.create_string_buffer(max(size.value, 1))
    if lib.bt_take(reply, room, size.value) != 1:
        raise RuntimeError("the answer was lost")
    return decode(room.raw[: size.value])


def error_of(answer):
    message = answer[1].decode("utf-8", "replace")
    if len(answer) > 2:
        category, code, words = answer[2]
        text = "%s [%s:%d]" % (words.decode("utf-8", "replace"), category.decode(), code)
        e = RuntimeError(text)
        e.fault = (category.decode(), code)
    else:
        e = RuntimeError(message)
        e.fault = None
    # What btorrent calls the failure: 1 no such torrent, 2 no metadata, 3 bad input, 4 the system, 5 no route.
    e.kind = answer[0]
    return e


def _check(code, answer):
    if code == 1:
        return answer
    if code == REFUSED:
        raise error_of(answer)
    if code == CLOSED or code == -2:
        e = RuntimeError("invalid session handle used [libtorrent:115]")
        e.fault = ("libtorrent", 115)
        raise e
    if code == -4:
        raise ValueError("btorrent could not read the request")
    raise RuntimeError("btorrent stopped because of an internal error")


def call(*request):
    b = encode(request)
    reply, size = _u64(), _u64()
    code = lib.bt_call(b, len(b), reply, size)
    return _check(code, _reply(reply, size))


def open_session(settings, state, lanes):
    b = encode([settings, state, lanes])
    handle, reply, size = _u64(), _u64(), _u64()
    code = lib.bt_session_open(b, len(b), handle, reply, size)
    _check(code, _reply(reply, size))
    return handle.value


def session_call(handle, *request):
    b = encode(request)
    reply, size = _u64(), _u64()
    code = lib.bt_session_call(handle, b, len(b), reply, size)
    return _check(code, _reply(reply, size))


def close_session(handle):
    lib.bt_session_close(handle)


def wait_alerts(handle, ns):
    """1 when there are alerts, 0 when time ran out, and less when the session is gone."""
    code = lib.bt_wait_alerts(handle, ns)
    return 0 if code == -5 else code


def take_alerts(handle):
    reply, size = _u64(), _u64()
    if lib.bt_take_alerts(handle, reply, size) != 1:
        return []
    return _reply(reply, size) or []


class Struct:
    """One of btorrent's structs, read from the list of its fields."""

    def __init__(self, names, values):
        self.__dict__.update(zip(names, values))


_readers = {}


def _split(text):
    parts, depth, at = [], 0, 0
    for i, c in enumerate(text):
        if c in "<([":
            depth += 1
        elif c in ">)]":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(text[at:i].strip())
            at = i + 1
    parts.append(text[at:].strip())
    return parts


def _keep(x):
    return x


def reader(kind):
    """A function that reads a value of the type `kind` as it comes off the wire."""
    if kind in _readers:
        return _readers[kind]
    if kind.startswith("Option<"):
        of = reader(kind[7:-1])
        r = lambda x: of(x[0]) if x else None
    elif kind.startswith("Vec<") and kind != "Vec<u8>":
        of = reader(kind[4:-1])
        r = _keep if of is _keep else lambda x: [of(y) for y in x]
    elif kind.startswith("("):
        ofs = [reader(k) for k in _split(kind[1:-1])]
        r = lambda x: tuple(f(y) for f, y in zip(ofs, x))
    elif kind == "Priority":
        r = lambda x: x[0]
    elif kind in ("Sha1Hash", "Sha256Hash", "PeerId", "TorrentId"):
        r = lambda x: x[0]
    elif kind == "std.sys.SocketAddr":
        r = lambda x: (x[0].decode(), x[1])
    elif kind == "std.sys.IpAddr":
        r = lambda x: x.decode()
    elif kind == "bool":
        r = bool
    elif kind == "Bitfield":
        r = lambda x: [bool(x[1][i >> 3] & (0x80 >> (i & 7))) for i in range(x[0])]
    elif kind in _wire.STRUCTS:
        fields = _wire.STRUCTS[kind]
        names = [f[0] for f in fields]
        ofs = [reader(f[1]) for f in fields]
        r = lambda x: Struct(names, [f(y) for f, y in zip(ofs, x)])
    else:
        r = _keep
    _readers[kind] = r
    return r


def bits(flags):
    """A bitfield as the wire has it."""
    out = bytearray((len(flags) + 7) // 8)
    for i, x in enumerate(flags):
        if x:
            out[i >> 3] |= 0x80 >> (i & 7)
    return [len(flags), bytes(out)]
