"""I2P: a made-up router joins sessions of both libraries. They have to say the same to it, and download over it."""

import base64
import hashlib
import re
import select
import socket
import threading
import time
import urllib.parse

import hands
import peers
import tell
import trackers
from node import Node, OURS, THEIRS
from tell import SEED, bencode, check

TRACKER = "http://tracker.i2p/announce"
PLACE = base64.b64encode(hashlib.shake_128(b"tracker").digest(391), b"-~").decode()
SMALL = tell.Torrent([("a", 300000), ("sub/b", 5)], 32768, announce=TRACKER)


def hash_of(destination):
    return hashlib.sha256(base64.b64decode(destination, b"-~")).digest()


class Bridge:
    """A SAM bridge for the routers of everybody, and a tracker on I2P that names whoever asked it.

    refuses    how often it answers that it can't wait for a peer
    first      the tracker names only the first that asked it
    together   holds back connections between peers until so many are asked for
    slams      hangs up on whoever comes
    """

    def __init__(self, refuses=0, first=False, together=0, slams=False):
        self.refuses, self.first, self.together, self.slams = refuses, first, together, slams
        # Each conversation: when it began, and the lines the other side said. Then what stands in the tracker.
        self.said, self.asked, self.requests = [], [], []
        # The destination of each session by its id, who waits for a peer, and connections that are held back.
        self.names, self.waiting, self.held = {}, {}, []
        self.joined, self.lock = 0, threading.Condition()
        self.door = socket.create_server(("127.0.0.1", 0))
        self.port = self.door.getsockname()[1]
        self.settings = {"i2p_hostname": "127.0.0.1", "i2p_port": self.port}
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            c, _ = self.door.accept()
            lines = []
            self.said.append((time.monotonic(), lines))
            if self.slams:
                c.close()
            else:
                threading.Thread(target=self.serve, args=(c, lines), daemon=True).start()

    def serve(self, c, lines):
        try:
            self.talk(c, c.makefile("rb"), lines)
        except OSError:
            c.close()

    def talk(self, c, f, lines):
        me = None
        while True:
            line = f.readline().decode()
            if not line:
                return c.close()
            lines.append(line.rstrip("\n"))
            words = dict(w.split("=", 1) for w in line.split() if "=" in w)
            if line.startswith("HELLO"):
                c.sendall(b"HELLO REPLY RESULT=OK VERSION=3.1\n")
            elif line.startswith("SESSION CREATE"):
                me = words["ID"]
                self.names[me] = base64.b64encode(hashlib.shake_128(me.encode()).digest(391), b"-~").decode()
                c.sendall(b"SESSION STATUS RESULT=OK DESTINATION=secret\n")
            elif line.startswith("NAMING LOOKUP"):
                name = words["NAME"]
                there = self.names.get(me) if name == "ME" else PLACE if name == "tracker.i2p" else self.find(name)
                # So does i2pd: names are for sessions.
                if not me:
                    c.sendall(("NAMING REPLY RESULT=INVALID_KEY NAME=%s\n" % name).encode())
                elif there:
                    c.sendall(("NAMING REPLY RESULT=OK NAME=%s VALUE=%s\n" % (name, there)).encode())
                else:
                    c.sendall(("NAMING REPLY RESULT=KEY_NOT_FOUND NAME=%s\n" % name).encode())
            elif line.startswith("STREAM ACCEPT"):
                with self.lock:
                    self.refuses -= 1
                    if self.refuses < 0:
                        c.sendall(b"STREAM STATUS RESULT=OK\n")
                        self.waiting[words["ID"]] = c
                        self.lock.notify_all()
                        return
                c.sendall(b'STREAM STATUS RESULT=I2P_ERROR MESSAGE="not now"\n')
                return c.close()
            elif line.startswith("STREAM CONNECT"):
                return self.connect(c, words["ID"], words["DESTINATION"])

    def find(self, name):
        for d in self.names.values():
            if name in (d, base64.b32encode(hash_of(d)).decode().lower().rstrip("=") + ".b32.i2p"):
                return d

    def connect(self, c, who, to):
        if to == PLACE:
            c.sendall(b"STREAM STATUS RESULT=OK\n")
            return self.track(c)
        whom = [i for i, d in self.names.items() if d == to]
        with self.lock:
            self.held.append(c)
            self.lock.notify_all()
            self.lock.wait_for(lambda: len(self.held) >= self.together, 15)
            if not whom or not self.lock.wait_for(lambda: whom[0] in self.waiting, 10):
                c.sendall(b"STREAM STATUS RESULT=CANT_REACH_PEER\n")
                return c.close()
            other = self.waiting.pop(whom[0])
            self.joined += 1
        c.sendall(b"STREAM STATUS RESULT=OK\n")
        # SAM 3.1 names no ports here, and libtorrent would take them for a part of the name.
        other.sendall((self.names[who] + "\n").encode())
        for a, b in ((c, other), (other, c)):
            threading.Thread(target=self.carry, args=(a, b), daemon=True).start()

    def carry(self, a, b):
        try:
            while x := a.recv(1 << 16):
                b.sendall(x)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def track(self, c):
        head = b""
        while b"\r\n\r\n" not in head:
            b = c.recv(4096)
            if not b:
                return
            head += b
        self.requests.append(head.decode("latin1"))
        own = dict(urllib.parse.parse_qsl(head.split(b" ")[1].decode().split("?")[1], encoding="latin1")).get("ip", "")
        own = hash_of(own.removesuffix(".i2p"))
        if own not in self.asked:
            self.asked.append(own)
        named = b"".join(self.asked[:1] if self.first else self.asked)
        body = bencode({"interval": 1800, "peers": named})
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(body), body))
        c.close()

    def words(self):
        """Every conversation without the ids and destinations, in order."""
        rules = ((r"ID=\S+", "ID=X"), (r"DESTINATION=[A-Za-z0-9~-]{100,}=*", "DESTINATION=X"), (r"NAME=\S+\.b32\.i2p", "NAME=X.b32.i2p"))
        return sorted("; ".join(tell.masked(x, *rules) for x in lines) for _, lines in self.said)


def on_i2p(h, folder, **fields):
    """Adds the torrent. The file names a tracker on I2P, and so the torrent is only for I2P."""
    p = h.lt.load_torrent_buffer(SMALL.bytes)
    p.save_path = folder
    for name, x in fields.items():
        setattr(p, name, x)
    p.flags &= ~(h.lt.torrent_flags.paused | h.lt.torrent_flags.auto_managed)
    h.torrents.append(h.session.add_torrent(p))


def they_have(h, of=0):
    """The hash of each peer's destination, and what the module says of the connection."""
    return [[p.i2p_destination().to_bytes(), bool(p.flags & h.lt.peer_info.i2p_socket), list(p.ip)] for p in h.torrents[of].get_peer_info()]


def meet(h, count, limit=80, of=0):
    """Waits until the torrent has so many peers that said who they are."""
    return h.wait(lambda _: sum(not p.flags & (h.lt.peer_info.handshake | h.lt.peer_info.connecting) for p in h.torrents[of].get_peer_info()) == count, limit)


def opening(library, **more):
    bridge = Bridge()
    with Node(library, **bridge.settings, **more) as n:
        n.do(hands.rest, 1.5)
    return bridge.words()


@check("I2P: both open a session at the bridge with the same words")
def same_opening():
    tunnels = {
        "i2p_inbound_quantity": 1, "i2p_outbound_quantity": 2, "i2p_inbound_length": 4, "i2p_outbound_length": 5,
        "i2p_inbound_length_variance": -1, "i2p_outbound_length_variance": 2,
    }
    return tell.differ(opening(THEIRS), opening(OURS)) + tell.differ(opening(THEIRS, **tunnels), opening(OURS, **tunnels))


def swarm(libraries, bridge, counts, **settings):
    """The first seeds, and the others download, all with nothing but the tracker on I2P. Each has to meet
    `counts` peers. Yields nothing and returns what went wrong, with what the bridge heard in `bridge`."""
    wrong, nodes = [], []
    with peers.folder(SMALL) as source, peers.folder() as target:
        try:
            for i, library in enumerate(libraries):
                n = Node(library, **bridge.settings, close_redundant_connections=False, **settings)
                nodes.append(n)
                time.sleep(1)
                n.do(on_i2p, source if i == 0 else "%s/%d" % (target, i))
                if i == 0:
                    assert n.do(hands.seeding), "the seed's files are not whole"
                    time.sleep(7)
            for i, n in enumerate(nodes):
                if not n.do(hands.seeding, limit=40):
                    wrong.append("%d, %s, did not finish: %r" % (i, n.library, [x["message"] for x in n.do(hands.rest, 0)][-15:]))
                elif not n.do(meet, counts):
                    wrong.append("%d, %s, has peers %r" % (i, n.library, n.do(they_have)))
                elif i and n.do(hands.files, "%s/%d" % (target, i)) != nodes[0].do(hands.files, source):
                    wrong.append("the files of %d differ" % i)
                known = {hash_of(d) for d in bridge.names.values()}
                for who, marked, ip in n.do(they_have):
                    if who not in known or not marked or ip[0] != "0.0.0.0":
                        wrong.append("%d, %s, says of a peer: %r" % (i, n.library, (who, marked, ip)))
        finally:
            for n in nodes:
                n.close()
    return wrong


for giver, taker in peers.WAYS:
    check("I2P: %s downloads from %s and finds it through a tracker" % (taker, giver))(lambda g=giver, t=taker: swarm([g, t], Bridge(first=True), 1))
    check("I2P: a session of each hear of each other from one of %s" % giver)(lambda g=giver: swarm([g, OURS, THEIRS], Bridge(first=True), 2))


def asks(library):
    """What the tracker hears first, without what chance chose."""
    bridge = Bridge()
    with Node(library, **bridge.settings) as n, peers.folder() as target:
        time.sleep(1)
        n.do(on_i2p, target)
        n.do(hands.heard, ("tracker_reply",))
    return [tell.masked(r, (r"peer_id=\S{20,}?&", "peer_id=X&"), (r"key=\w+", "key=X"), (r"ip=[A-Za-z0-9~-]{500,}", "ip=X.i2p")) for r in bridge.requests[:1]]


@check("I2P: a tracker on I2P hears the same from both")
def same_announce():
    return tell.differ(asks(THEIRS), asks(OURS))


def after_refusal(library):
    """How often a session asked for a peer in the seconds after the bridge refused once."""
    bridge = Bridge(refuses=1)
    with Node(library, **bridge.settings) as n:
        n.do(hands.rest, 6)
        failed = [tell.words(a) for a in n.do(hands.rest, 0) if a["what"] == "listen_failed"]
    return sum(any(x.startswith("STREAM ACCEPT") for x in lines) for _, lines in bridge.said), failed


@check("I2P: btorrent waits for peers again after the bridge refused once, and libtorrent never does")
def refused_once():
    (theirs, said), (ours, told) = after_refusal(THEIRS), after_refusal(OURS)
    return ([] if (theirs, ours) == (1, 2) else ["libtorrent asked %d times, btorrent %d" % (theirs, ours)]) + tell.differ(said, told)


def without_bridge(library):
    """What a session says when nobody is at the bridge's address."""
    with Node(library, i2p_hostname="127.0.0.1", i2p_port=1) as n:
        n.do(hands.rest, 1.5)
        return [tell.words(a) for a in n.do(hands.rest, 0) if a["what"] == "i2p_alert" or a["what"] == "i2p"][:1]


@check("I2P: both say in the same words that the bridge is not there")
def says_so():
    theirs = without_bridge(THEIRS)
    return tell.differ(theirs, without_bridge(OURS)) or ([] if theirs else ["libtorrent said nothing"])


def nobody(library):
    """What a session says about a tracker whose name nobody has."""
    bridge = Bridge()
    with Node(library, **bridge.settings) as n, peers.folder() as target:
        time.sleep(1)
        n.do(on_i2p, target, trackers=["http://nobody.i2p/announce"], tracker_tiers=[0])
        return [tell.words(a, "torrent_name", "handle") for a in n.do(hands.heard, ("tracker_error",))][:1]


@check("I2P: both say in the same words that nobody has a tracker's name")
def unknown_name():
    theirs = nobody(THEIRS)
    return tell.differ(theirs, nobody(OURS)) or ([] if theirs else ["libtorrent said nothing"])


def comes_back(library, seconds):
    """The whole seconds between the tries to reach a bridge that hangs up."""
    bridge = Bridge(slams=True)
    with Node(library, **bridge.settings) as n:
        n.do(hands.rest, seconds)
    at = [t for t, _ in bridge.said]
    return [round(b - a) for a, b in zip(at, at[1:])]


@check("I2P: btorrent leaves more and more time to a bridge that is gone, and libtorrent a second each time")
def patience():
    theirs, ours = comes_back(THEIRS, 8), comes_back(OURS, 8)
    return [] if set(theirs) == {1} and len(theirs) > 4 and ours == [1, 2, 4] else ["libtorrent %r, btorrent %r" % (theirs, ours)]


def at_once(libraries):
    """How many connections there were after both connected to each other at the same moment, and how many each has."""
    bridge = Bridge(together=2)
    with peers.folder() as target:
        nodes = [Node(x, **bridge.settings, min_reconnect_time=300) for x in libraries]
        try:
            time.sleep(1)
            for i, n in enumerate(nodes):
                n.do(on_i2p, "%s/%d" % (target, i))
            time.sleep(1)
            for n in nodes:
                n.do(again)
            time.sleep(8)
            for n in nodes:
                n.do(hands.rest, 0.5)
            return bridge.joined, [len(n.do(they_have)) for n in nodes]
        finally:
            for n in nodes:
                n.close()


def again(h, of=0):
    h.torrents[of].force_reannounce(0, -1, h.lt.reannounce_flags_t.ignore_min_interval)


@check("I2P: of two connections made at once btorrent keeps one, and libtorrent has to make a third")
def one_stays():
    theirs, ours = at_once([THEIRS, THEIRS]), at_once([OURS, OURS])
    return [] if theirs[0] > 2 and ours == (2, [1, 1]) else ["libtorrent %r, btorrent %r" % (theirs, ours)]


def outside(library, mixed):
    """Whom a session asks off I2P for a torrent that is on I2P: a web seed, a tracker and a peer."""
    bridge = Bridge()
    web, seed = trackers.Web({"/announce": (200, bencode({"interval": 1800, "peers": b""}))}), trackers.Web({})
    door = socket.create_server((SEED, 0))
    with Node(library, **bridge.settings, allow_i2p_mixed=mixed, outgoing_interfaces="", enable_outgoing_utp=False) as n, peers.folder() as target:
        time.sleep(1)
        fields = {
            "trackers": [TRACKER, "http://%s:%d/announce" % (web.socket.getsockname()[0], web.port)], "tracker_tiers": [0, 1],
            "url_seeds": ["http://%s:%d/" % (seed.socket.getsockname()[0], seed.port)], "peers": [door.getsockname()],
        }
        n.do(on_i2p, target, **fields)
        n.do(hands.rest, 6)
    met = {"tracker": web.requests, "web seed": seed.requests, "peer": select.select([door], [], [], 0)[0]}
    return sorted(k for k, x in met.items() if x)


@check("I2P: a torrent on I2P reaches nobody else in btorrent unless allow_i2p_mixed is on")
def stays_in():
    theirs, ours = ((outside(x, False), outside(x, True)) for x in (THEIRS, OURS))
    mixed = ["peer", "web seed"]
    return [] if ours == ([], mixed) and theirs[1] == mixed and theirs[0] != mixed else ["libtorrent %r, btorrent %r" % (theirs, ours)]
