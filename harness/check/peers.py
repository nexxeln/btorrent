"""Peers: btorrent and libtorrent download from each other, and end connections and turn peers away alike."""

import contextlib
import itertools
import os
import tempfile
import time

import hands
import tell
import trackers
from fake import CHOKE, INTERESTED, UNCHOKE, Fake
from node import Node, OURS, THEIRS
from tell import LEECH, LEECH6, SEED, SEED6, SERVER, bencode, check

TCP = {"enable_outgoing_utp": False, "enable_incoming_utp": False}
UTP = {"enable_outgoing_tcp": False, "enable_incoming_tcp": False}
SETTLED = ("peer_error", "peer_disconnected", "peer_blocked")
BIG = tell.Torrent([("a", 700000), ("sub/b", 5), ("sub/c", 1300000)], 65536)


def at(address):
    """Settings for a session that has only this address."""
    return {"listen_interfaces": ("[%s]:0" if ":" in address else "%s:0") % address, "outgoing_interfaces": address}


@contextlib.contextmanager
def folder(torrent=None):
    """A folder that goes away again, with the files of a torrent in it."""
    with tempfile.TemporaryDirectory(prefix="beside-") as path:
        for name, data in torrent.files if torrent else ():
            to = os.path.join(path, *(["folder"] if len(torrent.files) > 1 else []), name)
            os.makedirs(os.path.dirname(to), exist_ok=True)
            with open(to, "wb") as f:
                f.write(data)
        yield path


@contextlib.contextmanager
def pair(giver, taker, addresses=(SEED, LEECH), torrent=BIG, magnet=None, flags=(), **settings):
    """A seed on one library and a session of the other that wants its torrent and knows the seed's address."""
    with folder(torrent) as source, folder() as target:
        with Node(giver, **at(addresses[0]), **settings) as a, Node(taker, **at(addresses[1]), **settings) as b:
            a.do(hands.add, torrent.bytes, source)
            assert a.do(hands.seeding), "the seed's files are not whole"
            b.do(hands.add, magnet or torrent.bytes, target, [(addresses[0], a.do(hands.port))], flags)
            yield a, b, source, target


def fetched(giver, taker, seen=lambda a, b: [], **more):
    """Lets one download from the other. Says what went wrong, and `seen` may look at both when it is done."""
    with pair(giver, taker, **more) as (a, b, source, target):
        if not b.do(hands.seeding):
            return ["not finished: %r" % b.do(hands.status, "state", "progress"), *[x["message"] for x in b.do(hands.rest, 0)][-20:]]
        wrong = seen(a, b)
        if a.do(hands.files, source) != b.do(hands.files, target):
            wrong.append("the files differ")
        return wrong


WAYS = [(OURS, THEIRS), (THEIRS, OURS)]


def over_utp(a, b):
    """Whether each says that it met its one peer over uTP."""
    told = [(n.library, [x["message"] for x in n.do(hands.heard, ("peer_connect",))]) for n in (a, b)]
    return ["%s: %r" % t for t in told if len(t[1]) != 1 or "(uTP)" not in t[1][0]]


for giver, taker in WAYS:
    for kind, addresses in (("IPv4", (SEED, LEECH)), ("IPv6", (SEED6, LEECH6))):
        way = "%s downloads from %s over %%s and %s" % (taker, giver, kind)
        check(way % "TCP")(lambda g=giver, t=taker, d=addresses: fetched(g, t, addresses=d, **TCP))
        check("BEP 29: " + way % "uTP")(lambda g=giver, t=taker, d=addresses: fetched(g, t, over_utp, addresses=d, **UTP))


def peerless(alerts):
    """Alerts as lines without what the system or chance chose: the ports, and the peer ids of real sessions."""
    return [tell.masked(tell.words(x), (r"(\d+\.\d+\.\d+\.\d+):\d+", r"\1:PORT"), (r"[\[(]('\d+\.\d+\.\d+\.\d+'), \d+[\])]", r"(\1, PORT)"),
                        (r"\('pid', b['\"]-XX.*?['\"]\)", "('pid', ID)")) for x in alerts]


def endings(library, act, settings, other={}, giver=THEIRS, **more):
    """How the session of `library` tells of a connection that `act(watched, other)` ends. The other is always
    libtorrent's."""
    with folder(BIG) as source, folder() as target:
        with Node(library, **at(SEED), **settings) as a, Node(THEIRS, **at(LEECH), **dict(settings, **other)) as b:
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            b.do(hands.add, BIG.bytes, target, [(SEED, a.do(hands.port))], **more)
            a.do(hands.heard, ("peer_connect",))
            act(a, b)
            a.do(hands.heard, SETTLED)
            told = [x for x in a.do(hands.rest, 0.5) if x["what"] in SETTLED + ("ip_ban",)]
            # btorrent says that an address is blocked before the connection is closed, libtorrent after.
            return sorted(peerless(told))


ENDINGS = {
    "the peer pauses the torrent": (lambda a, b: b.do(hands.call, "pause", of=0), {}),
    "the peer blocks our address": (lambda a, b: b.do(hands.block, SEED, SEED), {}),
    "we pause the torrent": (lambda a, b: a.do(hands.call, "pause", of=0), {}),
    "we block its address": (lambda a, b: a.do(hands.block, LEECH, LEECH), {}),
    "both are done": (lambda a, b: None, {"close_redundant_connections": False}),
}

for (name, (act, other)), (kind, settings) in itertools.product(ENDINGS.items(), (("TCP", TCP), ("uTP", UTP))):
    slow = {} if "done" in name else {"upload_rate_limit": 200000}
    check("a connection over %s ends: %s" % (kind, name))(
        lambda act=act, s=dict(settings, **slow), o=other: tell.differ(endings(THEIRS, act, s, o), endings(OURS, act, s, o)))


@check("the IP filter keeps peers from connecting and from being connected to", waits="the filter at accept")
def filtered():
    def one(library):
        with folder(BIG) as source, folder() as target, Node(library, **at(SEED), **TCP) as a, Node(THEIRS, **at(LEECH), **TCP) as b:
            a.do(hands.block, "5.6.7.2", "5.6.7.3")
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            b.do(hands.add, BIG.bytes, target, [(SEED, a.do(hands.port))])
            a.do(hands.heard, ("peer_blocked",))
            time.sleep(1)
            assert b.do(hands.status, "progress") == [0], "the blocked address got something"
            # The other way around, and an address just outside the range.
            banned, free = Fake(BIG, "5.6.7.3", None), Fake(BIG, "5.6.7.4", None)
            a.do(hands.call, "pause", of=0)
            a.do(hands.call, "resume", of=0)
            a.do(hands.connect, ("5.6.7.3", banned.port))
            a.do(hands.connect, ("5.6.7.4", free.port))
            free.accept()
            banned.door.settimeout(0.5)
            with contextlib.suppress(TimeoutError):
                banned.door.accept()
                raise AssertionError("connected to a blocked address")
            free.listen(0.5)
            return peerless(x for x in a.do(hands.rest, 0.5) if x["what"] in ("peer_blocked", "incoming_connection", "peer_connect"))

    return tell.differ(one(THEIRS), one(OURS))


# Some are in our own network of 256 addresses, some in that of 65,536, and some far away, which BEP 40 tells apart.
CROWD = ["5.6.7.2", "23.45.67.89", "5.6.7.4", "5.6.200.1", "5.6.7.6", "5.99.1.1", "198.41.0.4", "5.6.201.7"]


def crowd(library, act, count=6, tracker=None, most=None, **settings):
    """A seed with these settings, and peers with an address each that come one after another. Gives what `act`
    makes of them, and how each connection that ended did."""
    with folder(BIG) as source, Node(library, **at(SEED), **TCP, **settings) as a:
        a.do(hands.add, BIG.bytes, source, trackers=[tracker] if tracker else [])
        assert a.do(hands.seeding)
        if tracker:
            a.do(hands.heard, ("external_ip",))
        if most:
            a.do(hands.call, "set_max_connections", most, of=0)
        port, fakes = a.do(hands.port), []
        for i in range(count):
            fakes.append(Fake(BIG, CROWD[i], (SEED, port)))
            fakes[-1].listen(0.2)
        lines = act(fakes)
        ended = [x for x in a.do(hands.rest, 0.5) if x["what"] in SETTLED + ("performance",)]
        return lines + sorted(peerless(ended))


def staying(fakes):
    return ["%s stays: %s" % (f.address, f.listen(0.5)) for f in fakes]


check("no more connections than the session may have", waits="connections_limit at accept")(lambda: tell.differ(*[
    crowd(x, staying, connections_limit=3, connections_slack=0) for x in (THEIRS, OURS)]))


@check("BEP 40: a full torrent keeps the peers that rank highest")
def priority():
    def one(library):
        web = trackers.Web({"/announce": (200, bencode({"interval": 1800, "peers": b"", "external ip": bytes([5, 6, 7, 1])}))})
        return crowd(library, staying, 8, "http://%s:%d/announce" % (SERVER, web.port), 3)

    return tell.differ(one(THEIRS), one(OURS))


def unchoked(fakes):
    """Asks for data on every connection, and counts how many may have some at the same time."""
    for f in fakes:
        f.message(INTERESTED)
    counts, end = [], time.monotonic() + 5
    while time.monotonic() < end:
        for f in fakes:
            f.listen(0.02)
        last = [[k for k, _ in f.messages if k in (CHOKE, UNCHOKE)][-1:] == [UNCHOKE] for f in fakes]
        counts.append(sum(last))
    return ["at most %d and in the end %d of %d peers are unchoked" % (max(counts), counts[-1], len(fakes))]


for slots in (1, 2, 5):
    check("no more than %d peers are unchoked when the settings say so" % slots)(lambda n=slots: tell.differ(*[
        crowd(x, unchoked, unchoke_slots_limit=n, allowed_fast_set_size=0) for x in (THEIRS, OURS)]))


LIMIT = 400000


def paced(giver, taker, up={}, down={}):
    """Downloads with a limit on one side. Says when more came than the limit lets through, or when it took longer
    than it had to. The headers of the packets count too, 40 bytes for each 1460, but not in the status."""
    with folder(BIG) as source, folder() as target:
        with Node(giver, **at(SEED), **TCP, **up) as a, Node(taker, **at(LEECH), **TCP, **down) as b:
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            start = time.monotonic()
            b.do(hands.add, BIG.bytes, target, [(SEED, a.do(hands.port))])
            seen = b.do(hands.watch, 40, start)
    # Both give out what a limit allows in steps, at most half a second at a time, and a block may be on its way.
    sent = [(t, n * 1500 // 1460) for t, n in seen]
    wrong = ["%.2f s: %d bytes, and the limit allows %d" % (t, n, LIMIT * (t + 0.5) + 16384) for t, n in sent if n > LIMIT * (t + 0.5) + 16384]
    took, least = sent[-1][0], sent[-1][1] / LIMIT
    if not 0 < seen[-1][1] - len(BIG.data) < len(BIG.data) // 100:
        wrong.append("the status counts %d bytes" % seen[-1][1])
    if took < least - 0.5 or (OURS in (giver, taker) and took > 1.25 * least + 1):
        wrong.append("it took %.2f s, and %d bytes at %d a second take %.2f s" % (took, sent[-1][1], LIMIT, least))
    return ["%s to %s: %s" % (giver, taker, x) for x in wrong]


check("a limit of 400 kB/s for uploads lets through that much and no more")(
    lambda: paced(OURS, THEIRS, up={"upload_rate_limit": LIMIT}) + paced(THEIRS, THEIRS, up={"upload_rate_limit": LIMIT}))
check("a limit of 400 kB/s for downloads lets through that much and no more")(
    lambda: paced(THEIRS, OURS, down={"download_rate_limit": LIMIT}) + paced(THEIRS, THEIRS, down={"download_rate_limit": LIMIT}))


@check("a seed that sends wrong bytes is banned")
def spoiled():
    def one(library):
        with folder() as target, Node(library, **at(SEED), **TCP) as a:
            a.do(hands.add, BIG.bytes, target)
            a.do(hands.heard, ("torrent_checked",))
            bad = Fake(BIG, LEECH, (SEED, a.do(hands.port)))
            gone = not bad.seed(bytes(len(BIG.data)), 15)
            told = [x for x in a.do(hands.rest, 0.5) if x["what"] in SETTLED + ("peer_ban", "peer_connect")]
            # Banned for good: it does not get past the handshake again.
            again = Fake(BIG, LEECH, (SEED, a.do(hands.port)))
            again.listen(2)
            return ["hung up: %s, and again: %s" % (gone, not again.open)] + peerless(told)

    return tell.differ(one(THEIRS), one(OURS))


@check("BEP 53: a magnet link that names files gets only those")
def chosen():
    names = tell.Torrent([("f%d" % i, 70000 + i) for i in range(8)], 16384)
    link = "magnet:?xt=urn:btih:%s&so=0,2,4-6" % names.hash.hex()

    def one(taker, giver):
        with folder(names) as source, folder() as target:
            with Node(giver, **at(SEED), **TCP) as a, Node(taker, **at(LEECH), **TCP) as b:
                a.do(hands.add, names.bytes, source)
                assert a.do(hands.seeding)
                b.do(hands.add, link, target, [(SEED, a.do(hands.port))])
                b.do(hands.heard, ("torrent_finished",))
                time.sleep(0.5)
                there, whole = b.do(hands.files, target), a.do(hands.files, source)
                right = sorted(k for k, x in there.items() if whole.get(k) == x)
                return ["whole: %r" % right, "%r" % b.do(hands.status, "state", "total_wanted", "total_wanted_done", "is_finished", "is_seeding"),
                        "%r" % b.do(hands.call, "get_file_priorities", of=0)]

    return tell.differ(one(THEIRS, THEIRS), one(OURS, THEIRS)) + tell.differ(one(THEIRS, THEIRS), one(THEIRS, OURS))


@check("BEP 20: a peer id starts with the fingerprint, and names the same client to both")
def named():
    texts = [b"-%s%s-abcdefghijkl" % (c, v) for c in (b"LT", b"lt", b"BT", b"UT", b"TR", b"qB", b"DE", b"AZ", b"zz", b"KT") for v in (b"1234", b"0B3f")]
    texts += [b"M4-3-6--abcdefghijkl", b"S58B-----abcdefghijk", b"exbc01abcdefghijklmn", b"Mbrst1-1-5abcdefghij", b"-LT12", b"\xff" * 20]

    def one(library):
        with folder(BIG) as source, Node(library, **at(SEED), peer_fingerprint="-YY9876-", **TCP) as a:
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            port, lines = a.do(hands.port), []
            for text in texts:
                f = Fake(BIG, LEECH, (SEED, port), text.ljust(20, b"\0"))
                f.listen(0.1)
                lines += ["%r is %r" % (text, x[0]) for x in a.do(hands.peers, "client")] + ["we are %r" % f.theirs[:8], "with chance behind: %s" % (len(set(f.theirs[8:])) > 3)]
                f.close()
                a.do(hands.gone)
            return lines

    return tell.differ(one(THEIRS), one(OURS))
