"""Peers through others: the DHT without a tracker, and an introduction to a peer behind a firewall."""

import re
import time

import hands
import tell
from node import Node, OURS, THEIRS
from peers import BIG, SETTLED, TCP, UTP, at, folder
from tell import LEECH, SEED, check

DHT = dict(TCP, enable_dht=True, dht_restrict_routing_ips=False, dht_restrict_search_ips=False, dht_ignore_dark_internet=False)
THIRD, FAR = "5.6.7.3", "5.99.1.1"


@check("BEP 5: a magnet link without trackers finds its peers through the DHT")
def trackerless():
    link = "magnet:?xt=urn:btih:%s" % BIG.hash.hex()
    wrong = []
    # The one in the middle only knows the DHT. It is of the library that the two others are not.
    for giver, middle, taker in ((OURS, THEIRS, OURS), (THEIRS, OURS, THEIRS), (OURS, OURS, THEIRS), (THEIRS, THEIRS, OURS)):
        with folder(BIG) as source, folder() as target, Node(middle, **at(THIRD), **DHT) as c:
            with Node(giver, **at(SEED), **DHT) as a, Node(taker, **at(LEECH), **DHT) as b:
                port = c.do(hands.port)
                for n in (a, b):
                    n.do(hands.call, "add_dht_node", (THIRD, port))
                    assert n.do(hands.nodes, 1), "%s does not know the node" % n.library
                a.do(hands.add, BIG.bytes, source)
                assert a.do(hands.seeding)
                a.do(hands.call, "force_dht_announce", of=0)
                if not c.do(hands.heard, ("dht_announce",)):
                    wrong.append("%s did not announce to %s" % (giver, middle))
                b.do(hands.add, link, target)
                if not b.do(hands.seeding):
                    wrong.append("%s found nothing of %s through %s" % (taker, giver, middle))
                elif a.do(hands.files, source) != b.do(hands.files, target):
                    wrong.append("the files differ")
    return wrong


@check("BEP 45: a session with two addresses has a DHT node on each")
def homes():
    def one(library):
        with Node(THEIRS, **at(THIRD), **DHT) as c, Node(library, listen_interfaces="%s:0,%s:0" % (SEED, FAR), **DHT) as a:
            a.do(hands.call, "add_dht_node", (THIRD, c.do(hands.port)))
            a.do(hands.nodes, 1)
            a.do(hands.call, "dht_get_peers", ("sha1_hash", BIG.hash))
            time.sleep(1)
            asked = {}
            for x in c.do(hands.rest, 0.2):
                m = x["what"] == "dht_pkt" and re.match(rb".*2:id20:(.{20}).*1:y1:qe$", x["pkt_buf"], re.S)
                if m and x["message"].startswith("<=="):
                    asked[re.search(r"\[(\S+?):", x["message"]).group(1)] = m.group(1)
            # A node takes a new id when it learns its address (BEP 42), so the last one counts.
            return ["asked from %r, with an id for each: %s" % (sorted(asked), len(set(asked.values())) == len(asked))]

    return tell.differ(one(THEIRS), one(OURS))


@check("BEP 55: a peer in the middle introduces two behind firewalls to each other")
def introduced():
    wrong = []
    utp = dict(UTP, peer_connect_timeout=3, min_reconnect_time=2)
    for giver, middle, taker in ((OURS, THEIRS, THEIRS), (THEIRS, THEIRS, OURS), (OURS, OURS, THEIRS), (THEIRS, OURS, OURS)):
        way = "%s to %s through %s" % (giver, taker, middle)
        with folder(BIG) as source, folder() as target, folder() as nothing, Node(middle, listen_interfaces="7.8.1.1:6900,7.8.2.1:6900", download_rate_limit=20000, **utp) as c:
            with Node(giver, "wall1", listen_interfaces="7.8.1.2:0", **utp) as a, Node(taker, "wall2", listen_interfaces="7.8.2.2:0", **utp) as b:
                # The one in the middle is too slow to help.
                c.do(hands.add, BIG.bytes, nothing)
                # The seed is told of nobody, or both would call at the same time and need no introduction.
                a.do(hands.add, BIG.bytes, source, [("7.8.1.1", 6900)], ("disable_pex",))
                assert a.do(hands.seeding)
                c.do(hands.heard, ("peer_connect",))
                time.sleep(1)
                b.do(hands.add, BIG.bytes, target, [("7.8.2.1", 6900)])
                if not b.do(hands.seeding, limit=40):
                    wrong += [way + " failed"] + ["%s: %s" % (n.library, x["message"]) for n in (a, b) for x in n.do(hands.rest, 0) if x["what"] in SETTLED + ("peer_connect",) or "= HOLEPUNCH" in x["message"].replace(">", "=").replace("<", "=")][:25]
                elif a.do(hands.files, source) != b.do(hands.files, target):
                    wrong.append(way + ": the files differ")
                elif not any("HOLEPUNCH [" in x["message"] for x in b.do(hands.rest, 0)):
                    wrong.append(way + " went without an introduction")
    return wrong
