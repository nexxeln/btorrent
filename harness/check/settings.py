"""Settings: each changes in btorrent what it changes in libtorrent."""

import contextlib
import re
import socket
import struct
import time

import hands
import tell
import trackers
from fake import BITFIELD, HAVE, PIECE, REQUEST, UNCHOKE, Fake
from node import Node, OURS, THEIRS
from peers import BIG, CROWD, SETTLED, TCP, at, crowd, folder, pair, peerless, staying
from tell import LEECH, SEED, SERVER, bencode, check


def beside(name, run, *values):
    """Compares what `run(library, value)` tells for each value. In libtorrent the first and the last have to
    make a difference."""

    @check(name)
    def compare():
        theirs, ours = ([[str(v)] + run(x, v) for v in values] for x in (THEIRS, OURS))
        if theirs[0][1:] == theirs[-1][1:]:
            return ["the setting changes nothing in libtorrent: %r" % theirs]
        return tell.differ(sum(theirs, []), sum(ours, []))


def everything(f):
    """The peer says that it has all pieces."""
    n = len(f.torrent.pieces)
    f.message(BITFIELD, bytes(sum(128 >> b for b in range(8) if i + b < n) for i in range(0, n, 8)))


def counter(h, name):
    """One of the session's counters."""
    seen = len(h.alerts)
    h.session.post_session_stats()
    h.wait(lambda alerts: any(a["what"] == "session_stats" for a in alerts[seen:]))
    return [a["values"][name] for a in h.alerts[seen:] if a["what"] == "session_stats"][-1]


def refused(library, address, forbid):
    with folder() as target, Node(library, **TCP) as a:
        if forbid:
            a.do(hands.forbid_connecting)
        a.do(hands.add, BIG.bytes, target, [(address, 7000)])
        a.do(hands.heard, ("peer_disconnected",))
        time.sleep(1.5)
        names = ["peer." + x for x in ("perm_peers", "no_access_peers", "connection_attempts", "missed_connection_attempts", "connect_timeouts", "error_outgoing_peers", "error_peers", "disconnected_peers")]
        return peerless(a.do(hands.heard, ("peer_disconnected",))) + ["%s %d" % (n, a.do(counter, n)) for n in names]


def met(library, case):
    """What a seed counts when five peers connect to it, of which it turns some away at once."""
    more = {"limit": {"connections_limit": 2, "connections_slack": 1}}.get(case, {})
    with folder(BIG) as source, Node(library, **at(SEED), **TCP, **more) as a:
        if case != "no torrent":
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
        if case == "filter":
            a.do(hands.block, "5.6.7.2", "5.6.7.4")
        if case == "paused":
            a.do(hands.call, "pause", of=0)
            a.do(hands.heard, ("torrent_paused",))
        fakes = []
        for address in CROWD[:5]:
            fakes.append(Fake(BIG, address, (SEED, a.do(hands.port))))
            fakes[-1].listen(0.3)
        time.sleep(1.5)
        told = [x for x in a.do(hands.rest, 0.5) if x["what"] == "incoming_connection"]
        return ["%s: %d peers counted, %d alerts" % (case, a.do(counter, "peer.incoming_connections"), len(told))]


beside("incoming_connections counts only peers that got in", met, "nothing", "filter", "limit", "no torrent", "paused")


# The route to 7.9.9.9 is prohibited, see libtorrent.sh.
for what, address, forbid in (("a route", "7.9.9.9", False), ("a sandbox", LEECH, True)):
    check("a connection that %s forbids counts under the system's reason" % what)(lambda a=address, f=forbid: tell.differ(refused(THEIRS, a, f), refused(OURS, a, f)))


def ticks(library, ms):
    """How long the session's ticks are apart, to the next of the values that are tried."""
    with Node(library, tick_interval=ms) as a:
        first, start = a.do(counter, "net.on_tick_counter"), time.monotonic()
        time.sleep(4)
        n = a.do(counter, "net.on_tick_counter") - first
        apart = (time.monotonic() - start) * 1000 / max(n, 1)
        return ["about %d ms apart" % min((100, 500, 2000), key=lambda x: abs(x - apart))]


beside("tick_interval: the session ticks as often as it says", ticks, 100, 500, 2000)


def full(fakes):
    for f in fakes:
        everything(f)
    return staying(fakes)


beside("close_redundant_connections: seeds stay connected to a seed only when it is off",
       lambda x, on: crowd(x, full, 2, close_redundant_connections=on), True, False)


def bored(fakes):
    """Which peers that want nothing are sent away, and whether that takes as long as the setting says."""
    start, gone = time.monotonic(), []
    while time.monotonic() - start < 9:
        for f in fakes:
            if f.open and not f.listen(0.05):
                gone.append(time.monotonic() - start)
    return ["%d left" % len(gone)] + ["in time" if 2 < s < 7 else "after %.1f s" % s for s in gone]


beside("inactivity_timeout: peers without interest leave after it when connections run out",
       lambda x, s: crowd(x, bored, 3, inactivity_timeout=s, connections_limit=7), 3, 600)


def pieces(library, most):
    """What becomes of a peer that has piece 25 of a torrent without metadata, and of metadata with 31 pieces."""
    link = "magnet:?xt=urn:btih:%s" % BIG.hash.hex()
    with folder() as target, Node(library, **at(SEED), **TCP, max_piece_count=most) as a:
        a.do(hands.add, link, target)
        f = Fake(BIG, LEECH, (SEED, a.do(hands.port)))
        f.listen(0.2)
        f.message(HAVE, struct.pack(">I", 25))
        lines = ["stays: %s" % f.listen(1)] + peerless(x for x in a.do(hands.rest, 0.5) if x["what"] in SETTLED)
    with pair(THEIRS, library, magnet=link, **TCP, max_piece_count=most) as (a, b, _, _):
        b.do(hands.heard, ("metadata_received", "metadata_failed"))
        told = [x for x in b.do(hands.rest, 0.5) if x["what"].startswith("metadata")][:1]
        return lines + ["%s %r" % (x["message"], x.get("error")) for x in told]


beside("max_piece_count: a torrent may not have more pieces", pieces, 0x200000, 20)


@contextlib.contextmanager
def deaf(address):
    """A port that never answers, because its queue of connections is full."""
    with contextlib.ExitStack() as all:
        door = all.enter_context(socket.socket())
        door.bind((address, 0))
        door.listen(0)
        for _ in range(4):
            s = all.enter_context(socket.socket())
            s.setblocking(False)
            s.connect_ex(door.getsockname())
        time.sleep(0.1)
        yield door.getsockname()


def about(what, seconds, limit):
    return "%s after its %d s" % (what, limit) if limit <= seconds < limit + 2.5 else "%s after %.1f s" % (what, seconds)


def connecting(library, limit):
    with folder() as target, deaf(LEECH) as address, Node(library, **at(SEED), **TCP, peer_connect_timeout=limit) as a:
        a.do(hands.add, BIG.bytes, target)
        start = time.monotonic()
        a.do(hands.connect, address)
        end = a.do(hands.heard, SETTLED)[0]
        return [about(peerless([end])[0], end["at"] - start, limit)]


beside("peer_connect_timeout: a peer has so long to answer", connecting, 1, 5)


def silent(library, limit):
    """A peer that is asked for pieces and sends none."""
    with folder() as target, Node(library, **at(SEED), **TCP, piece_timeout=limit) as a:
        a.do(hands.add, BIG.bytes, target)
        a.do(hands.heard, ("torrent_checked",))
        f = Fake(BIG, LEECH, (SEED, a.do(hands.port)))
        everything(f)
        f.message(UNCHOKE)
        asked = []
        f.listen(limit + 4, lambda kind, _: asked.append(time.monotonic()) if kind == REQUEST else None)
        told = [x for x in a.do(hands.rest, 0.1) if x["what"] == "peer_snubbed"]
        return [about(x["what"], x["at"] - asked[0], limit) for x in told[:1]]


beside("piece_timeout: a peer that sends nothing for so long is snubbed", silent, 1, 5)


def asked(library, trouble=False, **settings):
    """What a tracker is told of a download: how much came, how much of it for nothing, and how many peers are wanted."""
    web = trackers.Web({"/announce": (200, bencode({"interval": 1800, "peers": b""}))})
    with folder() as target, Node(library, **at(SEED), **TCP, **settings) as a:
        a.do(hands.add, BIG.bytes, target, trackers=["http://%s:%d/announce" % (SERVER, web.port)])
        # libtorrent tells nothing of a download that ends before the tracker has answered.
        a.do(hands.heard, ("tracker_reply",))
        f = Fake(BIG, LEECH, (SEED, a.do(hands.port)))
        everything(f)
        f.message(UNCHOKE)

        served = []

        def answer(kind, body):
            if kind == REQUEST:
                piece, start, length = struct.unpack(">III", body)
                i = piece * BIG.piece + start
                # The last block is short, and either library may ask for it early.
                again = trouble and length == 16384 and len(served) < 12
                if again:
                    served.append(i)
                for _ in range(2 if again else 1):
                    f.message(PIECE, body[:8] + BIG.data[i : i + length])

        end = time.monotonic() + 20
        while time.monotonic() < end and not any("event=completed" in r for r in web.requests):
            f.listen(0.1, answer)
            if not f.open:
                time.sleep(0.1)
        names = ("event", "downloaded", "redundant", "numwant")
        return [" ".join("%s=%s" % (n, (re.search(r"[?&]%s=([^& ]*)" % n, r) or [0, "none"])[1]) for n in names) for r in web.requests]


beside("num_want: trackers are asked for so many peers", lambda x, n: asked(x, num_want=n), 200, 7)
beside("report_redundant_bytes: trackers are told what came for nothing", lambda x, on: asked(x, True, report_redundant_bytes=on), True, False)
beside("report_true_downloaded: what came for nothing counts as downloaded", lambda x, on: asked(x, True, report_true_downloaded=on), True, False)


WIDE = tell.Torrent([("wide", 24 << 20)], 1 << 20)


def shared(library, seconds):
    """Whether two peers of the same speed get pieces of their own, or send blocks of the same ones."""
    with folder() as target, Node(library, **at(SEED), **TCP, whole_pieces_threshold=seconds, max_out_request_queue=8) as a:
        a.do(hands.add, WIDE.bytes, target)
        # libtorrent hangs up on a peer that comes before that.
        a.do(hands.heard, ("torrent_checked",))
        fakes = [Fake(WIDE, address, (SEED, a.do(hands.port))) for address in (LEECH, "5.6.7.3")]
        for f in fakes:
            everything(f)
            f.message(UNCHOKE)
        givers, waiting = {}, [[], []]
        end, turn = time.monotonic() + 20, time.monotonic()
        while time.monotonic() < end and sum(map(len, givers.values())) < 24 * 64 and all(f.open for f in fakes):
            for i, f in enumerate(fakes):
                f.listen(0.001, lambda kind, body, w=waiting[i]: w.append(body) if kind == REQUEST else None)
            if time.monotonic() < turn:
                continue
            turn += 0.02
            for i, f in enumerate(fakes):
                now, waiting[i][:] = waiting[i][:4], waiting[i][4:]
                for body in now:
                    piece, start, length = struct.unpack(">III", body)
                    f.message(PIECE, body[:8] + WIDE.data[piece * WIDE.piece + start :][:length])
                    givers.setdefault(piece, []).append(i)
        # Those begun once it was known how fast the peers are.
        late = list(givers.values())[12:]
        assert len(late) == 12, "only %d pieces came" % len(givers)
        n = sum(len(set(g)) > 1 for g in late)
        return ["most pieces come from both" if n > len(late) / 2 else "most pieces come from one"]


beside("whole_pieces_threshold: a fast peer gets whole pieces to itself", shared, 20, 0)
