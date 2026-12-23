"""I2P through real routers: two of i2pd that know only each other. libtorrent.sh says in I2PD where the program
is. It has to be 3.0: 2.49, which Ubuntu 24.04 has, crashes when a session opens."""

import base64
import hashlib
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse

import hands
import i2p
import peers
from node import Node, OURS, THEIRS
from tell import bencode, check

I2PD = os.environ.get("I2PD")
# Both checks use the same addresses.
TURN = threading.Lock()
QUIET = "reservedrange = false\nipv6 = false\nnat = false\n[reseed]\nurls =\nyggurls =\n" + "".join(
    "[%s]\nenabled = false\n" % x for x in ("http", "httpproxy", "socksproxy", "nettime", "upnp", "addressbook"))


class Router:
    """A router at one of our addresses, in a network with a number of its own. `known` is the first one there."""

    def __init__(self, folder, address, known=None):
        self.folder = folder
        os.makedirs(folder)
        with open(folder + "/conf", "w") as f:
            f.write(QUIET)
        if known:
            # Where the router keeps those it has heard of. The name is the hash of the identity, which comes first.
            with open(known.info, "rb") as f:
                b = f.read()
            name = base64.b64encode(hashlib.sha256(b[: 387 + int.from_bytes(b[385:387], "big")]).digest(), b"-~").decode()
            os.makedirs(folder + "/data/netDb/r" + name[0])
            shutil.copy(known.info, folder + "/data/netDb/r%s/routerInfo-%s.dat" % (name[0], name))
        self.info = folder + "/data/router.info"
        self.process = subprocess.Popen(
            [I2PD, "--conf=%s/conf" % folder, "--datadir=%s/data" % folder, "--netid=99", "--host=" + address, "--address4=" + address, "--ifname4=lo", "--ipv4",
             "--port=4567", "--floodfill", "--sam.address=" + address, "--sam.port=7656", "--reseed.threshold=0", "--log=stdout", "--loglevel=info"],
            stdout=open(folder + "/log", "w"), stderr=subprocess.STDOUT,
        )
        self.sam = (address, 7656)
        self.settings = {"i2p_hostname": address, "i2p_port": 7656, "i2p_inbound_length": 0, "i2p_outbound_length": 0}
        end = time.monotonic() + 20
        while time.monotonic() < end:
            try:
                socket.create_connection(self.sam, 1).close()
                if os.path.exists(self.info):
                    return
            except OSError:
                pass
            time.sleep(0.2)
        raise RuntimeError("no router: " + self.said())

    def said(self):
        with open(self.folder + "/log") as f:
            return f.read()[-3000:]

    def close(self):
        self.process.kill()
        self.process.wait()


class Tracker:
    """A tracker on I2P that names everybody who asked it."""

    def __init__(self, router):
        self.router, self.requests, self.asked = router, [], []
        self.keeper, f = self.talk()
        self.keeper.sendall(b"SESSION CREATE STYLE=STREAM ID=tracker DESTINATION=TRANSIENT SIGNATURE_TYPE=7 inbound.length=0 outbound.length=0\n")
        if b"RESULT=OK" not in f.readline():
            raise RuntimeError("the tracker has no destination")
        self.keeper.sendall(b"NAMING LOOKUP NAME=ME\n")
        self.destination = f.readline().split(b"VALUE=")[1].strip().decode()
        self.url = "http://%s.b32.i2p/announce" % base64.b32encode(i2p.hash_of(self.destination)).decode().lower().rstrip("=")
        threading.Thread(target=self.run, daemon=True).start()

    def talk(self):
        c = socket.create_connection(self.router.sam)
        f = c.makefile("rb", buffering=0)
        c.sendall(b"HELLO VERSION MIN=3.1 MAX=3.1\n")
        f.readline()
        return c, f

    def run(self):
        try:
            while True:
                c, f = self.talk()
                c.sendall(b"STREAM ACCEPT ID=tracker\n")
                if b"RESULT=OK" in f.readline() and f.readline():
                    threading.Thread(target=self.answer, args=(c, f), daemon=True).start()
        except OSError:
            pass  # The router is gone, and the check over.

    def answer(self, c, f):
        head = b""
        while b"\r\n\r\n" not in head and (b := f.read(4096)):
            head += b
        self.requests.append(head.decode("latin1"))
        own = dict(urllib.parse.parse_qsl(head.split(b" ")[1].decode().split("?")[1], encoding="latin1")).get("ip", "")
        own = i2p.hash_of(own.removesuffix(".i2p"))
        named = b"".join(x for x in self.asked if x != own)
        if own not in self.asked:
            self.asked.append(own)
        body = bencode({"interval": 1800, "peers": named})
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(body), body))
        time.sleep(5)
        c.close()


def through(giver, taker):
    """`taker` downloads from `giver` with nothing but the tracker. Each has a router of its own."""
    nodes, routers = [], []
    with TURN, tempfile.TemporaryDirectory() as folder, peers.folder(i2p.SMALL) as source, peers.folder() as target:
        try:
            routers.append(Router(folder + "/a", "5.6.7.7"))
            routers.append(Router(folder + "/b", "5.6.7.8", routers[0]))
            tracker = Tracker(routers[0])
            for i, library in enumerate((giver, taker)):
                n = Node(library, **routers[i].settings, close_redundant_connections=False)
                nodes.append(n)
                time.sleep(5)
                n.do(i2p.on_i2p, source if i == 0 else target, trackers=[tracker.url], tracker_tiers=[0])
                if i == 0:
                    n.do(hands.heard, ("tracker_reply",), limit=60)
            if not nodes[1].do(hands.seeding, limit=120):
                return ["did not finish", *tracker.requests, *["%s: %s" % (n.library, x["message"]) for n in nodes for x in n.do(hands.rest, 0) if "[1000]" not in x["message"]][-40:], *routers[1].said().splitlines()[-15:]]
            return [] if nodes[1].do(hands.files, target) == nodes[0].do(hands.files, source) else ["the files differ"]
        finally:
            for x in nodes + routers:
                x.close()


if I2PD:
    for giver, taker in peers.WAYS:
        check("I2P: %s downloads from %s through two real routers" % (taker, giver))(lambda g=giver, t=taker: through(g, t))
