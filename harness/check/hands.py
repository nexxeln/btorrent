"""What a node is told to do with its session. The functions run on the node, and `h` is its `Host`."""

import hashlib
import os
import time

FLAGS = ("seed_mode", "upload_mode", "share_mode", "apply_ip_filter", "paused", "auto_managed", "sequential_download")


def add(h, torrent, folder, peers=(), flags=(), **fields):
    """Adds a torrent file's bytes or a magnet link, not paused and not auto-managed. Returns its number."""
    p = h.lt.add_torrent_params()
    if isinstance(torrent, bytes):
        p.ti = h.lt.torrent_info(h.lt.bdecode(torrent))
    else:
        p = h.lt.parse_magnet_uri(torrent)
    p.save_path = folder
    p.peers = list(peers)
    p.flags = h.lt.torrent_flags.apply_ip_filter
    for name in flags:
        p.flags |= getattr(h.lt.torrent_flags, name)
    for name, x in fields.items():
        setattr(p, name, x)
    h.torrents.append(h.session.add_torrent(p))
    return len(h.torrents) - 1


def port(h):
    h.wait(lambda _: h.session.listen_port() != 0)
    return h.session.listen_port()


def call(h, name, *arguments, of=None):
    """Calls the session, or torrent number `of`."""
    from node import value

    return value(getattr(h.session if of is None else h.torrents[of], name)(*arguments))


def connect(h, address, of=0):
    h.torrents[of].connect_peer(address)


def seeding(h, of=0, limit=20):
    """Waits until the torrent is complete."""
    return h.wait(lambda _: h.torrents[of].status().is_seeding, limit)


def heard(h, kinds, count=1, limit=20):
    """Waits for so many alerts of these kinds. Returns all there are."""
    h.wait(lambda alerts: sum(a["what"] in kinds for a in alerts) >= count, limit)
    return [a for a in h.alerts if a["what"] in kinds]


def rest(h, seconds):
    """Listens for a while. Returns all alerts so far."""
    h.wait(lambda _: False, seconds)
    return h.alerts


def status(h, *names, of=0):
    from node import value

    s = h.torrents[of].status()
    return [str(getattr(s, n)) if n == "state" else value(getattr(s, n)) for n in names]


def peers(h, *names, of=0):
    """These fields of every peer of a torrent."""
    from node import value

    return [[value(getattr(p, n)) for n in names] for p in h.torrents[of].get_peer_info()]


def files(h, folder):
    """The size and hash of every file below a folder, by name."""
    out = {}
    for top, _, names in os.walk(folder):
        for n in names:
            path = os.path.join(top, n)
            with open(path, "rb") as f:
                out[os.path.relpath(path, folder)] = (os.path.getsize(path), hashlib.file_digest(f, "sha1").hexdigest())
    return out


def block(h, first, last):
    f = h.lt.ip_filter()
    f.add_rule(first, last, 1)
    h.session.set_ip_filter(f)


def make(h, folder, names, piece, version):
    """A torrent of files that are there, as libtorrent makes it. `version` is v1, v2 or hybrid."""
    fs = h.lt.file_storage()
    for n in names:
        fs.add_file(n, os.path.getsize(os.path.join(folder, n)))
    flags = {"v1": h.lt.create_torrent.v1_only, "v2": h.lt.create_torrent.v2_only, "hybrid": 0}[version]
    t = h.lt.create_torrent(fs, piece, flags)
    h.lt.set_piece_hashes(t, folder)
    b = h.lt.bencode(t.generate())
    return b, h.lt.make_magnet_uri(h.lt.torrent_info(h.lt.bdecode(b)))


def gone(h, of=0):
    """Waits until a torrent has no peers."""
    return h.wait(lambda _: not h.torrents[of].get_peer_info(), 5)
