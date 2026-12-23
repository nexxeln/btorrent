"""Writes down what a libtorrent module has: every class, value and function, as JSON."""

import json
import sys

import libtorrent as lt


def member(cls, name, value):
    if isinstance(value, property):
        return {"kind": "property", "settable": value.fset is not None}
    if isinstance(value, staticmethod):
        return {"kind": "static", "doc": getattr(cls, name).__doc__}
    if isinstance(value, bool) or value is None:
        return {"kind": "value", "value": value}
    if isinstance(value, int):
        return {"kind": "value", "value": int(value), "type": type(value).__name__}
    if isinstance(value, type):
        return {"kind": "same", "value": value.__name__} if value is cls else describe_class(value)
    if callable(value):
        return {"kind": "method", "doc": value.__doc__}
    if isinstance(value, str):
        return {"kind": "value", "value": value}
    if isinstance(value, dict):
        return {"kind": "dict", "value": [[k if isinstance(k, str) else int(k), int(v), str(v)] for k, v in value.items()]}
    return {"kind": type(value).__name__}


SKIP = {"__module__", "__dict__", "__weakref__", "__doc__", "__instance_size__", "__slots__", "__qualname__", "__static_attributes__", "__firstlineno__"}


def describe_class(cls):
    return {
        "kind": "class",
        "name": cls.__name__,
        "bases": [b.__name__ for b in cls.__bases__ if b.__name__ != "instance"],
        "members": {k: member(cls, k, v) for k, v in vars(cls).items() if k not in SKIP},
    }


def describe(module):
    out = {}
    for name in sorted(dir(module)):
        if name.startswith("__") and name != "__version__":
            continue
        value = getattr(module, name)
        if isinstance(value, type):
            out[name] = describe_class(value)
        elif callable(value):
            out[name] = {"kind": "function", "doc": value.__doc__}
        else:
            out[name] = {"kind": "value", "type": type(value).__name__, "value": value if isinstance(value, (str, int)) else None}
    return out


def settings():
    """Every setting with the kind of its value and what it is at first, which is nothing for some texts."""
    known = lt.default_settings()
    quiet = {"listen_interfaces": "127.0.0.1:0", "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False}
    return {k: [type(v).__name__[0], known.get(k)] for k, v in lt.session(quiet).get_settings().items()}


def messages():
    """What each error category says about each number, and about numbers it does not know."""
    out = {}
    for c in (lt.libtorrent_category(), lt.http_category(), lt.upnp_category(), lt.socks_category(), lt.bdecode_category(), lt.i2p_category()):
        known = {n: c.message(n) for n in range(1000)}
        rest = c.message(1000).replace("1000", "%d")
        out[c.name()] = [rest, {n: m for n, m in known.items() if m != rest.replace("%d", str(n))}]
    return out


if __name__ == "__main__":
    found = describe(lt)
    found["settings"] = {"kind": "settings", "value": settings()}
    found["presets"] = {"kind": "presets", "value": {f.__name__: f() for f in (lt.min_memory_usage, lt.high_performance_seed)}}
    found["messages"] = {"kind": "messages", "value": messages()}
    json.dump(found, sys.stdout, indent=1)
