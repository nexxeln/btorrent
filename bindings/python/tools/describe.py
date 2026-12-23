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
    if callable(value):
        return {"kind": "method", "doc": value.__doc__}
    if isinstance(value, str):
        return {"kind": "value", "value": value}
    if isinstance(value, dict):
        return {"kind": "dict", "value": {str(k): int(v) for k, v in value.items()}}
    return {"kind": type(value).__name__}


SKIP = {"__module__", "__dict__", "__weakref__", "__doc__", "__instance_size__", "__slots__", "__qualname__", "__static_attributes__", "__firstlineno__"}


def describe(module):
    out = {}
    for name in sorted(dir(module)):
        if name.startswith("__") and name != "__version__":
            continue
        value = getattr(module, name)
        if isinstance(value, type):
            out[name] = {
                "kind": "class",
                "bases": [b.__name__ for b in value.__bases__ if b.__name__ != "instance"],
                "members": {k: member(value, k, v) for k, v in sorted(vars(value).items()) if k not in SKIP},
            }
        elif callable(value):
            out[name] = {"kind": "function", "doc": value.__doc__}
        else:
            out[name] = {"kind": "value", "type": type(value).__name__, "value": value if isinstance(value, (str, int)) else None}
    return out


if __name__ == "__main__":
    json.dump(describe(lt), sys.stdout, indent=1, sort_keys=True)
