"""Trackers: made-up ones say the same to both libraries, which have to ask and report alike."""

import socket
import struct
import threading
import time

import tell
from node import Node, OURS, THEIRS
from tell import LEECH6, SEED, SEED6, SERVER, SERVER6, bencode, check

ONE = tell.Torrent()


class Web:
    """An HTTP tracker. `answers` has the status and body for each path, and None says nothing at all."""

    def __init__(self, answers, address=SERVER):
        self.answers, self.requests = answers, []
        self.socket = socket.create_server((address, 0), family=socket.AF_INET6 if ":" in address else socket.AF_INET)
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            c, _ = self.socket.accept()
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        head = b""
        while b"\r\n\r\n" not in head:
            b = c.recv(4096)
            if not b:
                return
            head += b
        self.requests.append(head.decode("latin1"))
        answer = self.answers.get(head.split(b" ")[1].split(b"?")[0].decode(), (404, b"not here"))
        if answer is None:
            return time.sleep(60)
        c.sendall(b"HTTP/1.1 %d Fine\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (answer[0], len(answer[1]), answer[1]))
        c.close()


class Udp:
    """A UDP tracker of BEP 15 that names `peers`, or refuses with `refusal`. Keeps the announces."""

    def __init__(self, address=SERVER, peers=b"", refusal=None):
        self.packets, self.peers, self.refusal = [], peers, refusal
        self.socket = socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((address, 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            b, who = self.socket.recvfrom(4096)
            action, transaction = struct.unpack(">II", b[8:16])
            if action:
                self.packets.append(b)
            if action and self.refusal:
                out = struct.pack(">II", 3, transaction) + self.refusal
            elif action == 0:
                out = struct.pack(">IIQ", 0, transaction, 77)
            elif action == 1:
                out = struct.pack(">IIIII", 1, transaction, 1800, 4, 3) + self.peers
            else:
                out = struct.pack(">IIIII", 2, transaction, 5, 7, 6)
            self.socket.sendto(out, who)


def add(h, torrent, trackers, **fields):
    p = h.lt.add_torrent_params()
    p.ti = h.lt.torrent_info(h.lt.bdecode(torrent))
    p.save_path = "/nowhere"
    p.trackers = [url for url, _ in trackers]
    p.tracker_tiers = [tier for _, tier in trackers]
    p.flags = 0
    for name, x in fields.items():
        setattr(p, name, x)
    h.torrents.append(h.session.add_torrent(p))
    return h.torrents[-1]


def said(*kinds):
    return lambda alerts: any(a["what"] in kinds for a in alerts)


def tracker_lines(alerts):
    # libtorrent's module cannot hand out `tracker_list_alert.trackers`. `entry` compares the same list.
    return [tell.words(a, "trackers") for a in alerts if a["what"].startswith(("tracker", "scrape", "external"))]


def entry(t, now):
    """What a torrent knows of one of its trackers, with times from now on, to ten seconds."""
    t = dict(t)

    def state(x):
        x = dict(x)
        for name in ("next_announce", "min_announce"):
            if name in x:
                x[name] = "never" if x[name] < 0 else round((x[name] - now) / 10) * 10
        x["last_error"] = sorted(x["last_error"].items())
        return sorted(x.items())

    ends = [[e["local_address"], [state(x) for x in e["info_hashes"]]] for e in t.pop("endpoints")]
    return "entry %r %r" % (sorted((k, v) for k, v in t.items() if k in ("url", "trackerid", "tier", "fail_limit", "source", "verified")), ends)


def announce(h, torrent, url, scrape):
    t = add(h, torrent, [(url, 0)])
    if not h.wait(said("tracker_reply", "tracker_error")):
        return ["no answer"]
    if scrape:
        t.scrape_tracker()
        h.wait(said("scrape_reply", "scrape_failed"))
    t.post_trackers()
    h.wait(said("tracker_list"))
    time.sleep(0.2)
    return tracker_lines(h.hear()) + [entry(x, time.time()) for x in t.trackers()]


def tidy(port, address=SERVER):
    """Replaces the ports the system chose, the key of a session and the random part of its peer id."""
    name = "[%s]" % address if ":" in address else address
    return lambda line: tell.masked(
        line.replace("%s:%d" % (name, port), "TRACKER"), (r"(5\.6\.7\.1|\[2a01::1\]):\d+", r"\1:PORT"),
        (r"[\[(]'(5\.6\.7\.1|2a01::1)', \d+[\])]", r"('\1', PORT)"), (r"\bkey=[0-9A-F]+", "key=KEY"), (r"\bport=\d+", "port=PORT"),
        (r"(peer_id=-XX1230-)[^&]+", r"\1REST"),
    )


FULL = {"interval": 1800, "min interval": 60, "complete": 3, "incomplete": 4, "downloaded": 9, "peers": bytes([5, 6, 7, 2, 0, 9, 5, 6, 7, 2, 0, 10])}
ANSWERS = {
    "ok": ((200, bencode(FULL)), (200, bencode({"files": {ONE.hash: {"complete": 5, "incomplete": 6, "downloaded": 7}}}))),
    "a list of peers": ((200, bencode({"interval": 1800, "peers": [{"ip": "5.6.7.2", "port": 9, "peer id": b"q" * 20}]})), None),
    "a warning, an id and our address": (
        (200, bencode({"interval": 1800, "peers": b"", "warning message": "be careful", "tracker id": "abc", "external ip": bytes([5, 6, 7, 1])})), None),
    "a refusal": ((200, bencode({"failure reason": "go away"})), (200, bencode({"failure reason": "go away too"}))),
    "nonsense": ((200, b"<html>"), (200, b"<html>")),
    "a scrape without the torrent": ((200, bencode(FULL)), (200, bencode({"files": {}}))),
    "status 500": ((500, b"oh"), (500, b"oh")),
    "status 404": ((404, b"oh"), (404, b"oh")),
    "no peers": ((200, bencode({"interval": 1800})), None),
}


def http(answer, address=SERVER, local=SEED, **settings):
    """Both announce to a tracker with this answer. Compares alerts, what is known after, and the requests."""
    asks = []

    def one(library):
        web = Web({"/announce": answer[0], "/scrape": answer[1]} if answer[1] else {"/announce": answer[0]}, address)
        host = "[%s]" % address if ":" in address else address
        with Node(library, listen_interfaces="[%s]:0" % local if ":" in local else local + ":0", **settings) as node:
            lines = node.do(announce, ONE.bytes, "http://%s:%d/announce" % (host, web.port), answer[1] is not None)
        return [tidy(web.port, address)(x) for x in lines + [y for r in web.requests for y in r.split("\r\n")]]

    return tell.differ(one(THEIRS), one(OURS))


for name, answer in ANSWERS.items():
    check("an HTTP tracker answers: " + name)(lambda answer=answer: http(answer))


@check("an HTTP tracker on IPv6 gives IPv6 peers")
def http6():
    peers = socket.inet_pton(socket.AF_INET6, LEECH6) + b"\0\x09"
    return http(((200, bencode({"interval": 1800, "peers6": peers, "external ip": socket.inet_pton(socket.AF_INET6, SEED6)})), None), SERVER6, SEED6)


def udp(address, local, path="/announce?a=b&long=" + "x" * 300, without=None, **more):
    """The announce and the scrape a UDP tracker gets, option by option, and what is told of its answers."""

    def one(library):
        tracker = Udp(address, **more)
        inside = "[%s]" % address if ":" in address else address
        with Node(library, listen_interfaces="[%s]:0" % local if ":" in local else local + ":0") as node:
            lines = node.do(announce, ONE.bytes, "udp://%s:%d%s" % (inside, tracker.port, path), True)
            port = node.do(listen_port)
        for b in tracker.packets:
            action = struct.unpack(">I", b[8:12])[0]
            if action == 1:
                assert struct.unpack(">H", b[96:98])[0] == port
                # Without the transaction, the random part of the peer id, the key and the port.
                lines.append("announce %s %s %s %s %s" % (b[:12].hex(), b[16:44], b[56:84].hex(), b[84:88].hex(), b[92:96].hex()))
                lines.append("options %r" % b[98:])
            else:
                lines.append("scrape %s %s" % (b[:12].hex(), b[16:].hex()))
        assert library == THEIRS or not without or any(without in x for x in lines)
        return [tidy(tracker.port, address)(x).replace(without or "\0", "") for x in lines]

    return tell.differ(one(THEIRS), one(OURS))


def listen_port(h):
    return h.session.listen_port()


check("a UDP tracker gets the path and query of its address")(lambda: udp(SERVER, SEED, peers=bytes([5, 6, 7, 2, 0, 9])))
check("a UDP tracker without a path")(lambda: udp(SERVER, SEED, ""))
check("a UDP tracker on IPv6")(lambda: udp(SERVER6, SEED6, peers=socket.inet_pton(socket.AF_INET6, LEECH6) + b"\0\x09"))


@check("a UDP tracker refuses")
def udp_refuses():
    # libtorrent means to tell the reason, but hands on the packet from its first byte, a zero that ends the text.
    # btorrent tells it.
    return udp(SERVER, SEED, "/announce", without="go away", refusal=b"go away")


def tiers(h, torrent, trackers, count):
    """Announces to a list of trackers, and tells which were asked in the end."""
    add(h, torrent, trackers)
    h.wait(lambda alerts: sum(a["what"] in ("tracker_reply", "tracker_error") for a in alerts) >= count, 20)
    time.sleep(1)
    alerts = h.hear()
    return [tell.words(a, "trackers") for a in alerts if a["what"].startswith("tracker")] + [entry(x, time.time()) for x in h.torrents[0].trackers()]


def multitracker(shape, count, **settings):
    """`shape` is a tier for each tracker, and whether it answers."""

    def one(library):
        webs, urls = [], []
        for tier, good in shape:
            web = Web({"/announce": (200, bencode(FULL)) if good else (200, bencode({"failure reason": "no"}))})
            webs.append(web)
            urls.append(("http://%s:%d/announce" % (SERVER, web.port), tier))
        # libtorrent 2.1.2 mixes up the names of these two: its table of names has them in another order than its enum.
        swap = {"announce_to_all_trackers": "announce_to_all_tiers", "announce_to_all_tiers": "announce_to_all_trackers"}
        named = {swap[k]: x for k, x in settings.items()} if library == THEIRS else settings
        with Node(library, listen_interfaces=SEED + ":0", **named) as node:
            lines = node.do(tiers, ONE.bytes, urls, count)
        for i, web in enumerate(webs):
            lines = [x.replace("%s:%d" % (SERVER, web.port), "TRACKER%d" % i) for x in lines]
            lines.append("tracker %d was asked %d times" % (i, len(web.requests)))
        # Trackers asked at the same time answer in any order.
        return sorted(tidy(0)(x) for x in lines)

    return tell.differ(one(THEIRS), one(OURS))


check("BEP 12: the next tier is asked when the first refuses")(lambda: multitracker([(0, False), (1, True), (2, True)], 2))
check("BEP 12: one tracker that answers is enough")(lambda: multitracker([(0, True), (1, True)], 1))
check("BEP 12: every tier, when the settings say so")(lambda: multitracker([(0, True), (1, True), (2, False)], 3, announce_to_all_tiers=True))
check("BEP 12: every tracker of a tier, when the settings say so")(lambda: multitracker([(0, True), (0, True), (1, True)], 2, announce_to_all_trackers=True))
check("BEP 12: every tracker there is")(lambda: multitracker([(0, True), (0, False), (1, True), (2, True)], 4, announce_to_all_trackers=True, announce_to_all_tiers=True))
check("BEP 12: all of them refuse")(lambda: multitracker([(0, False), (1, False)], 2))
