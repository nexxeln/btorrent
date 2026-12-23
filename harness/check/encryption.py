"""Encryption: btorrent and libtorrent agree on whether and how to encrypt, whatever each one's settings are."""

import time

import hands
from fake import Fake
from node import Node, OURS, THEIRS
from peers import BIG, TCP, UTP, at, folder
from tell import LEECH, SEED, check, differ

DISABLED, ENABLED, FORCED = 2, 1, 0
PLAINTEXT, RC4, BOTH = 1, 2, 3
WAYS = [(THEIRS, THEIRS), (OURS, THEIRS), (THEIRS, OURS)]


def policy(which, level, prefer_rc4):
    return {"in_enc_policy": which, "out_enc_policy": which, "allowed_enc_level": level, "prefer_rc4": prefer_rc4}


USUAL = policy(ENABLED, BOTH, False)
# A peer that takes only encrypted connections is first tried in the clear, and then again after this time.
STAYING = {"close_redundant_connections": False, "min_reconnect_time": 1}


def sealed(h, of=0):
    """How each peer of a torrent is encrypted, as its flags say."""
    p = h.lt.peer_info
    return ["%s%s" % ("rc4 " * bool(x.flags & p.rc4_encrypted), "handshake only" * bool(x.flags & p.plaintext_encrypted)) for x in h.torrents[of].get_peer_info()]


def meeting(giver, taker, up, down, reverse=False, magnet=False, way=TCP):
    """What both sides say of their connection when one has downloaded from the other. With `reverse` it is the seed
    that connects."""
    link = "magnet:?xt=urn:btih:" + BIG.hash.hex()
    with folder(BIG) as source, folder() as target:
        with Node(giver, **at(SEED), **way, **up, **STAYING) as a, Node(taker, **at(LEECH), **way, **down, **STAYING) as b:
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding), "the seed's files are not whole"
            b.do(hands.add, link if magnet else BIG.bytes, target, [] if reverse else [(SEED, a.do(hands.port))])
            if reverse:
                a.do(hands.connect, (LEECH, b.do(hands.port)))
            if not b.do(hands.seeding):
                return ["not finished", *[x["message"] for x in b.do(hands.rest, 0) if x["what"].startswith("peer")][-10:]]
            assert len(a.do(sealed)) == len(b.do(sealed)) == 1, "the connection is gone"
            same = a.do(hands.files, source) == b.do(hands.files, target)
            return ["the files are the same: %s" % same, "the seed says %r" % a.do(sealed), "the other says %r" % b.do(sealed)]


def alike(*arguments, **more):
    """Compares libtorrent with itself to btorrent with libtorrent, on either side."""
    theirs, *ours = [meeting(giver, taker, *arguments, **more) for giver, taker in WAYS]
    return [line for x in ours for line in differ(theirs, x)]


# The names and settings are those of libtorrent's simulation/test_pe_crypto.cpp.
CASES = {
    "pe_disabled": policy(DISABLED, PLAINTEXT, False),
    "forced_plaintext": policy(FORCED, PLAINTEXT, False),
    "forced_rc4": policy(FORCED, RC4, True),
    "forced_both": policy(FORCED, BOTH, False),
    "forced_both_prefer_rc4": policy(FORCED, BOTH, True),
    "enabled_plaintext": policy(ENABLED, PLAINTEXT, False),
    "enabled_rc4": policy(ENABLED, RC4, False),
    "enabled_both": policy(ENABLED, BOTH, False),
    "enabled_both_prefer_rc4": policy(ENABLED, BOTH, True),
}
for name, settings in CASES.items():
    check("test_pe_crypto.%s" % name)(lambda s=settings: alike(s, USUAL) + alike(USUAL, s))


@check("test_pe_crypto.disabled_failing")
def refused():
    wrong = []
    for giver, taker in WAYS:
        for up, down in ((DISABLED, FORCED), (FORCED, DISABLED)):
            with folder(BIG) as source, folder() as target:
                with Node(giver, **at(SEED), **TCP, **policy(up, BOTH, up == FORCED)) as a, Node(taker, **at(LEECH), **TCP, **policy(down, BOTH, down == FORCED)) as b:
                    a.do(hands.add, BIG.bytes, source)
                    assert a.do(hands.seeding)
                    b.do(hands.add, BIG.bytes, target, [(SEED, a.do(hands.port))])
                    ended = b.do(hands.heard, ("peer_error", "peer_disconnected"))
                    time.sleep(1)
                    if not ended or b.do(hands.status, "total_done") != [0]:
                        wrong.append("%s to %s with %d and %d: %r" % (giver, taker, up, down, ended[:1]))
    return wrong


STRICT = policy(FORCED, BOTH, True)
check("test_metadata_extension.ut_metadata_encryption_reverse")(lambda: alike(STRICT, STRICT, reverse=True, magnet=True))
check("test_metadata_extension.ut_metadata_encryption_utp")(lambda: alike(STRICT, STRICT, magnet=True, way=UTP))


def knock(h, address, flags):
    h.torrents[0].connect_peer(address, 0, flags)


@check("pex_encryption says that a peer takes encrypted connections")
def told():
    def one(library):
        lines = []
        with folder(BIG) as source, Node(library, **at(SEED), **TCP, **USUAL) as a:
            a.do(hands.add, BIG.bytes, source)
            assert a.do(hands.seeding)
            for name, flags in (("encryption", 1), ("nothing", 0), ("uTP", 4)):
                door = Fake(BIG, LEECH, None).door
                a.do(knock, (LEECH, door.getsockname()[1]), flags)
                door.settimeout(20)
                s = door.accept()[0]
                s.settimeout(20)
                first = b""
                while len(first) < 20:
                    first += s.recv(20 - len(first))
                lines.append("a peer known for %s hears a handshake in the clear: %s" % (name, first == b"\x13BitTorrent protocol"))
        return lines

    return differ(one(THEIRS), one(OURS))
