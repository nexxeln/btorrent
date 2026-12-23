"""What a node is told to do with its session. The functions run on the node, and `h` is its `Host`."""

import hashlib
import os
import resource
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
    """Calls the session, or torrent number `of`. A pair of a type's name and a value makes one of that type."""
    from node import value

    arguments = [getattr(h.lt, a[0])(a[1]) if isinstance(a, tuple) and a[0] in ("sha1_hash", "sha256_hash") else a for a in arguments]
    return value(getattr(h.session if of is None else h.torrents[of], name)(*arguments))


def unset(h, flag, of=0):
    h.torrents[of].unset_flags(getattr(h.lt.torrent_flags, flag))


def connect(h, address, of=0):
    h.torrents[of].connect_peer(address)


def forbid_connecting(h):
    """From now on the system refuses every connect of this process with EPERM, as some sandboxes do."""
    import ctypes
    import platform
    import struct

    connect, seccomp = {"x86_64": (42, 317), "aarch64": (203, 277)}[platform.machine()]
    # Load the call's number, skip one unless it is connect, answer EPERM, allow.
    steps = [(0x20, 0, 0, 0), (0x15, 0, 1, connect), (0x06, 0, 0, 0x00050001), (0x06, 0, 0, 0x7FFF0000)]
    filters = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *s) for s in steps))
    program = struct.pack("HxxxxxxQ", len(steps), ctypes.addressof(filters))
    c = ctypes.CDLL(None, use_errno=True)
    # PR_SET_NO_NEW_PRIVS, then SECCOMP_SET_MODE_FILTER for every thread.
    assert c.prctl(38, 1, 0, 0, 0) == 0 and c.syscall(seccomp, 1, 1, program) == 0, ctypes.get_errno()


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


def queue(h, of=0):
    """The started pieces, with the state, the peer, the bytes and the size of each block."""
    return [
        (p["piece_index"], [(int(b["state"]), b["peer"][0] if b["peer"] else None, b["num_peers"], b["bytes_progress"], b["block_size"]) for b in p["blocks"]])
        for p in h.torrents[of].get_download_queue()
    ]


def gone(h, of=0):
    """Waits until a torrent has no peers."""
    return h.wait(lambda _: not h.torrents[of].get_peer_info(), 5)


def has(h, count, of=0, limit=20):
    """Waits until a torrent has so many pieces."""
    return h.wait(lambda _: h.torrents[of].status().num_pieces >= count, limit)


def doors(h):
    """The TCP ports this process listens on."""
    own = {os.readlink("/proc/self/fd/" + x) for x in os.listdir("/proc/self/fd") if os.path.lexists("/proc/self/fd/" + x)}
    out = set()
    for name in ("tcp", "tcp6"):
        with open("/proc/self/net/" + name) as f:
            for line in list(f)[1:]:
                x = line.split()
                if x[3] == "0A" and "socket:[%s]" % x[9] in own:
                    out.add(int(x[1].rsplit(":", 1)[1], 16))
    return sorted(out)


def busy(h):
    """Processor time that each thread of this process has used, in ticks."""
    out = []
    for name in os.listdir("/proc/self/task"):
        with open("/proc/self/task/%s/stat" % name) as f:
            x = f.read().rsplit(")", 1)[1].split()
        out.append(int(x[11]) + int(x[12]))
    return sorted(out, reverse=True)


def checking(h, limit, most):
    """How many torrents had their files checked at once at most, whether more than `most` were for long, whether
    the check of a paused one went on, and whether all of them are done.

    When a torrent's turn comes before that of one that is checked already, both libraries start it and then pause
    the other, which first ends the reads it began. So for a moment there is one more. What counts is how many are
    checked whenever a check ends, and that there are too many for less than a fifth of the time."""
    end, seen, still, went_on = time.monotonic() + limit, 0, {}, False
    # Those whose files are to be checked, that may run, and whose check is over.
    due, free, over, counts, told = set(), set(), set(), [], []

    def follow():
        """Takes in the new alerts, and names the torrents that were let go on."""
        nonlocal seen
        went = set()
        for a in h.hear()[seen:]:
            name = a.get("torrent_name")
            if a["what"] == "torrent_resumed":
                free.add(name)
                went.add(name)
            elif a["what"] == "torrent_paused":
                free.discard(name)
            elif a["what"] == "state_changed" and a["message"].endswith(": checking"):
                due.add(name)
            elif a["what"] == "torrent_checked":
                # A torrent that is done is paused before it says so.
                counts.append(len((due & free) - over | {name}))
                over.add(name)
            told.append((a["at"], len((due & free) - over)))
        seen = len(h.alerts)
        return went

    while time.monotonic() < end and len(counts) < len(h.torrents):
        moved = follow()
        now = {s.name: s.progress for s in (t.status() for t in h.torrents) if s.name not in free | over}
        # Whoever was let go on in the meantime may have moved.
        again = follow()
        went_on = went_on or any(now[n] != still[n] for n in (now.keys() & still.keys()) - moved - again)
        still = {n: x for n, x in now.items() if n not in again}
        h.session.wait_for_alert(5)
    long = sum(b[0] - a[0] for a, b in zip(told, told[1:]) if a[1] > most)
    return max(counts, default=0), long * 5 > told[-1][0] - told[0][0], went_on, all(t.status().is_seeding for t in h.torrents)


def nodes(h, count, limit=10):
    """Waits until the DHT knows so many nodes."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        h.session.post_session_stats()
        h.wait(lambda alerts: alerts and alerts[-1]["what"] == "session_stats", 0.3)
        told = [a["values"]["dht.dht_nodes"] for a in h.alerts if a["what"] == "session_stats" and "values" in a]
        if told and told[-1] >= count:
            return True
    return False


def watch(h, seconds, start):
    """The time since `start` and the bytes received by then, ten times a second, until the torrent is complete."""
    out = []
    while time.monotonic() - start < seconds:
        s = h.torrents[0].status()
        out.append((round(time.monotonic() - start, 2), s.total_download))
        if s.is_seeding:
            break
        time.sleep(0.1)
    return out


def starve(h):
    """Has the session follow the machine's addresses when the process may not open one more file, and gives what it
    said of that."""
    h.session.apply_settings({"enable_ip_notifier": False})
    h.wait(lambda _: False, 0.5)
    seen, taken = len(h.alerts), []
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    try:
        while True:
            taken.append(os.open("/dev/null", os.O_RDONLY))
    except OSError:
        pass
    for connections in (100, 101):
        h.session.apply_settings({"enable_ip_notifier": True, "connections_limit": connections})
    h.wait(lambda _: False, 0.5)
    for fd in taken:
        os.close(fd)
    return h.alerts[seen:]


def view(h, torrent, folder, peer, first, count, limit=60):
    """Adds a torrent and wants `count` pieces from `first` on at once, as a player does. Returns all pieces in
    the order in which they were finished until these had been read, and what was read."""
    add(h, torrent, folder, [peer])
    t = h.torrents[-1]
    h.wait(lambda _: t.status().has_metadata, limit)
    for i in range(count):
        t.set_piece_deadline(first + i, i * 100, h.lt.deadline_flags_t.alert_when_available)
    read, order = {}, []
    end = time.monotonic() + limit
    while len(read) < count and time.monotonic() < end:
        h.session.wait_for_alert(50)
        for a in h.session.pop_alerts():
            if a.what() == "read_piece":
                read[a.piece] = bytes(a.buffer)
            elif a.what() == "piece_finished":
                order.append(a.piece_index)
    return order, read


def capped(h, files, limits):
    """What `connections_limit` becomes in a session that starts while the process may have `files` files open, and
    then with each of the other limits."""
    import resource

    resource.setrlimit(resource.RLIMIT_NOFILE, (files, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    from node import QUIET

    session, out = h.lt.session(dict(QUIET, connections_limit=limits[0])), []
    out.append(session.get_settings()["connections_limit"])
    for limit in limits[1:]:
        session.apply_settings({"connections_limit": limit})
        out.append(session.get_settings()["connections_limit"])
    return out
