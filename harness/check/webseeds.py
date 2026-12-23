"""Web seeds: a made-up web server hears the same from both libraries, which download everything from it."""

import re
import socket
import threading

import hands
import peers
import tell
from node import Node, OURS, THEIRS
from tell import SERVER, check

ONE = tell.Torrent([("one", 300005)], 32768)
MANY = tell.Torrent([("a", 100000), ("b/c d", 70000), ("e", 5)], 32768)


class Files:
    """A web server with everything in a folder, which answers requests for ranges."""

    def __init__(self, folder):
        self.folder, self.heads = folder, []
        self.door = socket.create_server((SERVER, 0))
        self.url = "http://%s:%d/" % self.door.getsockname()[:2]
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            threading.Thread(target=self.serve, args=(self.door.accept()[0],), daemon=True).start()

    def serve(self, c):
        f = c.makefile("rb")
        while line := f.readline():
            head = line.decode("latin1")
            while (line := f.readline()).strip():
                head += line.decode("latin1")
            self.heads.append(head)
            with open(self.folder + head.split()[1].replace("%20", " "), "rb") as x:
                whole = x.read()
            first, last = map(int, re.search(r"[Rr]ange: bytes=(\d+)-(\d+)", head).groups())
            part = whole[first:last + 1]
            c.sendall(b"HTTP/1.1 206 Part\r\nContent-Range: bytes %d-%d/%d\r\nContent-Length: %d\r\n\r\n" % (first, first + len(part) - 1, len(whole), len(part)) + part)


def fetched(library, torrent):
    """What a server hears from a session that has nobody else: each file with its ranges joined, and the headers."""
    with peers.folder(torrent) as source, peers.folder() as target:
        server = Files(source)
        with Node(library) as n:
            n.do(hands.add, torrent.bytes, target, url_seeds=[server.url])
            if not n.do(hands.seeding, limit=40):
                raise AssertionError("%s did not finish: %r" % (library, [x["message"] for x in n.do(hands.rest, 0)][-10:]))
            if n.do(hands.files, target) != n.do(hands.files, source):
                raise AssertionError("the files of %s differ" % library)
    ranges, headers = {}, set()
    for head in server.heads:
        lines = head.splitlines()
        rest = [x for x in lines[1:] if not x.lower().startswith("range:")]
        first, last = map(int, re.search(r"bytes=(\d+)-(\d+)", head).groups())
        ranges.setdefault(lines[0], set()).update((first, last + 1))
        headers.add("; ".join(rest).replace(server.url[7:-1], "HOST"))
    return ["%s from %d to %d" % (k, min(v), max(v)) for k, v in sorted(ranges.items())] + sorted(headers)


for name, torrent in (("one file", ONE), ("several files", MANY)):
    check("a web server with %s gives all of it, and hears the same from both" % name)(lambda t=torrent: tell.differ(fetched(THEIRS, t), fetched(OURS, t)))
