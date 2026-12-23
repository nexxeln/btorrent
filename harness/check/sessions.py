"""Sessions: many torrents at once, large files and checking files."""

import hashlib
import os
import re
import struct
import time

import hands
import tell
from fake import BITFIELD, HAVE, INTERESTED, PIECE, REQUEST, Fake
from node import Node, OURS, THEIRS
from peers import BIG, TCP, WAYS, at, folder
from tell import LEECH, SEED, bencode, check

# An address nobody else uses.
FREE = "5.6.7.7"


@check("many torrents share one port")
def together():
    torrents = [tell.Torrent([("only%d" % i, 40000 + i)], 16384) for i in range(30)]

    def one(giver, taker):
        with folder() as source, folder() as target, Node(giver, **at(SEED), **TCP) as a, Node(taker, **at(LEECH), **TCP) as b:
            for t in torrents:
                with open(os.path.join(source, t.files[0][0]), "wb") as f:
                    f.write(t.data)
                a.do(hands.add, t.bytes, source)
            for i in range(len(torrents)):
                assert a.do(hands.seeding, i)
            port = a.do(hands.port)
            for t in torrents:
                b.do(hands.add, t.bytes, target, [(SEED, port)])
            done = [b.do(hands.seeding, i) for i in range(len(torrents))]
            wrong = [] if all(done) else ["%d of %d arrived" % (sum(done), len(done))]
            if a.do(hands.files, source) != b.do(hands.files, target):
                wrong.append("the files differ")
            doors = a.do(hands.doors)
            return wrong + (["it listens on %r" % doors] if doors != [port] else [])

    return [x for giver, taker in WAYS for x in one(giver, taker)]


# 5 GiB, of which only the first piece and what lies around 4 GiB is not zero.
LARGE, LARGE_PIECE = 5 << 30, 4 << 20
SPOTS = {0: 1, 511: 2, 512: 3, 1023: 4, 1024: 5, 1279: 6}


@check("a file of 5 GiB, with data on both sides of 2 and 4 GiB")
def large():
    zeros = hashlib.sha1(bytes(LARGE_PIECE)).digest()
    data = {i: tell.noise(LARGE_PIECE, salt) for i, salt in SPOTS.items()}
    hashes = b"".join(hashlib.sha1(data[i]).digest() if i in data else zeros for i in range(LARGE // LARGE_PIECE))
    torrent = bencode({"info": {"name": "large", "length": LARGE, "piece length": LARGE_PIECE, "pieces": hashes}})

    def one(giver, taker):
        with folder() as source, folder() as target, Node(giver, **at(SEED), **TCP) as a, Node(taker, **at(LEECH), **TCP) as b:
            with open(os.path.join(source, "large"), "wb") as f:
                f.truncate(LARGE)
                for i, x in data.items():
                    f.seek(i * LARGE_PIECE)
                    f.write(x)
            a.do(hands.add, torrent, source)
            assert a.do(hands.seeding, limit=90), "the seed's file is not whole"
            wanted = [4 if i in data else 0 for i in range(LARGE // LARGE_PIECE)]
            b.do(hands.add, torrent, target, [(SEED, a.do(hands.port))], piece_priorities=wanted)
            b.do(hands.heard, ("torrent_finished",), limit=60)
            time.sleep(0.5)
            with open(os.path.join(target, "large"), "rb") as f:
                wrong = []
                for i, x in data.items():
                    f.seek(i * LARGE_PIECE)
                    if f.read(LARGE_PIECE) != x:
                        wrong.append("piece %d is wrong" % i)
            total = b.do(hands.status, "total", "total_wanted", "total_wanted_done")
            return wrong + ([] if total == [LARGE, len(data) * LARGE_PIECE, len(data) * LARGE_PIECE] else ["%r" % total])

    return [x for giver, taker in WAYS for x in one(giver, taker)]


@check("files are hashed by several threads")
def threads():
    size, piece = 1 << 30, 1 << 20
    hashes = hashlib.sha1(bytes(piece)).digest() * (size // piece)
    torrent = bencode({"info": {"name": "zeros", "length": size, "piece length": piece, "pieces": hashes}})

    def one(library):
        with folder() as source, Node(library, **at(SEED), **TCP, hashing_threads=4, checking_mem_usage=512) as a:
            with open(os.path.join(source, "zeros"), "wb") as f:
                f.truncate(size)
            a.do(hands.add, torrent, source)
            assert a.do(hands.seeding, limit=60)
            return a.do(hands.busy)

    wrong = []
    for library in (THEIRS, OURS):
        spent = one(library)
        # Threads that did at least a tenth of all the work.
        if sum(x * 10 >= sum(spent) for x in spent) < 2:
            wrong.append("%s: processor time of each thread %r" % (library, spent))
    return wrong


@check("the files of torrents are checked one after another, and as many at once as the settings say")
def queued():
    size, piece = 256 << 20, 1 << 20
    hashes = hashlib.sha1(bytes(piece)).digest() * (size // piece)

    def one(library, most):
        with folder() as source, Node(library, **at(SEED), **TCP, active_checking=most) as a:
            for i in range(4):
                with open(os.path.join(source, "z%d" % i), "wb") as f:
                    f.truncate(size)
                a.do(hands.add, bencode({"info": {"name": "z%d" % i, "length": size, "piece length": piece, "pieces": hashes}}), source, (), ("auto_managed", "paused"))
            seen, done = a.do(hands.checking, 60)
            return ["at most %d checked at once, and all are whole: %s" % (seen, done)]

    return tell.differ(one(THEIRS, 1) + one(THEIRS, 2), one(OURS, 1) + one(OURS, 2))


@check("each goes on with the files the other left")
def left():
    whole = tell.Torrent([("a", 3000000), ("sub/b", 5), ("sub/c", 3000000)], 32768)

    def one(first, second):
        with folder(whole) as source, folder() as target, Node(THEIRS, **at(SEED), **TCP) as a:
            a.do(hands.add, whole.bytes, source)
            assert a.do(hands.seeding)
            seed = [(SEED, a.do(hands.port))]
            with Node(first, **at(LEECH), **TCP, download_rate_limit=1500000) as b:
                b.do(hands.add, whole.bytes, target, seed)
                assert b.do(hands.has, 40)
                b.do(hands.call, "pause", of=0)
                b.do(hands.heard, ("torrent_paused",))
                b.do(hands.call, "flush_cache", of=0)
                b.do(hands.heard, ("cache_flushed",))
                had = b.do(hands.status, "num_pieces")[0]
            with Node(second, **at(LEECH), **TCP) as c:
                c.do(hands.add, whole.bytes, target)
                c.do(hands.heard, ("torrent_checked",))
                kept = c.do(hands.status, "num_pieces")[0]
                c.do(hands.connect, seed[0])
                wrong = [] if had <= kept < len(whole.pieces) else ["%s left %d pieces and %s found %d" % (first, had, second, kept)]
                if not c.do(hands.seeding) or a.do(hands.files, source) != c.do(hands.files, target):
                    wrong.append("%s did not finish what %s left" % (second, first))
                return wrong

    return [x for first, second in WAYS for x in one(first, second)]


# What libtorrent notes about its own insides, for which btorrent has nothing or another part: threads, timers, how
# it opens a socket step by step, and who gets an upload slot at each round.
INSIDE = ("SSL ", "version: ", "max-connections: ", "lanes: ", " *** session thread init", " done starting session", "RECALCULATE UNCHOKE SLOTS",
          "parsed listen interfaces", "not starting DHT", "about to stop DHT, running: false", "attempting to open listen socket",
          ">>> SET_DSCP", "listen socket buffer size", "closing listen socket", "aborting DHT", "not starting LSD", "prioritizing")


@check("the session log tells of the same events in the same words")
def logged():
    def one(library):
        with folder(BIG) as source, folder() as target, Node(THEIRS, **at(LEECH), **TCP) as b:
            with Node(library, listen_interfaces=SEED + ":0", **TCP, enable_dht=True) as a:
                a.do(hands.add, BIG.bytes, source)
                assert a.do(hands.seeding)
                b.do(hands.add, BIG.bytes, target, [(SEED, a.do(hands.port))])
                assert b.do(hands.seeding)
                a.do(hands.connect, ("5.6.7.8", 9))
                a.do(hands.heard, ("peer_error", "peer_disconnected"), 2)
                a.do(hands.call, "apply_settings", {"upload_rate_limit": 1000000})
                a.do(hands.call, "apply_settings", {"enable_dht": False})
                a.do(hands.call, "apply_settings", {"listen_interfaces": SEED + ":0," + FREE + ":0"})
                a.do(hands.heard, ("listen_succeeded",), 4)
                a.do(hands.call, "pause")
                lines = [x["message"] for x in a.do(hands.rest, 1) if x["what"] == "log"]
        out = []
        for line in lines:
            line = tell.masked(line, (r"port: \d+", "port: P"), (r"(\d+\.\d+\.\d+\.\d+):\d\d+", r"\1:P"))
            # The system tells of a changed address whenever it likes.
            if not line.startswith(INSIDE + ("received ip change", "reopen listen")) and line not in out:
                out.append(line)
        return sorted(out)

    return tell.differ(one(THEIRS), one(OURS))


EVEN = tell.Torrent([("a", 31 * 65536)], 65536)


def shared(library, target):
    """What a session in share mode holds after each piece that it gave away. One peer has everything, and five
    others take pieces from it one at a time. All pieces are of one size, because libtorrent counts a short last
    piece as a whole one and then waits for more than it can get back."""
    with folder() as target_folder, Node(library, **at(SEED), **TCP, share_mode_target=target, close_redundant_connections=False) as a:
        a.do(hands.add, EVEN.bytes, target_folder, (), ("share_mode",))
        a.do(hands.heard, ("torrent_checked",))
        port, held, lines = a.do(hands.port), [], []
        # First the one that has everything: libtorrent decides when a peer comes, and not when it hears what it has.
        seed = Fake(EVEN, "5.6.7.8", (SEED, port))
        seed.offer(EVEN.data)
        seed.listen(0.3, seed.answer)
        others = [Fake(EVEN, "5.6.7.%d" % i, (SEED, port)) for i in range(2, 7)]

        def pump(ready, limit):
            end = time.monotonic() + limit
            while not ready() and time.monotonic() < end:
                seed.listen(0.01, seed.answer)
                for f in others:
                    f.listen(0.01)
                held[:] = [struct.unpack(">I", b)[0] for k, b in others[0].messages if k == HAVE]
            return ready()

        for f in others:
            f.message(INTERESTED)
        pump(lambda: held, 4)
        for given in range(7):
            # Whether it takes one more now, after `given` pieces went out.
            before = len(held)
            pump(lambda: len(held) > before, 2.5)
            lines.append("gave %d and has %d" % (given, len(held)))
            taker = next(((f, p) for f in others for p in held if p not in f.got), None)
            if not taker:
                break
            f, p = taker
            size = min(EVEN.piece, len(EVEN.data) - p * EVEN.piece)
            for start in range(0, size, 16384):
                f.message(REQUEST, struct.pack(">III", p, start, min(16384, size - start)))
            f.got.add(p)
            had = sum(k == PIECE for k, _ in f.messages)
            if not pump(lambda: sum(k == PIECE for k, _ in f.messages) >= had + (size + 16383) // 16384, 15):
                return lines + ["it did not give piece"]
            # libtorrent adds up what it sent only once a second, and decides only when it sent something. One more
            # KiB after that second makes it decide with the right sum.
            pump(lambda: False, 1.2)
            f.message(REQUEST, struct.pack(">III", p, 0, 1024))
        return lines


for target in (2, 3, 6):
    check("share mode with a target of %d takes a piece only when that pays" % target)(lambda t=target: tell.beside(shared, t))


def repaid(library):
    """How many pieces a session in share mode has after it gave a short last piece, its first, to five peers. The
    target is to give two bytes for each it takes."""
    torrent = tell.Torrent([("a", 30 * 65536 + 1000)], 65536)
    count = len(torrent.pieces)
    with folder() as path, Node(library, **at(SEED), **TCP, share_mode_target=2, close_redundant_connections=False) as a:
        a.do(hands.add, torrent.bytes, path, (), ("share_mode",))
        a.do(hands.heard, ("torrent_checked",))
        port = a.do(hands.port)
        # One peer has all but the last piece, so that is the rarest.
        most = Fake(torrent, "5.6.200.1", (SEED, port))
        most.message(BITFIELD, bytes(sum(128 >> b for b in range(8) if i + b < count - 1) for i in range(0, count, 8)))
        most.listen(0.3)
        seed = Fake(torrent, "5.6.7.8", (SEED, port))
        seed.offer(torrent.data)
        seed.listen(0.3, seed.answer)
        others = [Fake(torrent, "5.6.7.%d" % i, (SEED, port)) for i in range(2, 7)]
        for f in others:
            f.message(INTERESTED)
        held, asked, end = [], set(), time.monotonic() + 8
        while time.monotonic() < end:
            for f in others:
                f.listen(0.01)
                if (HAVE, struct.pack(">I", count - 1)) in f.messages and time.monotonic() > end - 6 + others.index(f) and f not in asked:
                    asked.add(f)
                    f.message(REQUEST, struct.pack(">III", count - 1, 0, 1000))
            seed.listen(0.01, seed.answer)
            held = [struct.unpack(">I", b)[0] for k, b in others[0].messages if k == HAVE]
        assert held[0] == count - 1 and sum(k == PIECE for f in others for k, _ in f.messages) == 5, held
        return len(held)


@check("share mode goes on after a short last piece, where libtorrent waits for good")
def after_short_piece():
    ours, theirs = repaid(OURS), repaid(THEIRS)
    return [] if ours > 1 and theirs == 1 else ["btorrent has %d pieces and libtorrent %d" % (ours, theirs)]


def overheard(library, seeds):
    """The lines of `peer_log` alerts about one peer that says a little of everything, by direction."""
    with folder(BIG if seeds else None) as path, Node(library, **at(SEED), **TCP, close_redundant_connections=False) as a:
        # One piece is enough, or each would ask for others.
        a.do(hands.add, BIG.bytes, path, **({} if seeds else {"piece_priorities": [4 * (i == 7) for i in range(len(BIG.pieces))]}))
        a.do(hands.heard, ("torrent_checked",))
        f = Fake(BIG, LEECH, (SEED, a.do(hands.port)), extended=True)
        f.listen(0.5)
        f.message(20, b"\0" + bencode({"m": {"ut_pex": 1, "ut_metadata": 2, "lt_donthave": 7}, "reqq": 100, "v": "fake"}))
        if seeds:
            f.message(14 + 1)
            f.message(INTERESTED)
            f.listen(1)
            for start in (0, 16384):
                f.message(REQUEST, struct.pack(">III", 3, start, 16384))
            f.listen(0.5)
            f.message(8, struct.pack(">III", 3, 0, 16384))
            f.message(HAVE, struct.pack(">I", 3))
            f.message(3)
            f.message(9, struct.pack(">H", 6881))
            f.send(bytes(4))
        else:
            f.offer(BIG.data)
            f.message(17, struct.pack(">I", 4))
            f.message(13, struct.pack(">I", 5))
            f.listen(2, f.answer)
            f.message(0)
        f.listen(0.5)
        f.close()
        a.do(hands.heard, ("peer_disconnected", "peer_error"))
        return [x["message"] for x in a.do(hands.rest, 0.5) if x["what"] == "peer_log"]


def spoken(library, seeds):
    """The messages that `overheard` gives, in both directions, and the end. libtorrent also notes what its
    sockets, timers and queues do, and adds the state of its request queue to some messages."""
    lines = [x for x in overheard(library, seeds) if re.search(r"==>|<==|CONNECTION_CLOSED \[ op", x)]
    # The first lines come before libtorrent knows which torrent the peer wants.
    lines = [tell.masked(x, (r"^\S+ ", ""), (r"\.2:\d+", ".2:P"), (r"'yourip': '\w+'", "'yourip'"), (r" (ds|qs|q|dqs|rqs|blk): \S+", "")) for x in lines]
    said = [x for x in lines if "==>" in x]
    # libtorrent gives every peer an upload slot at first and takes it away at once. The last word counts.
    choke = [x for x in said if "CHOKE" in x][-1:]
    return [x for x in lines if x not in said] + sorted(x for x in said if "CHOKE" not in x) + choke


for seeds in (True, False):
    check("the peer log tells of the same messages when a peer %s" % ("asks" if seeds else "gives"))(lambda s=seeds: tell.beside(spoken, s))


def starved(library):
    with Node(library, **at(SEED)) as a:
        # libtorrent adds the line of its source.
        return [tell.masked(tell.words(x), (r" \[system:24 at .*?'open'\]", "")) for x in a.do(hands.starve) if x["what"] == "session_error"]


check("a session says that it cannot follow the machine's addresses")(lambda: tell.beside(starved))
