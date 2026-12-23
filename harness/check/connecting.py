"""Which peers a session connects to, how many at a time, and what a slow line has left for them."""

import concurrent.futures
import contextlib
import select
import socket
import time

import hands
from fake import Fake
from node import Node, OURS, THEIRS
from peers import BIG, CROWD, TCP, at, folder
from settings import WIDE, beside
from tell import LEECH, SEED, SERVER, check, differ

STILL = {"connection_speed": 0, "torrent_connect_boost": 0}


@contextlib.contextmanager
def doors(count):
    """Peers that take a connection and say nothing."""
    with contextlib.ExitStack() as all:
        yield [all.enter_context(socket.create_server((LEECH, 0))) for _ in range(count)]


def knocks(doors, seconds):
    """Who was connected to and when, for so long after the first."""
    came, open, end = [], [], time.monotonic() + 20
    try:
        while (left := end - time.monotonic()) > 0:
            for d in select.select(doors, [], [], left)[0]:
                open.append(d.accept()[0])
                if not came:
                    end = time.monotonic() + seconds
                came.append((time.monotonic(), d))
    finally:
        for s in open:
            s.close()
    return [(t - came[0][0], d) for t, d in came]


def change(h, **settings):
    h.session.apply_settings(settings)


def meet(h, addresses, of=0):
    for a in addresses:
        h.torrents[of].connect_peer(a)


def dialled(library, count, seconds, **settings):
    """The moments at which a download that knows so many peers connects to them."""
    with doors(count) as peers, folder() as target, Node(library, **at(SEED), **TCP, **STILL) as a:
        a.do(hands.add, BIG.bytes, target)
        a.do(meet, [d.getsockname() for d in peers])
        a.do(hands.rest, 0.5)
        a.do(change, **settings)
        return [t for t, _ in knocks(peers, seconds)]


def speed(library, n):
    rate = len(dialled(library, 64, 2.5, connection_speed=n, smooth_connects=False)) / 2.75
    return ["about %d each second" % min((2, 8, 16), key=lambda x: abs(x - rate))]


beside("connection_speed: so many connections are begun each second", speed, 2, 8, 16)


def smooth(library, on):
    """With ten connections at most and no other limit to speak of."""
    came = dialled(library, 30, 8, connection_speed=100, connections_limit=10, smooth_connects=on)
    return ["%d in the end" % len(came), "at once: %s" % (sum(t < 0.5 for t in came) == len(came))]


beside("smooth_connects: near the limit the free connections are not used all at once", smooth, True, False)


def turns(library, every):
    """How many of the first 22 connections go to a finished torrent, beside one that downloads."""
    with doors(30) as leeches, doors(30) as seeds, folder(BIG) as source, folder() as target:
        with Node(library, **at(SEED), **TCP, **STILL, smooth_connects=False, connect_seed_every_n_download=every) as a:
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            a.do(hands.add, WIDE.bytes, target)
            a.do(meet, [d.getsockname() for d in leeches], 0)
            a.do(meet, [d.getsockname() for d in seeds], 1)
            a.do(hands.rest, 0.5)
            a.do(change, connection_speed=22)
            return ["%d of 22" % sum(d in leeches for _, d in knocks(leeches + seeds, 2)[:22])]


beside("connect_seed_every_n_download: finished torrents get one connection after so many for downloads", turns, 1, 2, 10)


def remembered(library, most):
    """How many of 60 peers a paused torrent and a running one keep."""
    lines = []
    for flags in (["paused"], []):
        with folder() as target, Node(library, **at(SEED), **TCP, **STILL, max_paused_peerlist_size=most) as a:
            a.do(hands.add, BIG.bytes, target, flags=flags)
            a.do(meet, [("9.8.7.%d" % i, 6881) for i in range(1, 61)])
            a.do(hands.rest, 0.5)
            lines.append("%s: %r" % (flags, a.do(hands.status, "list_peers")))
    return lines


beside("max_paused_peerlist_size: a paused torrent knows fewer peers", remembered, 20, 1000)


def narrow(library, on):
    """A download whose uploads are held to 1000 bytes a second. What it answers to packets counts, or not."""
    with folder(WIDE) as source, folder() as target:
        with Node(THEIRS, **at(LEECH), **TCP) as b, Node(library, **at(SEED), **TCP, upload_rate_limit=1000, rate_limit_ip_overhead=on) as a:
            b.do(hands.add, WIDE.bytes, source)
            assert b.do(hands.seeding)
            a.do(hands.add, WIDE.bytes, target, [(LEECH, b.do(hands.port))])
            told = {x["warning_code"] for x in a.do(hands.rest, 8) if x["what"] == "performance"}
            got = a.do(hands.status, "total_payload_download")[0]
            # By then half a megabyte with the headers, and several without.
            return ["fast" if got > 2 << 20 else "slow", "told: %r" % sorted(told)]


beside("rate_limit_ip_overhead: headers of packets count against the limits", narrow, True, False)


def rounds(library, interval):
    """When a full session gave up peers for others, within 130 seconds."""
    with folder(BIG) as source:
        with Node(library, **at(SEED), **TCP, connections_limit=8, connections_slack=0, peer_turnover=15, peer_turnover_interval=interval) as a:
            start = time.monotonic()
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            port, fakes = a.do(hands.port), []
            for i in range(8):
                fakes.append(Fake(BIG, CROWD[i], (SEED, port)))
                fakes[-1].listen(0.2)
            # Nobody is there, and it takes as long as this runs until each has failed too often.
            a.do(meet, [(SERVER, port) for port in range(2, 8)])
            # An alert has the time at which it was read, and a peer that says nothing for two minutes would leave.
            while (left := start + 130 - time.monotonic()) > 0:
                heard = a.do(hands.rest, min(left, 10))
                for f in fakes:
                    f.send(bytes(4))
            gone = [x["at"] - start for x in heard if x["what"] == "peer_disconnected" and x["endpoint"][0] != SERVER]
            return ["every %d s: %d rounds" % (interval, len(gone))] + ["%d s later" % (5 * round((b - a) / 5)) for a, b in zip(gone, gone[1:])]


@check("peer_turnover_interval: the time between two rounds")
def between():
    cases = [(library, interval) for library in (THEIRS, OURS) for interval in (15, 100)]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        often, once, *ours = pool.map(lambda x: rounds(*x), cases)
    # After the second round the session is no longer full, so there is no third.
    if len(often) != 2 or not once[0].endswith(": 1 rounds"):
        return ["the setting changes nothing in libtorrent: %r %r" % (often, once)]
    return differ(often + once, ours[0] + ours[1])
