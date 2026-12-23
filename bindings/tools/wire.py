"""Writes `c/wire.blood` and `python/libtorrent/_wire.py`: how btorrent's types cross into C as bencoding.

A struct is a list of its fields in order, a choice between plain cases is its number, and an alert is
its number, its time, its torrent's name and its text, followed by its fields. Both sides come from the same reading of `core/`, so they agree.

    python3 bindings/tools/wire.py
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCES = ["core/hash.blood", "core/files.blood", "core/bitfield.blood", "core/error.blood", "core/torrent.blood", "core/alert.blood"]
OUT = ["Alert", "TorrentStatus", "PeerInfo", "TrackerStatus", "DownloadingPiece", "FileLayout", "AddTorrent", "Metainfo", "InfoHash", "FileSlice", "PieceCounts", "MissingCounts"]
IN = ["AddTorrent", "Tracker", "TorrentFlags", "FileLayout", "InfoHash", "FileEntry"]
NUMBERS = {"bool", "u8", "u16", "u32", "u64", "i32", "i64"}
SPECIAL = {"Bitfield", "ErrorFile", "InfoHash", "Alert", "Operation", "Transport"}


def strip(text):
    return "\n".join(line.split("//")[0] if not re.search(r'"[^"]*//', line) else line for line in text.split("\n"))


def split(text):
    """Splits at commas and line ends that are not inside brackets."""
    out, depth, start = [], 0, 0
    for i, c in enumerate(text):
        if c in "(<[{":
            depth += 1
        elif c in ")]}" or c == ">" and text[i - 1] != "-":
            depth -= 1
        elif c in ",\n" and depth == 0:
            out.append(text[start:i].strip())
            start = i + 1
    out.append(text[start:].strip())
    return [x for x in out if x]


def body(text, at):
    depth = 0
    for i in range(at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[at + 1 : i]
    raise ValueError("no closing brace")


def fields(text):
    out = []
    for f in split(text):
        name, kind = f.removeprefix("pub ").split(":", 1)
        out.append((name.strip(), kind.split(" = ")[0].strip().replace("btorrent.", "")))
    return out


def read():
    structs, enums = {}, {}
    for source in SOURCES:
        text = strip((ROOT / source).read_text())
        for m in re.finditer(r"^pub (struct|enum) (\w+) \{", text, re.M):
            inside = body(text, m.end() - 1)
            if m[1] == "struct":
                if m[2] != "Bitfield":
                    structs[m[2]] = fields(inside)
                continue
            cases = []
            for case in split(inside):
                name = re.match(r"\w+", case)[0]
                rest = case[len(name) :].strip()
                cases.append((name, fields(rest[1:-1]) if rest.startswith("{") else [("0", rest[1:-1])] if rest else []))
            enums[m[2]] = cases
    return structs, enums


# The texts that are paths. Those may hold bytes that are not UTF-8, which cross into C as they are.
PATHS = {
    "FileEntry": ("path", "symlink"), "FileLayout": ("name",), "AddTorrent": ("save_path", "part_file_dir", "renamed_files"),
    "TorrentStatus": ("save_path", "renamed_files"),
    "Alert": ("StorageMoved", "StorageMovedFailed", "FileError", "FastresumeRejected", "TorrentError", "FileRenamed"),
}


def mark(of, fields, names):
    if set(names) - {n for n, _ in fields}:
        raise ValueError(f"{of} has no longer all of {names}")
    return [(n, re.sub(r"\bstr\b", "Path", k) if n in names else k) for n, k in fields]


STRUCTS, ENUMS = read()
for _s, _names in PATHS.items():
    if _s != "Alert":
        STRUCTS[_s] = mark(_s, STRUCTS[_s], _names)
ENUMS["Alert"] = [(c, mark(c, fs, [n for n, k in fs if "str" in k]) if c in PATHS["Alert"] else fs) for c, fs in ENUMS["Alert"]]
NUMBERED = {k: v for k, v in ENUMS.items() if k not in SPECIAL}


def outer(kind):
    m = re.fullmatch(r"(Vec|Option)<(.*)>", kind)
    if m:
        return m[1], m[2]
    if re.fullmatch(r"\[u8; \d+\]", kind):
        return "Bytes", int(kind[5:-1])
    if kind.startswith("("):
        return "Tuple", split(kind[1:-1])
    return kind, None


def reach(roots):
    seen = []

    def go(kind):
        head, inner = outer(kind)
        if head in ("Vec", "Option"):
            go(inner)
        elif head == "Tuple":
            [go(x) for x in inner]
        elif head in STRUCTS and head not in seen:
            seen.append(head)
            [go(k) for _, k in STRUCTS[head]]
        elif head == "Alert":
            [go(k) for _, fs in ENUMS["Alert"] for _, k in fs]

    [go(r) for r in roots]
    return sorted(seen)


def put(kind, value, pad, depth=0):
    head, inner = outer(kind)
    p = " " * pad
    if head in ("u64", "i64", "u8", "u16", "u32", "i32"):
        return f"{p}w.int({'whole(' + value + ')' if head == 'u64' else value if head == 'i64' else value + '.to_i64()'})\n"
    if head == "bool":
        return f"{p}w.flag({value})\n"
    if head == "str":
        return f"{p}w.text(std.bytes.of_str({value}))\n"
    if head == "Path":
        return f"{p}w.text(btorrent.codec.path_bytes({value}))\n"
    if head == "Bytes" or kind == "Vec<u8>":
        return f"{p}w.text({value})\n"
    if head == "Vec":
        x = f"x{depth}"
        return f"{p}w.begin_list()\n{p}for {x} in {value} {{\n{put(inner, x, pad + 4, depth + 1)}{p}}}\n{p}w.end()\n"
    if head == "Option":
        x = f"x{depth}"
        return f"{p}w.begin_list()\n{p}if {value} is .Some({x}) {{\n{put(inner, x, pad + 4, depth + 1)}{p}}}\n{p}w.end()\n"
    if head == "Tuple":
        return f"{p}w.begin_list()\n" + "".join(put(k, f"{value}.{i}", pad, depth) for i, k in enumerate(inner)) + f"{p}w.end()\n"
    if head in NUMBERED:
        return f"{p}w.int(number_{snake(head)}({value}))\n"
    if head in ("Operation", "Transport"):
        return f"{p}w.int({value}.number().to_i64())\n"
    if head == "std.sys.SocketAddr":
        return f"{p}put_address(mut w, {value})\n"
    if head == "std.sys.IpAddr":
        return f"{p}w.text(std.bytes.of_str({value}.text()))\n"
    if head.startswith("std.Box<"):
        return put(head[8:-1], value + ".get()", pad, depth)
    return f"{p}put_{snake(head)}(mut w, {value})\n"


def snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def blood_type(kind):
    kind = re.sub(r"\bPath\b", "str", kind)
    head, inner = outer(kind)
    if head in ("Vec", "Option"):
        return f"{head}<{blood_type(inner)}>"
    if head == "Tuple":
        return "(" + ", ".join(map(blood_type, inner)) + ")"
    return f"btorrent.{kind}" if head in STRUCTS or head in ENUMS or head == "Bitfield" else kind


def field(name):
    return f"a_{name}"


RANGES = {
    "bool": ("0", "1"),
    "u8": ("0", "255"),
    "u16": ("0", "65535"),
    "u32": ("0", "4294967295"),
    "u64": ("0", "std.i64.MAX"),
    "i32": ("-2147483648", "2147483647"),
    "i64": ("std.i64.MIN", "std.i64.MAX"),
}


def take(kind, lines, pad, name):
    """Adds the lines that read one value into a variable called `name`."""
    head, inner = outer(kind)
    p = " " * pad
    if head in NUMBERS:
        low, high = RANGES[head]
        turn = {"i64": "", "bool": " != 0"}.get(head, f".to_{head}()")
        lines.append(f"{p}let {name} = r.number({low}, {high})?{turn}")
    elif head == "str":
        lines.append(f"{p}let {name} = r.words()?")
    elif head == "Path":
        lines.append(f"{p}let {name} = r.path()?")
    elif kind == "Vec<u8>":
        lines.append(f"{p}let {name} = r.bytes()?")
    elif head == "Bytes":
        lines.append(f"{p}let {name} = r.bytes_{inner}()?")
    elif head == "Tuple":
        lines.append(f"{p}r.open()?")
        for i, k in enumerate(inner):
            take(k, lines, pad, f"{name}_{i}")
        lines.append(f"{p}r.close()?")
        lines.append(f"{p}let {name} = (" + ", ".join(f"{give(k)}{name}_{i}" for i, k in enumerate(inner)) + ")")
    elif head in ("Vec", "Option"):
        lines.append(f"{p}r.open()?")
        lines.append(f"{p}let {name}: {blood_type(kind)} = {'[]' if head == 'Vec' else '.None'}")
        lines.append(f"{p}{'while' if head == 'Vec' else 'if'} r.more() {{")
        take(inner, lines, pad + 4, f"{name}_x")
        if head == "Vec":
            lines.append(f"{p}    {name}.push({give(inner)}{name}_x)")
        else:
            lines.append(f"{p}    {name} = .Some({give(inner)}{name}_x)")
            lines.append(f"{p}    r.close()?")
        lines.append(f"{p}}}")
    elif head in ("std.sys.SocketAddr", "std.sys.IpAddr"):
        lines.append(f"{p}let {name} = r.{'address' if head.endswith('SocketAddr') else 'ip'}()?")
    else:
        lines.append(f"{p}let {name} = take_{snake(head)}(mut r)?")


def give(kind):
    return "" if plain(kind) else "move "


def plain(kind):
    head, inner = outer(kind)
    if head == "Option":
        return plain(inner)
    if head == "Tuple":
        return all(map(plain, inner))
    if head in STRUCTS:
        return all(plain(k) for _, k in STRUCTS[head])
    return head in NUMBERS or head == "Bytes" or head in NUMBERED or head.startswith("std.sys") or head == "InfoHash"


def used_numbers(roots):
    out = set()

    def go(kind):
        head, inner = outer(kind)
        if head in ("Vec", "Option"):
            go(inner)
        elif head == "Tuple":
            [go(x) for x in inner]
        elif head in NUMBERED:
            out.add(head)

    for s in reach(roots):
        [go(k) for _, k in STRUCTS[s]]
    if "Alert" in roots:
        [go(k) for _, fs in ENUMS["Alert"] for _, k in fs]
    return sorted(out)


def blood():
    out = ["/// How btorrent's types cross into C, as bencoding. Generated by `bindings/tools/wire.py`.\nnamespace btorrent.c\n"]
    for e in used_numbers(OUT):
        cases = ", ".join(f".{c} => {i}" for i, (c, _) in enumerate(ENUMS[e]))
        out.append(f"fn number_{snake(e)}(e: btorrent.{e}) -> i64 {{ match e {{ {cases} }} }}\n")
    for s in reach(OUT):
        lines = "".join(put(k, f"v.{n}", 4) for n, k in STRUCTS[s])
        if s == "Fault":
            lines = lines.replace("v.code.to_i64()", "own_number(v).to_i64()")
        out.append(f"fn put_{snake(s)}(mut w: btorrent.codec.Writer, v: btorrent.{s}) {{\n    w.begin_list()\n{lines}    w.end()\n}}\n")
    arms = []
    for name, fs in ENUMS["Alert"]:
        if fs:
            arms.append(f"        .{name} {{ {', '.join(n for n, _ in fs)} }} => {{\n" + "".join(put(k, n, 12) for n, k in fs) + "        },\n")
        else:
            arms.append(f"        .{name} => {{}},\n")
    out.append("fn put_posted(mut w: btorrent.codec.Writer, p: btorrent.Posted) {\n    w.begin_list()\n    w.int(p.alert.number().to_i64())\n    w.int(whole(p.at))\n    w.text(btorrent.codec.path_bytes(named(p)))\n    w.text(shown(p.message()))\n    match p.alert {\n" + "".join(arms) + "    }\n    w.end()\n}\n")
    for e in used_numbers(IN):
        cases = ", ".join(f"{i} => .{c}" for i, (c, _) in enumerate(ENUMS[e][:-1]))
        out.append(f"fn take_{snake(e)}(mut r: Reader) -> btorrent.{e} fails {{ Malformed }} {{\n    match r.number(0, {len(ENUMS[e]) - 1})? {{ {cases}, _ => .{ENUMS[e][-1][0]} }}\n}}\n")
    for s in reach(IN):
        lines = ["    r.open()?"]
        for n, k in STRUCTS[s]:
            take(k, lines, 4, field(n))
        lines.append("    r.close()?")
        made = ", ".join(f"{n}: {give(k)}{field(n)}" for n, k in STRUCTS[s])
        out.append(f"fn take_{snake(s)}(mut r: Reader) -> btorrent.{s} fails {{ Malformed }} {{\n" + "\n".join(lines) + f"\n    btorrent.{s} {{ {made} }}\n}}\n")
    return "\n".join(out)


def python():
    lines = ['"""How btorrent\'s types cross from C. Generated by `bindings/tools/wire.py`."""\n']
    lines.append("STRUCTS = {")
    for s in sorted(set(reach(OUT)) | set(reach(IN))):
        lines.append(f'    "{s}": {[list(f) for f in STRUCTS[s]]!r},'.replace("'", '"').replace("Path", "str"))
    lines.append("}\n\nCHOICES = {")
    for e in sorted(NUMBERED):
        lines.append(f'    "{e}": {[c for c, _ in ENUMS[e]]!r},'.replace("'", '"'))
    lines.append("}\n\nALERTS = {")
    numbers = dict(re.findall(r"\.(\w+)(?: \{ \.\. \})? => (\d+),", body_of("Alert.number")))
    for name, fs in ENUMS["Alert"]:
        lines.append(f'    {numbers[name]}: ("{name}", {[list(f) for f in fs]!r}),'.replace("'", '"').replace("Path", "str"))
    lines.append("}\n\n# The categories each alert is in, by its number.\nCATEGORIES = {")
    for name, bits in re.findall(r"\.(\w+)(?: \{ \.\. \})? => (\d+),", body_of("Alert.category")):
        lines.append(f"    {numbers[name]}: {bits},")
    lines.append("}\n")
    return "\n".join(lines)


def body_of(function):
    text = (ROOT / "core/alert.blood").read_text()
    at = text.index(f"pub fn {function}(")
    return body(text, text.index("{", at))


if __name__ == "__main__":
    (ROOT / "bindings/c/wire.blood").write_text(blood())
    (ROOT / "bindings/python/libtorrent").mkdir(parents=True, exist_ok=True)
    (ROOT / "bindings/python/libtorrent/_wire.py").write_text(python())
