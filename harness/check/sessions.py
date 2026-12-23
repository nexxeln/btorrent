"""Sessions: many torrents at once, large files and checking files."""

import hashlib
import os
import time

import hands
import tell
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
