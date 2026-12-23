"""An early range: a viewer wants the middle of a file first, and the rest comes after it. Both ways between the
libraries, over TCP and uTP, for each version of torrent."""

import os

import hands
import tell
from node import Node
from peers import TCP, UTP, WAYS, at, folder
from tell import LEECH, SEED, check

SIZES = (("film", 24_000_000 + 77), ("notes/a", 5), ("notes/b", 300_000))
PIECE = 65536
FIRST, COUNT = 200, 24
# Slow enough that what is asked for first also comes first.
RATE = 6_000_000


def write(path):
    for i, (name, size) in enumerate(SIZES):
        os.makedirs(os.path.dirname(os.path.join(path, name)), exist_ok=True)
        with open(os.path.join(path, name), "wb") as f:
            f.write(tell.noise(size, i))


def early(giver, taker, version, magnet, settings):
    with folder() as source, folder() as target:
        os.mkdir(os.path.join(source, "film"))
        top = os.path.join(source, "film")
        write(top)
        with Node(giver, **at(SEED), **settings, upload_rate_limit=RATE) as a, Node(taker, **at(LEECH), **settings) as b:
            torrent, link = a.do(hands.make, source, ["film/" + n for n, _ in SIZES], PIECE, version)
            a.do(hands.add, torrent, source)
            assert a.do(hands.seeding), "the seed's files are not whole"
            order, read = b.do(hands.view, link if magnet else torrent, target, (SEED, a.do(hands.port)), FIRST, COUNT)
            wrong = []
            if not b.do(hands.seeding, limit=60):
                return ["not finished: %r" % b.do(hands.status, "state", "progress"), *[x["message"] for x in b.do(hands.rest, 0)][-20:]]
            film = tell.noise(SIZES[0][1], 0)
            for p in range(FIRST, FIRST + COUNT):
                if read.get(p) != film[p * PIECE : (p + 1) * PIECE]:
                    wrong.append("piece %d read wrong: %s bytes" % (p, len(read[p]) if p in read else "no"))
            last = max((i for i, p in enumerate(order) if FIRST <= p < FIRST + COUNT), default=len(order))
            before = [p for p in order[:last] if not FIRST <= p < FIRST + COUNT]
            if len(before) > ALLOWED:
                wrong.append("%d other pieces came before the range was whole: %r" % (len(before), order[: last + 1]))
            if a.do(hands.files, source) != b.do(hands.files, target):
                wrong.append("the files differ")
            return wrong


# Of 371 pieces, how many may come before the range is whole: those asked for before the deadlines were set, and while
# its last blocks were on their way. Of 12 runs each, libtorrent let up to 12 through and btorrent up to 5.
ALLOWED = 40

for giver, taker in WAYS:
    for kind, settings in (("TCP", TCP), ("uTP", UTP)):
        for version in ("v1", "v2", "hybrid"):
            for magnet in (False, True):
                check("%s gets the middle of a %s torrent first from %s over %s%s" % (taker, version, giver, kind, ", from a magnet link" if magnet else ""))(
                    lambda g=giver, t=taker, v=version, m=magnet, s=settings: early(g, t, v, m, s))
