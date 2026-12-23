"""The parts of libtorrent's module that need no session."""

import inspect
import ntpath
import os
import posixpath
import sys
import time
import warnings

from . import _native
from . import _tables
from ._native import call
from ._native import decode


class ArgumentError(TypeError):
    """A call with arguments of the wrong type."""


ArgumentError.__module__ = "Boost.Python"

_I64 = 1 << 63


def deprecated(message, level=3):
    warnings.warn(message, DeprecationWarning, stacklevel=level)


def depr(f):
    """A method that warns when it is called, as libtorrent's deprecated ones do."""
    message = f.__name__ + "() is deprecated"
    shape = inspect.signature(f)

    def wrapped(*a, **k):
        shape.bind(*a, **k)
        warnings.warn(message, DeprecationWarning, stacklevel=2)
        return f(*a, **k)

    wrapped.__name__ = f.__name__
    wrapped.__qualname__ = f.__qualname__
    wrapped.__doc__ = f.__doc__
    wrapped.__wrapped__ = f
    return wrapped


def refuse(x, wanted):
    raise ArgumentError("Python argument types did not match C++ signature: got %s, expected %s" % (type(x).__name__, wanted))


def string(x):
    """What C++ takes as a std::string: text or bytes. Kept as bytes."""
    if isinstance(x, str):
        return x.encode()
    if isinstance(x, bytes):
        return x
    refuse(x, "str")


# Paths. As Python's own file functions do it, a byte that is not UTF-8 is one of U+DC80 to U+DCFF in text. On
# Windows, where names are UTF-16, half of a pair is written as if it were a character.

WINDOWS = sys.platform == "win32"


def path_of(x):
    return x.encode("utf-8", "surrogatepass" if WINDOWS else "surrogateescape") if isinstance(x, str) else string(x)


def path_text(b):
    if WINDOWS:
        try:
            return b.decode("utf-8", "surrogatepass")
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", "surrogateescape")


# The path of a torrent's file. Windows takes "/" and "\" between its parts and shows "\". In here it is always "/".


def file_of(x):
    b = path_of(x)
    return b.replace(b"\\", b"/") if WINDOWS else b


def native(b):
    return b.replace(b"/", b"\\") if WINDOWS else b


def file_text(b):
    return path_text(native(b))


def _drive(path):
    """The drive or share that a whole path begins with, which is nothing outside Windows, and what follows it."""
    return (ntpath if WINDOWS else posixpath).splitdrive(path)


def _is_whole(path):
    drive, rest = _drive(path)
    return rest.startswith(b"/") and (bool(drive) or not WINDOWS)


def view(x):
    if isinstance(x, str):
        return x.encode()
    refuse(x, "str")


def raw(x):
    if isinstance(x, (bytes, bytearray)):
        return bytes(x)
    refuse(x, "bytes")


def _whole(low, high):
    def check(x):
        if not isinstance(x, int):
            refuse(x, "int")
        x = int(x)
        if not -_I64 <= x < _I64:
            raise OverflowError("Python int too large to convert to C long")
        if x > high:
            raise OverflowError("bad numeric conversion: positive overflow")
        if x < 0 == low:
            raise OverflowError("can't convert negative value to unsigned int")
        if x < low:
            raise OverflowError("bad numeric conversion: negative overflow")
        return x

    return check


i32 = _whole(-(1 << 31), (1 << 31) - 1)
i64 = _whole(-_I64, _I64 - 1)
u8 = _whole(0, 255)
u16 = _whole(0, 65535)
u32 = _whole(0, (1 << 32) - 1)


def number(x):
    """What C++ takes as an index or as flags."""
    if isinstance(x, int):
        return int(x)
    if hasattr(type(x), "__float__") or hasattr(type(x), "__index__"):
        raise TypeError("No registered converter was able to produce a C++ rvalue of type int from this Python object of type " + type(x).__name__)
    refuse(x, "int")


def index(x):
    x = number(x)
    return i32(x)


def flags(x):
    x = number(x)
    if x < 0:
        raise OverflowError("can't convert negative value to unsigned int")
    if x >= 1 << 64:
        raise OverflowError("Python int too large to convert to C unsigned long")
    return x & (_I64 - 1)


def truth(x):
    if x is None or isinstance(x, int):
        return bool(x)
    refuse(x, "bool")


def instance(cls):
    def check(x):
        if not isinstance(x, cls):
            refuse(x, cls.__name__)
        return x

    return check


def listed(of):
    def check(x):
        if not isinstance(x, list):
            refuse(x, "list")
        out = []
        for y in x:
            try:
                out.append(of(y))
            except ArgumentError:
                raise TypeError("No registered converter was able to produce a C++ rvalue from this Python object of type " + type(y).__name__) from None
        return out

    return check


def pair(first, second):
    def check(x):
        if not isinstance(x, tuple) or len(x) != 2:
            refuse(x, "tuple")
        return (first(x[0]), second(x[1]))

    return check


def mapped(key, value):
    def check(x):
        if not isinstance(x, dict):
            refuse(x, "dict")
        return {key(k): value(v) for k, v in x.items()}

    return check


def address(x):
    """The text of an address, in the form libtorrent gives it."""
    import ipaddress

    try:
        a = ipaddress.ip_address(string(x).decode())
    except ValueError:
        raise _system_error("Invalid argument", "system", 10022 if WINDOWS else 22) from None
    return str(a)


def endpoint(x):
    if not isinstance(x, tuple) or len(x) != 2 or not isinstance(x[0], (str, bytes)):
        refuse(x, "tuple")
    port = u16(x[1])
    try:
        return (address(x[0]), port)
    except RuntimeError:
        refuse(x, "tuple")


def _system_error(message, category, code):
    e = RuntimeError("%s [%s:%d]" % (message, category, code))
    e.fault = (category, code)
    return e


# Enums


class enum(int):
    """What Boost makes of a C++ enum: a number that knows its name."""

    names = {}
    values = {}

    def __new__(cls, value=0):
        x = int.__new__(cls, value)
        x.name = None
        return x

    def __repr__(self):
        if self.name is None:
            return "libtorrent.%s(%d)" % (type(self).__name__, int(self))
        return "libtorrent.%s.%s" % (type(self).__name__, self.name)

    def __str__(self):
        return repr(self) if self.name is None else self.name

    def __reduce__(self):
        return (type(self), (int(self),))


enum.__module__ = "Boost.Python"


def warning(name, read):
    """What `read` gives, with a warning that `name` is outdated."""

    def get(x):
        deprecated(name + " is deprecated")
        return read(x)

    return get


class _outdated:
    """A member of a class that warns whoever reads it."""

    def __init__(self, name, value):
        self.name, self.value = name, value

    def __get__(self, x, cls):
        deprecated(self.name + " is deprecated")
        return self.value


# Names libtorrent calls outdated in its headers, and whose warnings it left out.
_OUTDATED = {
    "alert.category_t": ("stats_notification",), "socket_type_t": ("udp",), "session_flags_t": ("add_default_plugins",),
    "save_state_flags_t": ("save_dht_settings",),
    "stats_channel": ("upload_payload", "upload_protocol", "upload_ip_protocol", "download_payload", "download_protocol", "download_ip_protocol"),
}


def outdated(kind, name, value):
    return _outdated(kind + "." + name, value) if name in _OUTDATED.get(kind, ()) else value


def _enum(name, members):
    cls = type(name, (enum,), {"__module__": "libtorrent", "names": {}, "values": {}})
    for member, value in members:
        x = cls(value)
        x.name = member
        setattr(cls, member, outdated(name, member, x))
        cls.names[member] = x
        cls.values[value] = x
    return cls


ENUMS = {n: _enum(n.rsplit(".", 1)[-1], m) for n, m in _tables.ENUMS.items()}


def named(kind, value):
    """The member of an enum with this number."""
    cls = ENUMS[kind]
    value = int(value)
    x = cls.values.get(value)
    return cls(value) if x is None else x


def member(kind):
    cls = ENUMS[kind]

    def check(x):
        if not isinstance(x, cls):
            refuse(x, kind)
        return x if x.name is not None else named(kind, x)

    return check


# Hashes


def _digest(name, size):
    class digest:
        __slots__ = ("_b",)

        def __init__(self, *value):
            if not value:
                self._b = bytes(size)
                return
            if len(value) > 1:
                refuse(value[1], "nothing")
            x = value[0]
            if isinstance(x, str):
                deprecated(name + "('str') is deprecated")
                x = x.encode()
            elif isinstance(x, (bytes, bytearray)):
                x = bytes(x)
            else:
                refuse(x, "bytes")
            if len(x) < size:
                raise ValueError("short hash length")
            if len(x) > size:
                deprecated("long hash length. this will work, but is deprecated")
            self._b = x[:size]

        def __eq__(self, other):
            return self._b == other._b if isinstance(other, digest) else NotImplemented

        def __ne__(self, other):
            return self._b != other._b if isinstance(other, digest) else NotImplemented

        def __lt__(self, other):
            return self._b < other._b if isinstance(other, digest) else NotImplemented

        def __hash__(self):
            return hash_of(self._b)

        def __str__(self):
            return self._b.hex()

        def clear(self):
            self._b = bytes(size)

        def is_all_zeros(self):
            return not any(self._b)

        def to_string(self):
            return self._b

        def to_bytes(self):
            return self._b

        def __copy__(self):
            return digest(self._b)

    digest.__name__ = digest.__qualname__ = name
    digest.__module__ = "libtorrent"
    return digest


def hash_of(b):
    """The first eight bytes as C++ gives them, which Python may shorten once more."""
    return int.from_bytes(b[:8], "little", signed=True)


sha1_hash = _digest("sha1_hash", 20)
sha256_hash = _digest("sha256_hash", 32)
peer_id = sha1_hash


class info_hash_t:
    def __init__(self, *hashes):
        kinds = tuple(type(h) for h in hashes)
        if kinds not in ((), (_sha1,), (_sha256,), (_sha1, _sha256)):
            refuse(hashes, "a sha1_hash, a sha256_hash or both")
        self._v1, self._v2 = _sha1(), _sha256()
        for h in hashes:
            if type(h) is _sha1:
                self._v1 = _sha1(h._b)
            else:
                self._v2 = _sha256(h._b)

    v1 = property(lambda self: self._v1)
    v2 = property(lambda self: self._v2)

    def has_v1(self):
        return not self._v1.is_all_zeros()

    def has_v2(self):
        return not self._v2.is_all_zeros()

    def has(self, version, /):
        member("protocol_version")(version)
        return self.has_v2() if version == 1 else self.has_v1()

    def get(self, version, /):
        member("protocol_version")(version)
        return _sha1(self._v2._b[:20]) if version == 1 else _sha1(self._v1._b)

    def get_best(self):
        return _sha1(self._v2._b[:20]) if self.has_v2() else _sha1(self._v1._b)

    def _key(self):
        return (self._v1._b, self._v2._b)

    def __eq__(self, other):
        return self._key() == other._key() if isinstance(other, info_hash_t) else NotImplemented

    def __ne__(self, other):
        return self._key() != other._key() if isinstance(other, info_hash_t) else NotImplemented

    def __lt__(self, other):
        return self._key() < other._key() if isinstance(other, info_hash_t) else NotImplemented

    def __hash__(self):
        return hash_of(self._v1._b) ^ hash_of(self._v2._b)

    def _wire(self):
        return [self._v1._b if self.has_v1() else b"", self._v2._b if self.has_v2() else b""]


_sha1, _sha256 = sha1_hash, sha256_hash


def info_hash_from(wire):
    h = info_hash_t()
    if wire:
        if wire[0]:
            h._v1 = _sha1(wire[0])
        if wire[1]:
            h._v2 = _sha256(wire[1])
    return h


# Errors

# What each category is called by C++, where that differs from btorrent's name for it.
_CATEGORY_NAMES = {}


def _windows_message(value):
    """What Windows says of one of its numbers, without the full stop, as libtorrent gives it."""
    import ctypes

    # Asked for 0, FormatError tells of the last error that anything had.
    if value == 0:
        return "The operation completed successfully"
    said = ctypes.FormatError(value)
    return "Unknown error (%d)" % value if said == "<no description>" else said.rstrip("\r\n").removesuffix(".")


class error_category:
    def __init__(self, *_):
        raise RuntimeError("This class cannot be instantiated from Python")

    def name(self):
        return self._name

    def message(self, value, /):
        value = i32(value)
        if self._name == "system" and sys.platform == "win32":
            return _windows_message(value)
        if self._name in ("system", "generic"):
            return os.strerror(value)
        if self._name == "asio.misc":
            return {1: "Already open", 2: "End of file", 3: "Element not found", 4: "The descriptor does not fit into the select call's fd_set"}.get(value, "asio.misc error")
        rest, known = _tables.MESSAGES.get(self._name, ("", {}))
        return known[value] if value in known else rest.replace("%d", str(value))

    def __eq__(self, other):
        return self._name == other._name if isinstance(other, error_category) else NotImplemented

    def __ne__(self, other):
        return self._name != other._name if isinstance(other, error_category) else NotImplemented

    def __lt__(self, other):
        return self._name < other._name if isinstance(other, error_category) else NotImplemented

    def __hash__(self):
        return hash(self._name)


_categories = {}


def category(name):
    if name not in _categories:
        c = object.__new__(error_category)
        c._name = name
        _categories[name] = c
    return _categories[name]


def generic_category():
    return category("generic")


def system_category():
    return category("system")


def libtorrent_category():
    return category("libtorrent")


def upnp_category():
    return category("upnp")


def http_category():
    return category("http")


def socks_category():
    return category("socks")


def bdecode_category():
    return category("bdecode")


def i2p_category():
    return category("i2p error")


_PICKLED = {"http error": "http", "UPnP error": "upnp", "bdecode error": "bdecode", "asio.addinfo": "asio.addrinfo"}


class error_code:
    __safe_for_unpickling__ = True

    def __init__(self, *given):
        self._message = None
        if not given:
            self._value, self._category = 0, system_category()
        elif len(given) == 2:
            self.assign(*given)
        else:
            refuse(given[0], "int and error_category")

    def message(self):
        if self._message is not None:
            return self._message
        return self._category.message(self._value)

    def value(self):
        return self._value

    def clear(self):
        self._value, self._category, self._message = 0, system_category(), None

    def category(self):
        return self._category

    def assign(self, value, category, /):
        self._value, self._category, self._message = i32(value), instance(error_category)(category), None

    def __getinitargs__(self):
        return ()

    def __getstate__(self):
        return (self._value, self._category._name)

    def __setstate__(self, state):
        if not isinstance(state, tuple):
            refuse(state, "tuple")
        if len(state) != 2:
            raise ValueError("expected 2-item tuple in call to __setstate__; got %s" % state)
        self.assign(state[0], category(_PICKLED.get(state[1], state[1])))

    def __reduce__(self):
        return (error_code, (), self.__getstate__())


def error_from(fault):
    """An error_code from what btorrent says went wrong."""
    e = error_code()
    if fault is not None:
        e._value = fault.code
        e._category = category(fault.category.decode())
        e._message = fault.message.decode("utf-8", "replace")
    return e


# Bencoding


def _entry(x, level):
    """The bytes of a value, as libtorrent makes them of whatever it is given."""
    if isinstance(x, dict):
        items = {}
        for k, v in x.items():
            key = bytes(k) if isinstance(k, (bytes, bytearray)) else None
            if key is None:
                if not isinstance(k, str):
                    raise TypeError("No registered converter was able to produce a C++ rvalue of type std::string from this Python object of type " + type(k).__name__)
                key = k.encode()
            items.setdefault(key, _entry(v, level))
        return b"d" + b"".join(b"%d:%b%b" % (len(k), k, items[k]) for k in sorted(items)) + b"e"
    if isinstance(x, list):
        return b"l" + b"".join([_entry(y, level) for y in x]) + b"e"
    if isinstance(x, (bytes, bytearray)):
        return b"%d:%b" % (len(x), bytes(x))
    if isinstance(x, str):
        warnings.warn(_ODD_ENTRY, DeprecationWarning, stacklevel=level)
        x = x.encode()
        return b"%d:%b" % (len(x), x)
    if isinstance(x, int):
        return b"i%de" % i64(x)
    if isinstance(x, tuple):
        return bytes(i32(y) & 0xFF for y in x)
    warnings.warn(_ODD_ENTRY, DeprecationWarning, stacklevel=level)
    return b"0:"


_ODD_ENTRY = "constructing a bencode entry from anything but int, dict, list, bytes and int-tuple is deprecated"


def bencode(entry, /):
    return _entry(entry, 3)


def bdecode(data, /):
    return parse(raw(data))


def parse(b):
    call("check", b)
    return _in_order(decode(b))


def _in_order(x):
    """A decoded value as libtorrent hands it over: keys in order, and 0 for a number too big for it."""
    if isinstance(x, dict):
        return {k: _in_order(x[k]) for k in sorted(x)}
    if isinstance(x, list):
        return [_in_order(y) for y in x]
    return 0 if isinstance(x, int) and not -_I64 < x < _I64 else x


def preformatted(b):
    """Bytes that are bencoded already, as libtorrent hands them over inside an entry."""
    return tuple(x - 256 if x > 127 else x for x in b)


# Files


def _split(path):
    head, _, leaf = path.rpartition(b"/")
    return head, leaf


def _join(a, b):
    if not a or a == b".":
        return b
    if not b or b == b".":
        return a
    return a + b if a.endswith(b"/") else a + b"/" + b


def _below(folder, path):
    """A file's path as the system writes it, below a folder that is left as it was given."""
    if not WINDOWS or not folder or folder == b".":
        return _join(folder, native(path))
    return folder + (b"" if folder.endswith((b"/", b"\\")) else b"\\") + native(path)


class _File:
    __slots__ = ("folder", "leaf", "rooted", "absolute", "size", "offset", "flags", "mtime", "link", "root")

    def copy(self):
        f = _File()
        for k in _File.__slots__:
            setattr(f, k, getattr(self, k))
        return f


_NO_ROOT = bytes(32)
PAD, HIDDEN, EXECUTABLE, SYMLINK = 1, 2, 4, 8


class file_storage:
    def __init__(self):
        self._name = b""
        self._files = []
        self._piece_length = 0
        self._num_pieces = 0
        self._total = 0

    def _copy(self):
        fs = file_storage()
        fs.__dict__.update(self.__dict__)
        fs._files = [f.copy() for f in self._files]
        return fs

    def _at(self, i):
        i = index(i)
        if i < 0 or i >= len(self._files):
            raise IndexError("invalid file index")
        return self._files[i]

    def _piece(self, i):
        i = index(i)
        if i < 0 or i >= self._num_pieces:
            raise IndexError("invalid piece index")
        return i

    def _place(self, f, path):
        """Puts a file where `path` says, below the torrent's folder if it begins with it."""
        f.absolute = _is_whole(path)
        if f.absolute:
            f.folder, f.leaf, f.rooted = b"", path, False
            return
        folder, f.leaf = _split(path)
        top, _, rest = folder.partition(b"/")
        f.rooted = bool(folder) and top == self._name
        f.folder = rest if f.rooted else folder

    def _add(self, path, size, flag, mtime, link, root=_NO_ROOT):
        if size < 0:
            raise RuntimeError("invalid file size")
        if b"/" not in path:
            self._name = path
        elif not self._files:
            self._name = path.partition(b"/")[0]
        f = _File()
        self._place(f, path)
        f.size, f.offset, f.flags, f.mtime, f.link, f.root = size, self._total, flag & 15, mtime, link, root
        self._total += size
        self._files.append(f)

    def add_file(self, path, size=None, flags=0, mtime=0, linkpath=""):
        if size is None:
            entry = path
            if not isinstance(entry, file_entry):
                refuse(entry, "file_entry")
            deprecated("this overload of add_file() is deprecated")
            self._add(file_of(entry.path), entry._size, 0, entry.mtime, file_of(entry.symlink_path))
            return
        if isinstance(path, (bytes, bytearray)) or isinstance(linkpath, (bytes, bytearray)):
            deprecated("add_file with bytes is deprecated")
        path = file_of(bytes(path) if isinstance(path, bytearray) else path)
        link = file_of(bytes(linkpath) if isinstance(linkpath, bytearray) else linkpath)
        self._add(path, i64(size), _flags(flags), i64(mtime), link)

    def is_valid(self):
        return self._piece_length > 0

    def num_files(self):
        return len(self._files)

    def _path(self, f):
        if f.absolute:
            return f.leaf
        inner = _join(f.folder, f.leaf)
        return _join(self._name, inner) if f.rooted else inner

    def _shown(self, f, save=b""):
        return path_text(native(f.leaf) if f.absolute else _below(save, self._path(f)))

    def file_path(self, idx, save_path=""):
        # A name that is not UTF-8 fails here, as a test of libtorrent's wants it. A save path need not be.
        f = self._at(idx)
        self._path(f).decode()
        return self._shown(f, path_of(save_path))

    def file_name(self, i, /):
        return native(self._at(i).leaf).decode()

    def file_size(self, i, /):
        return self._at(i).size

    def file_offset(self, i, /):
        return self._at(i).offset

    def file_flags(self, i, /):
        return self._at(i).flags

    def file_absolute_path(self, i, /):
        return self._at(i).absolute

    def symlink(self, i, /):
        f = self._at(i)
        return native(_join(self._name, f.link)).decode() if f.link else ""

    def hash(self, i, /):
        self._at(i)
        return sha1_hash()

    def root(self, i, /):
        return sha256_hash(self._at(i).root)

    def file_index_for_root(self, root, /):
        root = instance(sha256_hash)(root)
        for i, f in enumerate(self._files):
            if f.root == root._b:
                return i
        return -1

    def file_index_at_offset(self, offset, /):
        offset = i64(offset)
        found = 0
        for i, f in enumerate(self._files):
            if f.offset > offset:
                break
            if f.size or i == 0:
                found = i
        return found

    def piece_index_at_file(self, i, /):
        return self._at(i).offset // self._piece_length if self._piece_length else 0

    def file_index_at_piece(self, i, /):
        return self.file_index_at_offset(self._piece(i) * self._piece_length)

    def last_file_index_at_piece(self, i, /):
        i = self._piece(i)
        return self.file_index_at_offset(i * self._piece_length + max(self._size_of(i), 1) - 1)

    def v2(self):
        return any(f.root != _NO_ROOT for f in self._files)

    def total_size(self):
        return self._total

    def size_on_disk(self):
        return sum(f.size for f in self._files if not f.flags & PAD)

    def set_num_pieces(self, n, /):
        self._num_pieces = i32(n)

    def num_pieces(self):
        return self._num_pieces

    def set_piece_length(self, n, /):
        self._piece_length = i32(n)

    def piece_length(self):
        return self._piece_length

    def _size_of(self, i):
        return self._total - i * self._piece_length if i == self._num_pieces - 1 else self._piece_length

    def piece_size(self, i, /):
        return self._size_of(self._piece(i))

    def set_name(self, name, /):
        if isinstance(name, (bytes, bytearray)):
            deprecated("set_name with bytes is deprecated")
        self._name = bytes(name) if isinstance(name, bytearray) else path_of(name)

    def rename_file(self, i, path, /):
        deprecated("rename_file() is deprecated")
        if isinstance(path, (bytes, bytearray)):
            deprecated("rename_file with bytes is deprecated")
        self._rename(i, file_of(bytes(path) if isinstance(path, bytearray) else path))

    def _rename(self, i, path):
        self._place(self._at(i), path)

    def name(self):
        return self._name.decode()

    def _slices(self, piece, offset, size):
        out = []
        at = piece * self._piece_length + offset
        for i, f in enumerate(self._files):
            if size <= 0:
                break
            if f.size == 0 or f.offset + f.size <= at:
                continue
            n = min(f.offset + f.size - at, size)
            s = file_slice()
            s._file, s._offset, s._size = i, at - f.offset, n
            out.append(s)
            at += n
            size -= n
        return out

    def _range(self, i, offset, size):
        r = peer_request()
        if not self._piece_length:
            return r
        f = self._at(i)
        at = f.offset + offset
        if at >= self._total:
            r._piece = self._num_pieces
            return r
        r._piece, r._start = divmod(at, self._piece_length)
        r._length = min(size, self._total - at)
        return r


_flags = flags


def layout_from(wire):
    """The files of a torrent from btorrent's FileLayout."""
    fs = file_storage()
    fs._name = wire.name
    for f in wire.files:
        flag = f.pad * PAD | f.hidden * HIDDEN | f.executable * EXECUTABLE | (SYMLINK if f.symlink is not None else 0)
        link = f.symlink or b""
        if link.startswith(wire.name + b"/"):
            link = link[len(wire.name) + 1 :]
        item = _File()
        fs._place(item, f.path)
        item.size, item.offset, item.flags, item.mtime, item.link, item.root = f.size, f.offset, flag, f.modified, link, f.root or _NO_ROOT
        fs._files.append(item)
    fs._total = wire.total
    fs._piece_length = wire.piece_length
    fs._num_pieces = -(-wire.total // wire.piece_length) if wire.piece_length else 0
    return fs


class file_slice:
    def __init__(self):
        self._file = self._offset = self._size = 0

    file_index = property(lambda self: self._file)
    offset = property(lambda self: self._offset, lambda self, x: setattr(self, "_offset", i64(x)))
    size = property(lambda self: self._size, lambda self, x: setattr(self, "_size", i64(x)))


class peer_request:
    def __init__(self):
        self._piece = self._start = self._length = 0

    piece = property(lambda self: self._piece)
    start = property(lambda self: self._start)
    length = property(lambda self: self._length)

    def __eq__(self, other):
        if not isinstance(other, peer_request):
            return NotImplemented
        return (self._piece, self._start, self._length) == (other._piece, other._start, other._length)

    __hash__ = object.__hash__


def request_from(wire):
    r = peer_request()
    r._piece, r._start, r._length = wire.piece, wire.start, wire.length
    return r


class file_entry:
    def __init__(self):
        deprecated("file_entry is deprecated")
        self._fill()

    def _fill(self):
        self.path = ""
        self.symlink_path = ""
        self.filehash = sha1_hash()
        self.mtime = 0
        self._size = self._offset = self._flag = 0

    def _read(name, get):
        def read(self):
            deprecated("file_entry is deprecated")
            return get(self)

        return property(read)

    pad_file = _read("pad_file", lambda self: bool(self._flag & PAD))
    executable_attribute = _read("executable_attribute", lambda self: bool(self._flag & EXECUTABLE))
    hidden_attribute = _read("hidden_attribute", lambda self: bool(self._flag & HIDDEN))
    symlink_attribute = _read("symlink_attribute", lambda self: bool(self._flag & SYMLINK))
    offset = _read("offset", lambda self: self._offset)
    size = _read("size", lambda self: self._size)
    del _read


def file_entry_at(fs, i):
    f = fs._at(i)
    e = object.__new__(file_entry)
    e._fill()
    e.path = fs._shown(f)
    e.symlink_path = fs.symlink(i)
    e.mtime = f.mtime
    e._size, e._offset, e._flag = f.size, f.offset, f.flags
    return e


index_ = index


class renamed_files:
    """New names for files of a torrent, apart from the list of files itself."""

    def __init__(self):
        self._names = {}

    def _file(self, fs, i):
        instance(file_storage)(fs)
        f = fs._at(i)
        path = self._names.get(index(i))
        if path is None:
            return f
        f = f.copy()
        fs._place(f, path)
        return f

    def file_path(self, fs, index, save_path=""):
        return fs._shown(self._file(fs, index), path_of(save_path))

    def file_name(self, fs, index):
        return path_text(_split(self._file(fs, index).leaf)[1])

    def file_absolute_path(self, fs, index):
        return self._file(fs, index).absolute

    def rename_file(self, fs, index, new_filename):
        instance(file_storage)(fs)
        self._names[index_(index)] = file_of(new_filename)

    def import_filenames(self, fs, filenames):
        instance(file_storage)(fs)
        self._names.update((k, v) for k, v in mapped(index, file_of)(filenames).items() if 0 <= k < len(fs._files))

    def export_filenames(self, fs, /):
        instance(file_storage)(fs)
        return {k: file_text(v) for k, v in sorted(self._names.items())}


class filenames:
    """A torrent's files under their new names."""

    def __init__(self, fs, renamed, /):
        self._fs = instance(file_storage)(fs)
        self._renamed = instance(renamed_files)(renamed)

    def file_flags(self, index):
        return self._fs.file_flags(index)

    def file_size(self, index):
        return self._fs.file_size(index)

    def file_offset(self, index):
        return self._fs.file_offset(index)

    def file_path(self, index, save_path=""):
        return self._renamed.file_path(self._fs, index, save_path)

    def file_name(self, index):
        return self._renamed.file_name(self._fs, index)

    def file_absolute_path(self, index):
        return self._renamed.file_absolute_path(self._fs, index)

    def symlink(self, index):
        return self._fs.symlink(index)

    def root(self, index):
        return self._fs.root(index)

    def num_files(self):
        return self._fs.num_files()

    def num_pieces(self):
        return self._fs.num_pieces()

    def piece_length(self):
        return self._fs.piece_length()


# Trackers


class announce_entry:
    def __init__(self, url, /):
        self._url = string(url)
        self._id = b""
        self._tier = 0
        self._fail_limit = 0
        self._source = 0
        self._verified = False

    def _text(name):
        return lambda self: getattr(self, name).decode()

    url = property(_text("_url"), lambda self, x: setattr(self, "_url", string(x)))
    trackerid = property(_text("_id"))
    tier = property(lambda self: self._tier, lambda self, x: setattr(self, "_tier", u8(x)))
    fail_limit = property(lambda self: self._fail_limit, lambda self, x: setattr(self, "_fail_limit", u8(x)))
    source = property(lambda self: self._source)
    verified = property(lambda self: self._verified)
    del _text

    @depr
    def reset(self):
        pass

    @depr
    def trim(self):
        self._url = self._url.lstrip(b" \t\n\v\f\r")

    def _wire(self):
        return [self._url, self._tier, self._id, self._fail_limit]


def tracker_from(wire, source=0):
    t = announce_entry(wire.url)
    t._tier, t._id, t._fail_limit, t._source = wire.tier, wire.tracker_id, wire.fail_limit, source
    return t


# Torrent files

_LIMITS = {"max_buffer_size": 10000000, "max_pieces": 0x200000, "max_decode_depth": 100, "max_decode_tokens": 3000000}


def limits_from(given):
    if not isinstance(given, dict):
        refuse(given, "dict")
    found = dict(_LIMITS)
    for k, v in given.items():
        k = string(k).decode()
        if k in found:
            found[k] = max(i32(v), 0)
    return list(found.values())


_NO_LIMITS = list(_LIMITS.values())


def read_file(name):
    try:
        with open(name, "rb") as f:
            return f.read()
    except OSError as e:
        raise _system_error(os.strerror(e.errno), "generic", e.errno) from None


_read_metainfo = _native.reader("Metainfo")
_meta_names = [n for n, _ in _native._wire.STRUCTS["Metainfo"]]


class _seed(dict):
    """A web seed that was set without a login. It stays as it was set, and has an empty login for who asks."""

    def __missing__(self, key):
        if key == "auth":
            return ""
        raise KeyError(key)


class torrent_info:
    def __init__(self, info, limits=None, /):
        if isinstance(info, torrent_info):
            if limits is not None:
                refuse(limits, "nothing")
            self._become(info)
            return
        if isinstance(info, (info_hash_t, sha1_hash, sha256_hash)):
            if limits is not None:
                refuse(limits, "nothing")
            self._bare(info if isinstance(info, info_hash_t) else info_hash_t(info))
            return
        bounds = _NO_LIMITS if limits is None else limits_from(limits)
        if isinstance(info, dict):
            b = _entry(info, 3)
        elif isinstance(info, (bytes, bytearray)):
            b = bytes(info)
        elif isinstance(info, str):
            b = read_file(info)
        else:
            refuse(info, "dict, bytes, str or a hash")
        self._read(b, bounds)

    def _bare(self, hashes):
        self._wire = None
        self._meta = None
        self._hashes = info_hash_t(hashes._v1, hashes._v2)
        self._orig = file_storage()
        self._files = self._orig
        self._trackers, self._seeds, self._scripts, self._nodes = [], [], [], []
        self._comment = self._creator = b""
        self._created = 0
        self._collections = []

    def _become(self, other):
        self.__dict__.update(other.__dict__)
        self._files = other._files._copy() if other._files is not other._orig else other._orig
        for k in ("_trackers", "_seeds", "_scripts", "_nodes", "_collections"):
            setattr(self, k, list(getattr(other, k)))

    def _read(self, b, limits):
        wire = call("read_torrent", limits, b)
        self._from(wire[1][0], b)
        self._scripts = list(wire[_ADD.index("http_seeds")])

    def _from(self, wire, source=None):
        meta = _read_metainfo(wire)
        self._bare(info_hash_from(meta.info_hash))
        self._wire, self._meta = wire, meta
        self._orig = self._files = layout_from(meta.layout)
        self._trackers = [tracker_from(t) for t in meta.trackers]
        self._seeds = [(u, b"", []) for u in meta.web_seeds]
        self._nodes = list(meta.dht_nodes)
        self._comment, self._creator, self._created = meta.comment, meta.created_by, meta.created
        self._collections = meta.collections
        if source is not None:
            top = decode(source)
            named = []
            for d in (decode(meta.info), top):
                found = d.get(b"collections")
                named += [x for x in found if isinstance(x, bytes)] if isinstance(found, list) else []
            self._collections = named

    def _to_wire(self):
        """btorrent's Metainfo with what has been changed here."""
        w = list(self._wire)
        w[_meta_names.index("trackers")] = [t._wire() for t in self._trackers]
        w[_meta_names.index("web_seeds")] = [u for u, _, _ in self._seeds]
        w[_meta_names.index("dht_nodes")] = [list(n) for n in self._nodes]
        return w

    def _renames(self):
        if self._files is self._orig:
            return {}
        a, b = self._orig, self._files
        return {i: b._path(y) for i, (x, y) in enumerate(zip(a._files, b._files)) if a._path(x) != b._path(y)}

    def _own_files(self):
        if self._files is self._orig:
            self._files = self._orig._copy()
        return self._files

    def add_tracker(self, url, tier=0, source=None):
        t = announce_entry(string(url))
        t._tier = i32(tier) & 0xFF
        t._source = int(ENUMS["tracker_source"].source_client if source is None else member("tracker_source")(source))
        if any(x._url == t._url for x in self._trackers):
            return
        self._trackers.append(t)
        self._trackers.sort(key=lambda x: x._tier)

    def add_url_seed(self, url, extern_auth="", extra_headers=[]):
        self._seeds.append((string(url), string(extern_auth), listed(pair(string, string))(extra_headers)))

    @depr
    def add_http_seed(self, url, extern_auth="", extra_headers=[]):
        string(extern_auth), listed(pair(string, string))(extra_headers)
        self._scripts.append(string(url))

    def web_seeds(self):
        deprecated("web_seeds() is deprecated")
        return [_seed(url=u.decode()) if a is None else {"url": u.decode(), "auth": a.decode()} for u, a, _ in self._seeds]

    def set_web_seeds(self, seeds, /):
        deprecated("set_web_seeds is deprecated")
        if not isinstance(seeds, list):
            refuse(seeds, "list")
        self._seeds = [(string(s["url"]), string(s["auth"]) if "auth" in s else None, []) for s in seeds]

    def name(self):
        return self._files.name()

    def comment(self):
        return self._comment.decode()

    def creator(self):
        return self._creator.decode()

    def creation_date(self):
        return self._created

    def total_size(self):
        return self._orig.total_size()

    def size_on_disk(self):
        return self._orig.size_on_disk()

    def piece_length(self):
        return self._orig.piece_length()

    def num_pieces(self):
        return self._orig.num_pieces()

    def piece_size(self, i, /):
        return self._orig.piece_size(i)

    def num_files(self):
        return self._files.num_files()

    def info_hash(self):
        return self._hashes.get_best()

    def info_hashes(self):
        return self._hashes

    def hash_for_piece(self, i, /):
        i = index(i)
        if i < 0 or i >= self.num_pieces():
            raise IndexError("piece index out of range")
        at = self._meta.pieces_at
        if at is None:
            return bytes(20)
        return self._meta.info[at + 20 * i : at + 20 * i + 20]

    @depr
    def merkle_tree(self):
        deprecated("get_merkle_tree is deprecated", 4)
        return []

    @depr
    def set_merkle_tree(self, hashes, /):
        deprecated("set_merkle_tree is deprecated", 4)
        if not isinstance(hashes, list):
            refuse(hashes, "list")
        if [raw(h) for h in hashes]:
            raise ValueError("invalid size of merkle tree hashes")

    def similar_torrents(self):
        return [info_hash_from(h).get_best() for h in self._meta.similar] if self._meta else []

    def collections(self):
        return [c.decode() for c in self._collections]

    def ssl_cert(self):
        return self._meta.ssl_cert.decode() if self._meta else ""

    def layout(self):
        return self._orig

    @depr
    def rename_file(self, i, name, /):
        self._own_files()._rename(i, file_of(name))

    @depr
    def remap_files(self, fs, /):
        fs = instance(file_storage)(fs)
        if fs.total_size() != self._orig.total_size():
            return
        fs = fs._copy()
        fs._piece_length, fs._num_pieces = self._orig._piece_length, self._orig._num_pieces
        self._files = fs

    @depr
    def files(self):
        return self._files

    @depr
    def orig_files(self):
        return self._orig

    def is_valid(self):
        return self._orig.is_valid()

    def priv(self):
        return bool(self._meta and self._meta.private)

    def is_i2p(self):
        for t in self._trackers:
            host = t._url.partition(b"://")[2].partition(b"/")[0].partition(b":")[0]
            if host.endswith(b".i2p"):
                return True
        return False

    @depr
    def is_merkle_torrent(self):
        return False

    def trackers(self):
        deprecated("trackers() is deprecated")
        return iter(self._trackers)

    def add_node(self, host, port, /):
        deprecated("add_node() is deprecated")
        self._nodes.append((string(host), i32(port)))

    def nodes(self):
        deprecated("nodes() is deprecated")
        return [(h.decode(), p) for h, p in self._nodes]

    @depr
    def metadata(self):
        return self.info_section()

    @depr
    def metadata_size(self):
        return len(self.info_section())

    def info_section(self):
        return self._meta.info if self._meta else b""

    def map_block(self, piece, offset, size, /):
        return self._files._slices(index(piece), i64(offset), i32(size))

    def map_file(self, file, offset, size, /):
        return self._files._range(index(file), i64(offset), i32(size))


# What a torrent is added with

TORRENT_FLAGS = {
    "seed_mode": 0, "upload_mode": 1, "share_mode": 2, "apply_ip_filter": 3, "paused": 4, "auto_managed": 5,
    "duplicate_is_error": 6, "update_subscribe": 7, "super_seeding": 8, "sequential_download": 9, "stop_when_ready": 10,
    "need_save_resume": 13, "disable_dht": 19, "disable_lsd": 20, "disable_pex": 21, "no_verify_files": 22,
    "default_dont_download": 23, "i2p_torrent": 24, "disable_v1_hashes": 25,
}
_FLAG_BITS = [1 << TORRENT_FLAGS[n] for n, _ in _native._wire.STRUCTS["TorrentFlags"]]
OVERRIDE_TRACKERS, OVERRIDE_WEB_SEEDS, _NEED_SAVE = 1 << 11, 1 << 12, 1 << 13


def flags_to_wire(x):
    return [1 if x & b else 0 for b in _FLAG_BITS]


def flags_from(wire):
    values = wire.__dict__.values() if isinstance(wire, _native.Struct) else wire
    return sum(b for b, on in zip(_FLAG_BITS, values) if on)


def _keep(x):
    return x


def _words(x):
    return x.decode()


def _word_list(x):
    return [y.decode() for y in x]


_bits = listed(truth)
_strings = (listed(string), _word_list, list)
_numbers = (listed(index), list, list)
_peers = (listed(endpoint), list, list)
_text = (string, _words, bytes)
_path = (path_of, path_text, bytes)
_int = (i32, _keep, int)
_long = (i64, _keep, int)

# How each field of add_torrent_params is checked, given back, and made at first.
_PARAMS = {
    "version": _int, "ti": None, "trackers": _strings, "tracker_tiers": (listed(i32), list, list),
    "dht_nodes": (listed(pair(string, i32)), lambda x: [(h.decode(), p) for h, p in x], list),
    "name": _text, "save_path": _path, "part_file_dir": _path, "storage_mode": (member("storage_mode_t"), _keep, None),
    "file_priorities": _numbers, "trackerid": _text, "flags": (flags, _keep, None),
    "max_uploads": _int, "max_connections": _int, "upload_limit": _int, "download_limit": _int,
    "total_uploaded": _long, "total_downloaded": _long, "active_time": _int, "finished_time": _int, "seeding_time": _int,
    "added_time": _long, "completed_time": _long, "last_seen_complete": _long, "last_download": _long, "last_upload": _long,
    "num_complete": _int, "num_incomplete": _int, "num_downloaded": _int,
    "info_hash": (instance(sha1_hash), _keep, sha1_hash), "info_hashes": (instance(info_hash_t), _keep, info_hash_t),
    "http_seeds": _strings, "url_seeds": _strings, "peers": _peers, "banned_peers": _peers,
    "unfinished_pieces": (mapped(index, _bits), lambda x: {k: list(v) for k, v in x.items()}, dict),
    "have_pieces": (_bits, list, list), "verified_pieces": (_bits, list, list), "piece_priorities": _numbers,
    "merkle_tree": (listed(instance(sha1_hash)), list, list),
    "renamed_files": (mapped(index, file_of), lambda x: {k: file_text(v) for k, v in x.items()}, dict),
    "comment": _text, "created_by": _text, "creation_date": _long, "root_certificate": _text,
}
_FIRST = {
    "version": 20102, "max_uploads": -1, "max_connections": -1, "upload_limit": -1, "download_limit": -1,
    "num_complete": -1, "num_incomplete": -1, "num_downloaded": -1,
}


class add_torrent_params:
    def __init__(self):
        for name, how in _PARAMS.items():
            if how is not None and how[2] is not None:
                self.__dict__["_" + name] = _FIRST[name] if name in _FIRST else how[2]()
        self._ti = None
        self._flags = _tables.FLAGS["torrent_flags"]["default_flags"]
        self._storage_mode = ENUMS["storage_mode_t"].storage_mode_sparse
        self._trees = []

    def _copy(self):
        p = add_torrent_params()
        p.__dict__.update(self.__dict__)
        return p


def _field(name, how):
    slot = "_" + name
    check, show, _ = how
    old = name in ("http_seeds", "info_hash", "merkle_tree")

    def get(self):
        if old:
            deprecated(name + " is deprecated")
        return show(self.__dict__[slot])

    def put(self, x):
        if old:
            deprecated(name + " is deprecated")
        elif name in ("name", "trackerid") and isinstance(x, bytes):
            deprecated(name + " as bytes is deprecated")
        self.__dict__[slot] = check(x)

    return property(get, put)


def _set_ti(self, x):
    if x is not None and not isinstance(x, torrent_info):
        refuse(x, "torrent_info")
    self._ti = x


for _name, _how in _PARAMS.items():
    setattr(add_torrent_params, _name, property(lambda self: self._ti, _set_ti) if _how is None else _field(_name, _how))

_ADD = [n for n, _ in _native._wire.STRUCTS["AddTorrent"]]
_read_add = _native.reader("AddTorrent")


def params_to_wire(p):
    """An add_torrent_params as btorrent's AddTorrent."""
    hashes = p._info_hashes
    if not hashes.has_v1() and not hashes.has_v2():
        hashes = p._ti._hashes if p._ti is not None else info_hash_t(p._info_hash)
    known = hashes.has_v1() or hashes.has_v2()
    tiers = p._tracker_tiers
    trackers, tier = [], 0
    for i, url in enumerate(p._trackers):
        tier = tiers[i] if i < len(tiers) else tier
        trackers.append([url, max(0, min(tier, 255)), b"", 0])
    ti = p._ti
    renamed = dict(ti._renames()) if ti is not None else {}
    renamed.update(p._renamed_files)
    level = lambda x: [max(0, min(x, 7))]
    w = {
        "info_hash": [hashes._wire()] if known else [],
        "metainfo": [ti._to_wire()] if ti is not None and ti._wire is not None else [],
        "name": p._name, "save_path": p._save_path, "part_file_dir": p._part_file_dir, "storage": int(p._storage_mode),
        "flags": flags_to_wire(p._flags), "trackers": trackers, "web_seeds": p._url_seeds, "http_seeds": p._http_seeds + (ti._scripts if ti is not None else []),
        "dht_nodes": [[h, port] for h, port in p._dht_nodes if 0 <= port < 65536],
        "peers": [list(e) for e in p._peers], "banned_peers": [list(e) for e in p._banned_peers],
        "file_priorities": [level(x) for x in p._file_priorities], "piece_priorities": [level(x) for x in p._piece_priorities],
        "renamed_files": [[i, renamed[i]] for i in sorted(renamed) if i >= 0],
        "max_uploads": p._max_uploads, "max_connections": p._max_connections,
        "upload_limit": p._upload_limit, "download_limit": p._download_limit,
        "total_uploaded": max(p._total_uploaded, 0), "total_downloaded": max(p._total_downloaded, 0),
        "active_seconds": max(p._active_time, 0), "finished_seconds": max(p._finished_time, 0), "seeding_seconds": max(p._seeding_time, 0),
        "added_time": p._added_time, "completed_time": p._completed_time, "last_seen_complete": p._last_seen_complete,
        "last_download": p._last_download, "last_upload": p._last_upload,
        "have_pieces": [_native.bits(p._have_pieces)] if p._have_pieces else [],
        "verified_pieces": [_native.bits(p._verified_pieces)] if p._verified_pieces else [],
        "partial_pieces": [[i, _native.bits(p._unfinished_pieces[i])] for i in sorted(p._unfinished_pieces) if i >= 0],
        "trees": p._trees, "replaces_trackers": 1 if p._flags & OVERRIDE_TRACKERS else 0,
        "replaces_web_seeds": 1 if p._flags & OVERRIDE_WEB_SEEDS else 0, "root_certificate": p._root_certificate,
        "comment": p._comment, "created_by": p._created_by, "created": p._creation_date,
        "tracker_complete": p._num_complete, "tracker_incomplete": p._num_incomplete, "tracker_downloaded": p._num_downloaded, "tracker_id": p._trackerid,
    }
    return [w[n] for n in _ADD]


def params_from(wire, resumed=False):
    a = _read_add(wire)
    p = add_torrent_params()
    p._info_hashes = info_hash_from(a.info_hash)
    p._info_hash = p._info_hashes.get_best()
    trackers, seeds, nodes = list(a.trackers), list(a.web_seeds), list(a.dht_nodes)
    if a.metainfo is not None:
        ti = object.__new__(torrent_info)
        ti._from(wire[_ADD.index("metainfo")][0])
        if not a.replaces_trackers:
            trackers = a.metainfo.trackers + trackers
        if not a.replaces_web_seeds:
            seeds = a.metainfo.web_seeds + seeds
        nodes = a.metainfo.dht_nodes + nodes
        ti._trackers, ti._seeds, ti._nodes, ti._comment, ti._creator, ti._created = [], [], [], b"", b"", 0
        p._ti = ti
    p._trackers = [t.url for t in trackers]
    p._tracker_tiers = [t.tier for t in trackers]
    p._trackerid = a.tracker_id or next((t.tracker_id for t in trackers if t.tracker_id), b"")
    p._url_seeds = seeds
    p._http_seeds = a.http_seeds
    p._dht_nodes = nodes
    p._name, p._save_path, p._part_file_dir = a.name, a.save_path, a.part_file_dir
    p._storage_mode = named("storage_mode_t", a.storage)
    p._flags = flags_from(a.flags) & ~_NEED_SAVE | (0 if resumed else _NEED_SAVE)
    p._flags |= (OVERRIDE_TRACKERS if a.replaces_trackers else 0) | (OVERRIDE_WEB_SEEDS if a.replaces_web_seeds else 0)
    p._peers, p._banned_peers = a.peers, a.banned_peers
    p._file_priorities, p._piece_priorities = a.file_priorities, a.piece_priorities
    p._renamed_files = dict(a.renamed_files)
    for ours, theirs in (
        ("max_uploads", "max_uploads"), ("max_connections", "max_connections"), ("upload_limit", "upload_limit"),
        ("download_limit", "download_limit"), ("total_uploaded", "total_uploaded"), ("total_downloaded", "total_downloaded"),
        ("active_time", "active_seconds"), ("finished_time", "finished_seconds"), ("seeding_time", "seeding_seconds"),
        ("added_time", "added_time"), ("completed_time", "completed_time"), ("last_seen_complete", "last_seen_complete"),
        ("last_download", "last_download"), ("last_upload", "last_upload"), ("root_certificate", "root_certificate"),
        ("comment", "comment"), ("created_by", "created_by"), ("creation_date", "created"),
        ("num_complete", "tracker_complete"), ("num_incomplete", "tracker_incomplete"), ("num_downloaded", "tracker_downloaded"),
    ):
        p.__dict__["_" + ours] = getattr(a, theirs)
    p._have_pieces = a.have_pieces or []
    p._verified_pieces = a.verified_pieces or []
    p._unfinished_pieces = {x.piece: x.blocks for x in a.partial_pieces}
    p._trees = wire[_ADD.index("trees")]
    return p


_DICT_KEYS = (
    "name", "save_path", "part_file_dir", "storage_mode", "trackers", "url_seeds", "http_seeds", "dht_nodes", "banned_peers",
    "peers", "flags", "trackerid", "renamed_files", "file_priorities", "root_certificate",
)


def params_from_dict(d, level=4):
    p = add_torrent_params()
    for k, v in d.items():
        k = string(k).decode()
        if k == "ti":
            if v is not None:
                p._ti = torrent_info(instance(torrent_info)(v))
        elif k == "info_hash":
            if len(v) == 20:
                p._info_hash = sha1_hash(raw(v))
        elif k == "info_hashes":
            if isinstance(v, info_hash_t):
                p._info_hashes = v
            elif len(v) == 20:
                p._info_hashes = info_hash_t(sha1_hash(raw(v)))
            elif len(v) == 32:
                p._info_hashes = info_hash_t(sha256_hash(raw(v)))
            else:
                refuse(v, "info_hash_t")
        elif k in _DICT_KEYS:
            if k == "http_seeds":
                deprecated("the http_seeds member is deprecated", level)
            p.__dict__["_" + k] = _PARAMS[k][0](v)
        else:
            raise KeyError("unknown name in torrent params: " + k)
    return p


def _load(data, limits):
    p = params_from(call("read_torrent", limits, data))
    p._info_hash = sha1_hash()
    return p


def load_torrent_buffer(data, limits=None, /):
    return _load(raw(data), _NO_LIMITS if limits is None else limits_from(limits))


def load_torrent_file(path, limits=None, /):
    data = read_file(path_of(path))
    limits = _NO_LIMITS if limits is None else limits_from(limits)
    if len(data) > limits[0]:
        raise _system_error("metadata too large", "libtorrent", 100)
    return _load(data, limits)


def load_torrent_parsed(node, limits=None, /):
    refuse(node, "bdecode_node")


def read_resume_data(data, limits=None, /):
    return params_from(call("read_resume", _NO_LIMITS if limits is None else limits_from(limits), raw(data)), True)


def write_resume_data_buf(params, /):
    # libtorrent's version, for programs that look at it. btorrent writes what that version writes.
    b = call("write_resume", params_to_wire(instance(add_torrent_params)(params)))
    return _native.joined({**_native.spans(b), b"libtorrent-version": b"7:2.1.2.0"})


def _with_preformatted_info(b):
    out = _native.spans(b)
    return {k: preformatted(out[k]) if k == b"info" else decode(out[k]) for k in out}


def write_resume_data(params, /):
    return _with_preformatted_info(write_resume_data_buf(params))


def write_torrent_file_buf(atp, flags=0):
    x = _flags(flags)
    p = instance(add_torrent_params)(atp)
    return call("to_torrent", x & 1, 0 if x & 2 else 1, 1 if x & 4 else 0, params_to_wire(p))


def write_torrent_file(atp, flags=0):
    return _with_preformatted_info(write_torrent_file_buf(atp, flags))


def parse_magnet_uri(uri, /):
    return params_from(call("read_magnet", string(uri)))


def parse_magnet_uri_dict(uri, /):
    uri = string(uri)
    deprecated("parse_magnet_uri_dict() is deprecated")
    p = params_from(call("read_magnet", uri))
    h = p._info_hashes
    return {
        "trackers": p.trackers, "dht_nodes": p.dht_nodes, "info_hashes": h._v2._b if h.has_v2() else h._v1._b,
        "info_hash": h.get_best()._b, "name": p.name, "save_path": p.save_path, "storage_mode": p.storage_mode, "flags": p.flags,
    }


def magnet_of(p):
    w = params_to_wire(p)
    if p._ti is not None:
        w[_ADD.index("metainfo")] = []
    return call("to_magnet", w).decode()


def params_of_info(ti):
    p = add_torrent_params()
    p._name = ti._files._name
    p._trackers = [t._url for t in ti._trackers]
    p._tracker_tiers = [t._tier for t in ti._trackers]
    p._url_seeds = [u for u, _, _ in ti._seeds]
    p._ti = ti
    p._info_hashes = ti._hashes
    return p


# Making torrents


class create_file_entry:
    def __init__(self, filename, size, flags=0, mtime=0, symlink=""):
        self._v = (path_of(filename), i64(size), _flags(flags), i64(mtime), path_of(symlink))

    filename = property(lambda self: path_text(self._v[0]))
    size = property(lambda self: self._v[1])
    flags = property(lambda self: self._v[2])
    mtime = property(lambda self: self._v[3])
    symlink = property(lambda self: path_text(self._v[4]))

    def _parts(self):
        path, size, flag, mtime, link = self._v
        return file_of(path), size, flag, mtime, file_of(link)

    def _wire(self):
        path, size, flag, mtime, link = self._parts()
        linked = bool(flag & SYMLINK)
        if linked and b"/" in path:
            link = path.partition(b"/")[0] + b"/" + link
        return [path, max(size, 0), 0, flag & 1, flag >> 2 & 1, flag >> 1 & 1, [link] if linked else [], mtime, []]


_V2_ONLY, _V1_ONLY, _CANONICAL, _TIMES, _LINKS, _NO_ATTRIBUTES, _NO_TAIL = 32, 64, 128, 4, 8, 256, 512


class create_torrent:
    def __init__(self, files=None, piece_size=0, flags=0, *, storage=None):
        self._maker = None
        if files is None:
            files = storage
        if isinstance(files, torrent_info):
            deprecated("create_torrent constructor from torrent_info is deprecated")
            self._of_info(files)
            return
        if isinstance(files, file_storage):
            deprecated("create_torrent constructor from file_storage is deprecated")
            files = [create_file_entry(files._path(f), f.size, f.flags, f.mtime, f.link) for f in files._files]
        else:
            files = listed(instance(create_file_entry))(files)
        given = [file_of(f._v[0]) for f in files]
        files = [create_file_entry(b"/".join(x for x in _drive(p)[1].split(b"/") if x), *f._v[1:]) for p, f in zip(given, files)]
        x = _flags(flags)
        kind = 2 if x & _V2_ONLY else 1 if x & _V1_ONLY else 0
        padding = 2 if x & _NO_TAIL else 1 if x & _CANONICAL else 0
        size = i32(piece_size)
        options = [kind, max(size, 0), padding, 1 if x & _TIMES else 0, 1 if x & _LINKS else 0, 0]
        layout, number = call("make", [f._wire() for f in files], options)
        self._maker = number
        self._start(layout_from(_native.reader("FileLayout")(layout)))
        # An absolute path names the file to read, and its first folder names the torrent.
        drives = {_drive(p)[0] for p in given}
        self._absolute = len(drives) == 1 and all(map(_is_whole, given))
        self._root = native(drives.pop() + b"/") if self._absolute else b""
        if self._absolute and len(given) == len(self._fs._files):
            for f, path in zip(self._fs._files, given):
                f.absolute, f.folder, f.leaf, f.rooted = True, b"", path, False

    def _start(self, fs):
        self._fs = fs
        self._info = None
        self._comment = self._creator = self._cert = b""
        self._created = int(time.time())
        self._trackers, self._seeds, self._scripts, self._nodes, self._collections, self._similar = [], [], [], [], [], []
        self._private = False
        self._file_hashes = {}

    def _of_info(self, ti):
        self._start(ti._orig)
        self._info = ti.info_section()
        self._comment, self._creator = ti._comment, ti._creator
        self._created = ti._created or self._created
        self._trackers = [(t._url, t._tier) for t in ti._trackers]
        self._seeds = [u for u, _, _ in ti._seeds]
        self._scripts = list(ti._scripts)
        self._nodes = list(ti._nodes)
        self._private = ti.priv()

    def __del__(self):
        if getattr(self, "_maker", None) is not None:
            try:
                call("make_end", self._maker)
            except Exception:
                pass

    def _write(self):
        if self._info is not None:
            top = {b"info": decode(self._info)}
            rest = {}
            if self._trackers:
                rest[b"announce"] = self._trackers[0][0]
                if len(self._trackers) > 1:
                    tiers = {}
                    for url, tier in self._trackers:
                        tiers.setdefault(tier, []).append(url)
                    rest[b"announce-list"] = [tiers[k] for k in sorted(tiers)]
            if self._comment:
                rest[b"comment"] = self._comment
            if self._creator:
                rest[b"created by"] = self._creator
            if self._created:
                rest[b"creation date"] = self._created
            if self._scripts:
                rest[b"httpseeds"] = self._scripts
            if self._nodes:
                rest[b"nodes"] = [list(n) for n in self._nodes]
            if self._seeds:
                rest[b"url-list"] = self._seeds[0] if len(self._seeds) == 1 else self._seeds
            top.update(rest)
            return {k: top[k] for k in sorted(top)}, self._info
        trackers = [[u, max(0, min(t, 255)), b"", 0] for u, t in self._trackers]
        b = call(
            "make_write", self._maker, trackers, self._seeds, self._scripts, [x for n in self._nodes for x in n], self._comment, self._creator,
            self._created, 1 if self._private else 0, self._collections, self._similar, self._cert,
        )
        top = decode(b)
        info = top[b"info"]
        for i, h in self._file_hashes.items():
            if b"files" in info:
                info[b"files"][i][b"sha1"] = h
            else:
                info[b"sha1"] = h
        return top, None

    def generate(self):
        top, info = self._write()
        if info is not None:
            top[b"info"] = preformatted(info)
        return top

    def generate_buf(self):
        return _entry(self.generate(), 3)

    def files(self):
        return self._fs

    def set_comment(self, text, /):
        self._comment = string(text)

    def set_creator(self, text, /):
        self._creator = string(text)

    def set_creation_date(self, when, /):
        self._created = i64(when)

    def _check_piece(self, i):
        i = index(i)
        if i < 0 or i >= self._fs._num_pieces:
            raise IndexError("invalid piece index")
        return i

    def set_hash(self, piece, digest, /):
        piece, digest = self._check_piece(piece), raw(digest)
        call("make_hash", self._maker, piece, _twenty(digest))

    @depr
    def set_file_hash(self, file, digest, /):
        file, digest = index(file), raw(digest)
        if file < 0 or file >= len(self._fs._files):
            raise IndexError("file index out of range")
        self._file_hashes[file] = _twenty(digest)

    def add_url_seed(self, url, /):
        self._seeds.append(view(url))

    @depr
    def add_http_seed(self, url, /):
        self._scripts.append(view(url))

    def add_node(self, host, port, /):
        self._nodes.append((string(host), i32(port)))

    def add_tracker(self, announce_url, tier=0):
        self._trackers.append((string(announce_url), i32(tier)))
        self._trackers.sort(key=lambda t: t[1])

    def set_priv(self, on, /):
        self._private = truth(on)

    def priv(self):
        return self._private

    def num_pieces(self):
        return self._fs._num_pieces

    def piece_length(self):
        return self._fs._piece_length

    def piece_size(self, i, /):
        return self._fs._size_of(self._check_piece(i))

    def set_root_cert(self, pem):
        self._cert = view(pem)

    def add_collection(self, name, /):
        self._collections.append(view(name))

    def add_similar_torrent(self, digest, /):
        self._similar.append(instance(sha1_hash)(digest)._b)


def _twenty(b):
    if len(b) < 20:
        raise ValueError("short hash length")
    if len(b) > 20:
        deprecated("long hash length. this will work, but is deprecated", 4)
    return b[:20]


def set_piece_hashes(t, path, callback=None, /):
    instance(create_torrent)(t)
    call("make_files", t._maker, t._root if t._absolute else path_of(path))
    if callback is not None:
        for i in range(t.num_pieces()):
            callback(i)


def _listed(path, predicate, x):
    top = os.path.abspath(path_of(path))
    between = os.fsencode(os.sep)
    entries = []

    def one(full, name):
        try:
            s = os.lstat(full) if x & _LINKS else os.stat(full)
        except OSError:
            return
        if predicate is not None and not predicate(path_text(full)):
            return
        import stat

        if stat.S_ISDIR(s.st_mode):
            for n in sorted(os.listdir(full)):
                one(full + between + n, name + between + n)
            return
        flag, link = 0, b""
        if s.st_mode & 0o100 and not WINDOWS and not x & _NO_ATTRIBUTES:
            flag |= EXECUTABLE
        if getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN and not x & _NO_ATTRIBUTES:
            flag |= HIDDEN
        if stat.S_ISLNK(s.st_mode):
            flag |= SYMLINK
            link = os.readlink(full)
        entries.append(create_file_entry(name, 0 if flag & SYMLINK else s.st_size, flag, int(s.st_mtime), link))

    one(top, top.rpartition(between)[2])
    return entries


def list_files(path, predicate=None, flags=0):
    return _listed(path, predicate, _flags(flags))


def add_files(fs, path, predicate=None, flags=0):
    deprecated("add_files is deprecated, use list_files() instead")
    instance(file_storage)(fs)
    if predicate is not None and not callable(predicate):
        refuse(predicate, "callable")
    for f in _listed(path, predicate, _flags(flags)):
        fs._add(*f._parts())


# Peers' names


def _version(v):
    return bytes([48 + v if v < 10 else (55 + v) & 0xFF])


def _fingerprint(name, parts):
    if len(name) != 2:
        raise ValueError("fingerprint name must be 2 bytes")
    if min(parts) < 0:
        raise ValueError("fingerprint version must be a positive integer")
    return b"-" + name + b"".join(map(_version, parts)) + b"-"


def generate_fingerprint_bytes(name, major, minor=0, revision=0, tag=0):
    return _fingerprint(raw(name), [i32(major), i32(minor), i32(revision), i32(tag)])


def generate_fingerprint(name, major, minor, revision, tag, /):
    return _fingerprint(string(name), [i32(major), i32(minor), i32(revision), i32(tag)]).decode()


# Address filters


def _unscoped(x):
    return address(x).partition("%")[0]


class ip_filter:
    def __init__(self):
        self._rules = []
        self._ranges = None

    def _wire(self):
        return [y for rule in self._rules for y in rule]

    def add_rule(self, first, last, flags, /):
        import ipaddress

        a, b = ipaddress.ip_address(_unscoped(first)), ipaddress.ip_address(_unscoped(last))
        if a.version != b.version:
            raise RuntimeError("bad address cast")
        if a <= b:
            self._rules.append((str(a), str(b), i32(flags) & 0xFFFFFFFF))
            self._ranges = None

    def _all(self):
        if self._ranges is None:
            out = []
            for family in call("filter", self._wire()):
                out.append([(family[i].decode(), family[i + 1].decode(), family[i + 2]) for i in range(0, len(family), 3)])
            self._ranges = out
            self._rules = [r for family in out for r in family if r[2]]
        return self._ranges

    def access(self, who, /):
        n = call("filter_access", self._wire(), _unscoped(who))
        return n - (1 << 32) if n >= 1 << 31 else n

    def export_filter(self):
        v4, v6 = self._all()
        return ([(a, b) for a, b, _ in v4], [(a, b) for a, b, _ in v6])

    def _copy(self):
        f = ip_filter()
        f._rules = list(self._rules)
        return f


# Settings

_KINDS = _tables.SETTINGS
_TAKERS = {"s": string, "i": i64, "b": truth}


def settings_from(d):
    """The settings a dictionary names. An unknown name and a value of the wrong kind are errors. Settings that only
    btorrent has can be named too, though they are in no list of settings, as libtorrent's lists have no others."""
    out = {}
    for k, v in d.items():
        k = string(k).decode()
        kind = _KINDS.get(k)
        if kind is None and k in _own_settings():
            kind = ("s" if isinstance(_ours[k], bytes) else "i", None)
        if kind is None:
            raise KeyError("unknown name in settings_pack: " + k)
        if k not in d:
            raise KeyError(k)
        try:
            v = _TAKERS[kind[0]](v)
        except ArgumentError as e:
            raise TypeError(str(e)) from None
        if kind[0] == "i":
            v = (v + (1 << 31)) % (1 << 32) - (1 << 31)
        out[k] = v
    return out


def show_settings(d):
    return {k: (d[k].decode() if isinstance(d[k], bytes) else d[k]) for k in _KINDS if k in d}


def default_settings():
    return {k: _default(k) for k, (kind, value) in _KINDS.items() if value is not None}


_ours = {}


def _own_settings():
    if not _ours:
        for n, v in call("defaults").items():
            _ours[n.decode()] = v
    return _ours


def _default(k):
    _own_settings()
    kind, value = _KINDS[k]
    if k not in _ours:
        return value
    v = _ours[k]
    return bool(v) if kind == "b" else v.decode() if kind == "s" else v


def min_memory_usage():
    return dict(_tables.PRESETS["min_memory_usage"])


def high_performance_seed():
    return dict(_tables.PRESETS["high_performance_seed"])


# Counters


class stats_metric:
    def __init__(self):
        self._name, self._index, self._type = None, 0, named("metric_type_t", 0)

    name = property(lambda self: self._name)
    value_index = property(lambda self: self._index)
    type = property(lambda self: self._type)


_metrics = []


def metrics():
    if not _metrics:
        flat = call("metrics")
        for i in range(0, len(flat), 3):
            _metrics.append((flat[i].decode(), flat[i + 1], flat[i + 2]))
    return _metrics


def session_stats_metrics():
    out = []
    for name, gauge, at in metrics():
        m = stats_metric()
        m._name, m._index, m._type = name, at, named("metric_type_t", gauge)
        out.append(m)
    return out


def find_metric_idx(name, /):
    name = view(name).decode()
    return next((at for n, _, at in metrics() if n == name), -1)


def operation_name(op, /):
    member("operation_t")(op)
    # The module has no names for these three.
    return {42: "enum_route", 43: "file_seek", 44: "timer"}.get(op) or named("operation_t", op).name or "unknown"


for _x in list(globals().values()):
    if isinstance(_x, type) and _x.__module__ == __name__:
        _x.__module__ = "libtorrent"
