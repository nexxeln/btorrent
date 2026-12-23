"""Sessions, torrents in them, and the alerts they send."""

import atexit
import datetime
import os
import socket
import threading
import time
import weakref

from . import _native
from . import _tables
from . import _values
from . import _wire
from ._native import reader
from ._values import add_torrent_params
from ._values import address
from ._values import announce_entry
from ._values import deprecated
from ._values import depr
from ._values import endpoint
from ._values import ENUMS
from ._values import error_from
from ._values import error_code
from ._values import i32
from ._values import i64
from ._values import index
from ._values import info_hash_from
from ._values import info_hash_t
from ._values import instance
from ._values import ip_filter
from ._values import listed
from ._values import named
from ._values import number
from ._values import file_of
from ._values import file_text
from ._values import path_of
from ._values import path_text
from ._values import raw
from ._values import refuse
from ._values import renamed_files
from ._values import sha1_hash
from ._values import sha256_hash
from ._values import string
from ._values import torrent_info
from ._values import truth
from ._values import u8
from ._values import u32

_flags = _values.flags


def _bad_handle():
    e = RuntimeError("invalid torrent handle used [libtorrent:20]")
    e.fault = ("libtorrent", 20)
    return e


# What a state is called in libtorrent, by its number in btorrent.
_STATES = (7, 1, 2, 3, 4, 5)
_WARNINGS = (0, 1, 2, 3, 4, 5, 6, 0, 9, 10)


def _state(i):
    return named("torrent_status.states", _STATES[i])


def _until(at):
    """Nanoseconds until a time on the session's clock, and 0 for one that is over or not set."""
    return max(at - time.monotonic_ns(), 0) if at else 0


def _seconds(n):
    return datetime.timedelta(seconds=n)


def _moment(seconds):
    return datetime.datetime.fromtimestamp(seconds) if seconds else None


# States of a torrent


class _Fields:
    """A class whose attributes are read from a dictionary, with a value for each at first."""


def _readable(cls, fields):
    for name in fields:
        setattr(cls, name, property(lambda self, name=name: self._get(name)))
    cls.__module__ = "libtorrent"
    return cls


class torrent_status:
    def __init__(self):
        self._v = {}

    def _get(self, name):
        if name in self._v:
            x = self._v[name]
            return x() if callable(x) else x
        x = _STATUS[name]
        return x() if callable(x) else x

    def __eq__(self, other):
        return self._get("handle") == other._get("handle") if isinstance(other, torrent_status) else NotImplemented

    __hash__ = object.__hash__


_STATUS = {
    "handle": lambda: torrent_handle(), "torrent_file": None, "state": lambda: _state(0), "is_seeding": False,
    "is_finished": False, "has_metadata": False, "progress": 0.0, "progress_ppm": 0, "next_announce": lambda: _seconds(0),
    "current_tracker": "", "total_download": 0, "total_upload": 0, "total_payload_download": 0, "total_payload_upload": 0,
    "total_failed_bytes": 0, "total_redundant_bytes": 0, "download_rate": 0, "upload_rate": 0, "download_payload_rate": 0,
    "upload_payload_rate": 0, "num_seeds": 0, "num_peers": 0, "num_complete": -1, "num_incomplete": -1, "list_seeds": 0,
    "list_peers": 0, "connect_candidates": 0, "pieces": list, "verified_pieces": list, "num_pieces": 0, "total_done": 0,
    "total": 0, "total_wanted_done": 0, "total_wanted": 0, "distributed_full_copies": 0, "distributed_fraction": 0,
    "distributed_copies": 0.0, "block_size": 0, "num_uploads": 0, "num_connections": 0, "uploads_limit": 0,
    "connections_limit": 0, "upload_limit": -1, "download_limit": -1, "storage_mode": lambda: named("storage_mode_t", 1),
    "up_bandwidth_queue": 0, "down_bandwidth_queue": 0, "all_time_upload": 0, "all_time_download": 0, "seed_rank": 0,
    "has_incoming": False, "errc": lambda: error_code(), "error_file": -1, "name": "", "save_path": "", "added_time": 0,
    "completed_time": 0, "last_seen_complete": 0, "queue_position": 0, "need_save_resume": False, "need_save_resume_data": 0,
    "moving_storage": False, "announcing_to_trackers": False, "announcing_to_lsd": False, "announcing_to_dht": False,
    "info_hash": lambda: sha1_hash(), "info_hashes": lambda: info_hash_t(), "last_upload": None, "last_download": None,
    "active_duration": lambda: _seconds(0), "finished_duration": lambda: _seconds(0), "seeding_duration": lambda: _seconds(0),
    "flags": 0, "renamed_files": lambda: renamed_files(),
}
_readable(torrent_status, _STATUS)
torrent_status.info_hash = property(_values.warning("info_hash", torrent_status.info_hash.fget))
torrent_status.states = ENUMS["torrent_status.states"]
for _n, _x in torrent_status.states.names.items():
    setattr(torrent_status, _n, _x)

_read_status = reader("TorrentStatus")
_BLOCK = 16384
_UPLOAD_MODE = 1 << _values.TORRENT_FLAGS["upload_mode"]
_UNSAVED = (("counters", 8), ("progress", 16), ("config", 32), ("state", 64), ("metadata", 128))


def _unsaved(u):
    return sum(bit for name, bit in _UNSAVED if getattr(u, name))


# The flags a torrent tells about. The others only matter while it is added.
_TOLD = sum(
    1 << n for k, n in _values.TORRENT_FLAGS.items()
    if k not in ("duplicate_is_error", "update_subscribe", "need_save_resume", "no_verify_files", "default_dont_download")
)


def _told(s):
    """libtorrent turns upload mode on when the disk is full."""
    return _values.flags_from(s.flags) & _TOLD | (_UPLOAD_MODE if s.disk_full else 0)


def _limit(core, i, way, n):
    """No limit is -1 until a program sets one, and 0 when it then takes it away."""
    return n if n or (i, way) in core.limited else -1


def _status(core, s):
    done, wanted = s.total_wanted_done, s.total_wanted
    ppm = done * 1000000 // wanted if wanted else (1000000 if s.has_metadata and s.state >= 4 else 0)
    handle = torrent_handle()
    handle._core, handle._id = core, s.torrent
    names = renamed_files()
    names._names = dict(s.renamed_files)
    st = torrent_status()
    st._v = {
        "handle": handle, "torrent_file": handle.torrent_file if s.has_metadata else lambda: torrent_info(info_hash_from(s.info_hash)), "state": _state(s.state),
        "is_seeding": s.state == 5, "is_finished": s.state >= 4, "has_metadata": s.has_metadata, "progress": ppm / 1000000,
        "progress_ppm": ppm, "next_announce": datetime.timedelta(microseconds=s.next_announce // 1000),
        "current_tracker": s.current_tracker.decode(), "total_download": s.total_download, "total_upload": s.total_upload,
        "total_payload_download": s.total_payload_download, "total_payload_upload": s.total_payload_upload,
        "total_failed_bytes": s.total_failed_bytes, "total_redundant_bytes": s.total_redundant_bytes,
        "download_rate": s.download_rate, "upload_rate": s.upload_rate, "download_payload_rate": s.payload_download_rate,
        "upload_payload_rate": s.payload_upload_rate, "num_seeds": s.seeds, "num_peers": s.peers,
        "num_complete": -1 if s.scrape_complete is None else s.scrape_complete,
        "num_incomplete": -1 if s.scrape_incomplete is None else s.scrape_incomplete, "list_seeds": s.known_seeds,
        "list_peers": s.known_peers, "connect_candidates": s.connect_candidates, "pieces": s.pieces,
        "verified_pieces": s.verified_pieces, "num_pieces": s.num_pieces, "total_done": s.total_done, "total": s.total,
        "total_wanted_done": done, "total_wanted": wanted, "distributed_full_copies": s.distributed_copies // 1000,
        "distributed_fraction": s.distributed_copies % 1000, "distributed_copies": s.distributed_copies / 1000,
        "block_size": _BLOCK if s.has_metadata else 0, "num_uploads": s.uploads, "num_connections": s.connections,
        "uploads_limit": -1 if s.uploads_limit is None else s.uploads_limit,
        "connections_limit": -1 if s.connections_limit is None else s.connections_limit,
        "upload_limit": _limit(core, s.torrent, "up", s.upload_limit), "download_limit": _limit(core, s.torrent, "down", s.download_limit),
        "storage_mode": named("storage_mode_t", s.storage), "up_bandwidth_queue": s.upload_queue,
        "down_bandwidth_queue": s.download_queue, "all_time_upload": s.all_time_upload,
        "all_time_download": s.all_time_download, "seed_rank": s.seed_rank, "has_incoming": s.has_incoming,
        "errc": error_from(s.error), "error_file": -1 if s.error_file is None else s.error_file, "name": s.name.decode(),
        "save_path": path_text(s.save_path), "added_time": s.added_time, "completed_time": s.completed_time,
        "last_seen_complete": s.last_seen_complete, "queue_position": -1 if s.queue_position is None else s.queue_position,
        "need_save_resume": bool(_unsaved(s.needs_save)), "need_save_resume_data": _unsaved(s.needs_save),
        "moving_storage": s.moving_storage, "announcing_to_trackers": s.announcing_to_trackers,
        "announcing_to_lsd": s.announcing_to_lsd, "announcing_to_dht": s.announcing_to_dht,
        "info_hashes": info_hash_from(s.info_hash), "info_hash": info_hash_from(s.info_hash).get_best(),
        "last_upload": _moment(s.last_upload), "last_download": _moment(s.last_download),
        "active_duration": _seconds(s.active_seconds), "finished_duration": _seconds(s.finished_seconds),
        "seeding_duration": _seconds(s.seeding_seconds), "flags": _told(s), "renamed_files": names,
    }
    return st


# Peers


class peer_info:
    def __init__(self):
        self._v = {}

    def _get(self, name):
        if name in self._v:
            return self._v[name]
        x = _PEER.get(name, 0)
        return x() if callable(x) else x

    def local_endpoint(self):
        return self._v.get("local", ("0.0.0.0", 0))

    def remote_endpoint(self):
        return self._v.get("ip", ("0.0.0.0", 0))

    def i2p_destination(self):
        return sha256_hash(self._v.get("i2p", bytes(32)))


_PEER = {"client": b"", "pid": lambda: sha1_hash(), "pieces": list, "progress": 0.0, "ip": ("0.0.0.0", 0)}
_P = _tables.FLAGS["peer_info"]
for _n, _x in _P.items():
    setattr(peer_info, _n, _x)
_readable(
    peer_info,
    "flags source read_state write_state ip up_speed down_speed payload_up_speed payload_down_speed total_download total_upload"
    " pid pieces last_request last_active download_queue_time queue_bytes request_timeout send_buffer_size used_send_buffer"
    " receive_buffer_size used_receive_buffer num_hashfails download_queue_length upload_queue_length failcount"
    " downloading_piece_index downloading_block_index downloading_progress downloading_total client connection_type"
    " pending_disk_bytes send_quota receive_quota rtt num_pieces download_rate_peak upload_rate_peak progress progress_ppm".split(),
)
_PEER_FLAGS = (
    ("interesting", "interesting"), ("choked", "choked"), ("remote_interested", "remote_interested"),
    ("remote_choked", "remote_choked"), ("extends", "supports_extensions"), ("outgoing", "outgoing_connection"),
    ("handshaking", "handshake"), ("connecting", "connecting"), ("seed", "seed"),
    ("upload_only", "upload_only"), ("snubbed", "snubbed"), ("optimistic_unchoke", "optimistic_unchoke"),
    ("on_parole", "on_parole"), ("endgame", "endgame_mode"), ("holepunched", "holepunched"),
)


# `bw_idle` with none, `bw_limit`, `bw_network` or `bw_disk`: libtorrent never clears `bw_idle`.
_WAITING = (1, 3, 5, 17)


def _peer(p):
    x = peer_info()
    f = sum(_P[theirs] for ours, theirs in _PEER_FLAGS if getattr(p, ours))
    if p.encrypted:
        f |= _P["rc4_encrypted"] if p.rc4 else _P["plaintext_encrypted"]
    if p.i2p_destination or p.transport == 4:
        f |= _P["i2p_socket"]
    if p.transport in (3, 9):
        f |= 1 << 17  # utp_socket and ssl_socket, which libtorrent's module sets and does not name
    if p.transport in (6, 7, 8, 9):
        f |= 1 << 18
    source = sum(_P[n] for n in ("tracker", "dht", "pex", "lsd", "resume_data") if getattr(p.source, n)) | (32 if p.source.incoming else 0)
    have = sum(p.pieces)
    ppm = have * 1000000 // len(p.pieces) if p.pieces else 0
    x._v = {
        "flags": f, "source": source, "ip": p.address, "local": p.local, "up_speed": p.upload_rate, "down_speed": p.download_rate,
        "payload_up_speed": p.payload_upload_rate, "payload_down_speed": p.payload_download_rate,
        "total_download": p.total_download, "total_upload": p.total_upload, "pid": sha1_hash(p.id), "pieces": p.pieces,
        "num_hashfails": p.hash_failures, "download_queue_length": p.requests_out, "upload_queue_length": p.requests_in,
        "failcount": p.failures, "client": p.client, "rtt": p.round_trip_ms, "num_pieces": have, "progress": ppm / 1000000,
        "progress_ppm": ppm, "connection_type": 1 << p.kind, "i2p": p.i2p_destination or bytes(32),
        "last_request": p.asked_ago // 10**9, "last_active": p.active_ago // 10**9, "download_queue_time": p.time_out // 10**9,
        "queue_bytes": p.bytes_out, "request_timeout": -1 if p.late_in is None else p.late_in // 10**9,
        "read_state": _WAITING[p.reading], "write_state": _WAITING[p.writing], "receive_quota": p.read_quota or 0, "send_quota": p.write_quota or 0,
        "receive_buffer_size": p.read_room, "send_buffer_size": p.send_room, "used_send_buffer": p.unsent, "used_receive_buffer": p.unread,
        "downloading_piece_index": p.arriving.piece if p.arriving else -1, "downloading_block_index": p.arriving.start // 16384 if p.arriving else -1,
        "pending_disk_bytes": p.to_disk, "downloading_progress": p.arrived, "downloading_total": p.arriving.length if p.arriving else 0,
        "download_rate_peak": p.download_peak, "upload_rate_peak": p.upload_peak,
    }
    return x


_read_peers = reader("Vec<PeerInfo>")


# Trackers

_read_trackers = reader("Vec<TrackerStatus>")


def _soon(at):
    """When something is due on the session's clock, in seconds since 1970. libtorrent says
    -2147483648 for never."""
    return int(time.time() + (at - time.monotonic_ns()) / 1e9) if at else -(2**31)


def _announce(a):
    e = a.error
    return {
        "message": a.message.decode(), "last_error": {"value": e.code if e else 0, "category": e.category.decode() if e else "system"},
        "next_announce": _soon(a.next_announce), "min_announce": _soon(a.min_announce),
        "scrape_incomplete": -1 if a.incomplete is None else a.incomplete, "scrape_complete": -1 if a.complete is None else a.complete,
        "scrape_downloaded": -1 if a.downloaded is None else a.downloaded, "fails": a.fails, "updating": a.updating,
        "start_sent": a.start_sent, "complete_sent": a.complete_sent,
    }


def _source(s):
    return s.torrent | s.client << 1 | s.magnet << 2 | s.exchange << 3


def _tracker(t):
    ends = []
    for e in t.endpoints:
        d = {"local_address": e.local, "info_hashes": [_announce(e.v1), _announce(e.v2)]}
        d.update(_announce(e.v1))
        ends.append(d)
    return {
        "url": t.tracker.url.decode(), "trackerid": t.tracker.tracker_id.decode(), "tier": t.tracker.tier,
        "fail_limit": t.tracker.fail_limit, "source": _source(t.source), "verified": t.verified, "endpoints": ends,
    }


def _entry_of(d):
    if isinstance(d, announce_entry):
        return d
    if not isinstance(d, dict):
        raise TypeError("No registered converter was able to produce a C++ rvalue of type dict from this Python object of type " + type(d).__name__)
    t = announce_entry(string(d["url"]))
    if "tier" in d:
        t._tier = u8(d["tier"])
    if "fail_limit" in d:
        t._fail_limit = u8(d["fail_limit"])
    return t


_read_queue = reader("Vec<DownloadingPiece>")


def _queue(pieces):
    out = []
    for p in pieces:
        blocks = [
            {"state": b.state, "num_peers": b.peers, "bytes_progress": b.received, "block_size": b.size, "peer": b.peer or ("0.0.0.0", 0)}
            for b in p.blocks
        ]
        out.append({"piece_index": p.piece, "blocks_in_piece": len(p.blocks), "blocks": blocks})
    return out


_read_open = reader("Vec<OpenFile>")


class open_file_state:
    def __init__(self):
        self._v = (0, 0, 0)

    file_index = property(lambda self: self._v[0])
    last_use = property(lambda self: self._v[1])
    open_mode = property(lambda self: self._v[2])


# Torrents


class torrent_handle:
    def __init__(self):
        self._core = None
        self._id = 0

    def _ask(self, op, *arguments):
        if self._core is None or self._core.closed:
            raise _bad_handle()
        return self._core.call(op, self._id, *arguments)

    def _status(self):
        return _read_status(self._ask("status"))

    def _key(self):
        return (id(self._core) if self._core else 0, self._id)

    def __eq__(self, other):
        return self._key() == other._key() if isinstance(other, torrent_handle) else NotImplemented

    def __ne__(self, other):
        return self._key() != other._key() if isinstance(other, torrent_handle) else NotImplemented

    def __lt__(self, other):
        return self._key() < other._key() if isinstance(other, torrent_handle) else NotImplemented

    def __hash__(self):
        return hash(self._key()) if self._core else 0

    def is_valid(self):
        try:
            self._ask("info_hash")
            return True
        except RuntimeError:
            return False

    def info_hashes(self):
        try:
            return info_hash_from(self._ask("info_hash"))
        except RuntimeError:
            return info_hash_t()

    def info_hash(self):
        return self.info_hashes().get_best()

    def status(self, flags=0xFFFFFFFF):
        x = _flags(flags)
        st = _status(self._core, self._status())
        if st.has_metadata:
            _trim(st, x & ~1 if st.is_seeding else x)
        return st

    def post_status(self, flags=0xFFFFFFFF):
        _flags(flags)
        self._ask("post_status")

    def get_peer_info(self):
        return [_peer(p) for p in _read_peers(self._ask("peers"))]

    def post_peer_info(self):
        self._ask("post_peers")

    def get_download_queue(self):
        return _queue(_read_queue(self._ask("downloading_pieces")))

    def post_download_queue(self):
        self._ask("post_downloading_pieces")

    def file_progress(self, flags=0):
        whole = _flags(flags) & 1
        try:
            return self._ask("file_progress", whole)
        except RuntimeError:
            return []

    def post_file_progress(self, flags=0):
        self._ask("post_file_progress", _flags(flags) & 1)

    def _layout(self):
        return _values.layout_from(reader("FileLayout")(self._ask("layout")))

    def trackers(self):
        return [_tracker(t) for t in _read_trackers(self._ask("trackers"))]

    def post_trackers(self):
        self._ask("post_trackers")

    def replace_trackers(self, trackers, /):
        entries = [_entry_of(t) for t in trackers]
        self._ask("replace_trackers", [t._wire() for t in entries])

    def add_tracker(self, tracker, /):
        if not isinstance(tracker, dict):
            refuse(tracker, "dict")
        self._ask("add_tracker", _entry_of(tracker)._wire())

    def add_url_seed(self, url, /):
        self._ask("add_web_seed", string(url))

    def remove_url_seed(self, url, /):
        self._ask("remove_web_seed", string(url))

    def url_seeds(self):
        return [u.decode() for u in self._ask("web_seeds")]

    @depr
    def add_http_seed(self, url, /):
        self._ask("add_http_seed", string(url))

    @depr
    def remove_http_seed(self, url, /):
        self._ask("remove_http_seed", string(url))

    @depr
    def http_seeds(self):
        try:
            return [u.decode() for u in self._ask("http_seeds")]
        except RuntimeError:
            # libtorrent's call never looks at the torrent, so it does not fail for one that is gone.
            return []

    def torrent_file(self):
        try:
            b = self._ask("metainfo")
        except RuntimeError:
            return None
        ti = object.__new__(torrent_info)
        ti._read(b, [1 << 62, 0xFFFFFFFF, 1000, 0xFFFFFFFF])
        return ti

    def set_metadata(self, metadata, /):
        self._ask("set_metadata", string(metadata))

    def pause(self, flags=0):
        self._ask("pause_gracefully" if _flags(flags) & 1 else "pause")

    def resume(self):
        self._ask("resume")

    def clear_error(self):
        self._ask("clear_error")

    def queue_position(self):
        at = self._status().queue_position
        return -1 if at is None else at

    def queue_position_up(self):
        self._ask("queue_up")

    def queue_position_down(self):
        self._ask("queue_down")

    def queue_position_top(self):
        self._ask("queue_top")

    def queue_position_bottom(self):
        self._ask("queue_bottom")

    def add_piece(self, piece, data, flags, /):
        piece, flags = index(piece), _flags(flags)
        if isinstance(data, str):
            deprecated("add_piece with str is deprecated")
            data = data.encode()
        data = raw(data)
        self._ask("info_hash")
        try:
            self._ask("add_piece", piece, data, flags & 1)
        except (RuntimeError, OverflowError):
            pass  # libtorrent says nothing about a piece that does not fit the torrent

    def read_piece(self, piece, /):
        self._ask("read_piece", _piece(piece))

    def have_piece(self, piece, /):
        piece = index(piece)
        have = self._status().pieces
        return 0 <= piece < len(have) and have[piece]

    def set_piece_deadline(self, index, deadline, flags=0):
        piece, deadline = _piece(index), i32(deadline)
        self._ask("set_piece_deadline", piece, max(deadline, 0) * 1000000, _flags(flags) & 1)

    def reset_piece_deadline(self, index):
        self._ask("clear_piece_deadline", _piece(index))

    def clear_piece_deadlines(self):
        self._ask("clear_piece_deadlines")

    def piece_availability(self):
        if self._status().state == 5:
            return []
        try:
            return self._ask("piece_availability")
        except RuntimeError as e:
            if getattr(e, "kind", None) == 2:
                return []
            raise

    def post_piece_availability(self):
        self._ask("post_piece_availability")

    def piece_priority(self, piece, priority=None, /):
        piece = index(piece)
        if priority is None:
            all_ = self.get_piece_priorities()
            if not all_ or self._status().state == 5:
                return 4
            return all_[piece] if 0 <= piece < len(all_) else 0
        priority = _priority(priority)
        if piece >= 0:
            self._ask("set_piece_priorities", [piece, priority])

    def prioritize_pieces(self, given, /):
        given = list(given)
        if not given:
            return
        if isinstance(given[0], tuple):
            changes = [(index(p), _priority(x)) for p, x in given]
        else:
            changes = list(enumerate(_priority(x) for x in given))
        count = len(self.get_piece_priorities())
        self._ask("set_piece_priorities", [y for p, x in changes if 0 <= p < count for y in (p, x)])

    def get_piece_priorities(self):
        return [x[0] if isinstance(x, list) else x for x in self._ask("piece_priorities")]

    def prioritize_files(self, given, /):
        self._ask("set_file_priorities", [_priority(x) for x in given])

    def get_file_priorities(self):
        return [x[0] if isinstance(x, list) else x for x in self._ask("file_priorities")]

    def file_priority(self, file, priority=None, /):
        file = index(file)
        if priority is None:
            all_ = self.get_file_priorities()
            if not all_ and file >= 0:
                return 4
            return all_[file] if 0 <= file < len(all_) else 0
        priority = _priority(priority)
        if file >= 0:
            self._ask("set_file_priority", file, priority)

    def file_status(self):
        if not self.is_valid():
            return []
        out = []
        for f in _read_open(self._ask("file_status")):
            x = open_file_state()
            x._v = (f.file, datetime.datetime.fromtimestamp(time.time() + (f.last_use - time.monotonic_ns()) / 1e9), 2 if f.writable else 0)
            out.append(x)
        return out

    def save_resume_data(self, flags=0):
        x = _flags(flags)
        info = 3 if x & 2 else 0
        if x & 0xF8:
            unsaved = _unsaved(self._status().needs_save)
            if not unsaved & x:
                self._ask("save_resume_data", 2 + info)
                return
        self._ask("save_resume_data", info)

    def need_save_resume_data(self, flags=0xFFFFFFFF):
        return bool(_unsaved(self._status().needs_save) & _flags(flags))

    def force_reannounce(self, seconds=0, tracker_idx=None, flags=0, *, url=None):
        self._ask_tracker("reannounce", url if url is not None else tracker_idx, max(i32(seconds), 0), _flags(flags) & 3)

    def _ask_tracker(self, what, which, *more):
        """Asks something of one tracker, by place or address, or of all of them. An unknown address does nothing."""
        if which is None:
            at = -1
        elif isinstance(which, (str, bytes)):
            which = string(which)
            urls = [t.tracker.url for t in _read_trackers(self._ask("trackers"))]
            if which not in urls:
                return
            at = urls.index(which)
        else:
            at = max(i32(which), -1)
        self._ask(what, at, *more)

    def force_dht_announce(self):
        self._ask("announce_to_dht")

    def scrape_tracker(self, index=None, *, url=None):
        self._ask_tracker("scrape", url if url is not None else index)

    def flush_cache(self):
        self._ask("flush_cache")

    def _set_limits(self, down, up):
        s = self._status()
        self._ask("set_limits", s.download_limit if down is None else max(down, 0), s.upload_limit if up is None else max(up, 0))

    def set_upload_limit(self, limit, /):
        self._set_limits(None, i32(limit))
        self._core.limited.add((self._id, "up"))

    def upload_limit(self):
        return _limit(self._core, self._id, "up", self._status().upload_limit)

    def set_download_limit(self, limit, /):
        self._set_limits(i32(limit), None)
        self._core.limited.add((self._id, "down"))

    def download_limit(self):
        return _limit(self._core, self._id, "down", self._status().download_limit)

    def connect_peer(self, endpoint, source=0, flags=0xD):
        e = _values.endpoint(endpoint)
        self._ask("connect_peer", list(e), _flags(source) & 255, _flags(flags) & 255)

    def set_max_uploads(self, n, /):
        n = i32(n)
        if n < 2 and n != -1:
            raise ValueError("max_uploads must be at least 2")
        self._limit_peers(uploads=n)

    def _limit_peers(self, **changed):
        s = self._status()
        now = {"uploads": s.uploads_limit, "connections": s.connections_limit}
        now.update(changed)
        self._ask("set_peer_limits", *(-1 if n is None else n for n in (now["uploads"], now["connections"])))

    def max_uploads(self):
        n = self._status().uploads_limit
        return 0xFFFFFF if n is None else n

    def set_max_connections(self, n, /):
        n = i32(n)
        if n < 2 and n != -1:
            raise ValueError("max_connections must be at least 2")
        self._limit_peers(connections=n)

    def max_connections(self):
        n = self._status().connections_limit
        return 0xFFFFFF if n is None else n

    def move_storage(self, path, flags=None):
        path = path_of(path)
        mode = 0 if flags is None else int(_values.member("move_flags_t")(flags))
        self._ask("move_storage", path, mode)

    def force_recheck(self):
        self._ask("recheck")

    def get_renamed_files(self):
        names = renamed_files()
        names._names = dict(self._status().renamed_files)
        return names

    def rename_file(self, file, name, /):
        if isinstance(name, (bytes, bytearray)):
            deprecated("rename_file with a bytes path is deprecated")
            name = bytes(name)
        file, name = index(file), file_of(name)
        if file >= 0:
            self._ask("rename_file", file, name)

    def set_ssl_certificate(self, cert, private_key, dh_params, passphrase=""):
        self._ask("set_ssl_certificate", *map(path_of, (cert, private_key, dh_params)), string(passphrase))

    def set_ssl_certificate_buffer(self, cert, private_key, dh_params):
        self._ask("set_ssl_certificate_buffer", *map(string, (cert, private_key, dh_params)))

    def flags(self):
        return _told(self._status())

    def set_flags(self, flags, mask=None, /):
        x = _flags(flags)
        m = x if mask is None else _flags(mask)
        self._ask("set_flags", _values.flags_to_wire(_values.flags_from(self._status().flags) & ~m | x & m))
        if m & ~x & _UPLOAD_MODE:
            self._ask("try_disk_again")

    def unset_flags(self, flags, /):
        self.set_flags(0, flags)


for _n, _x in _tables.FLAGS["torrent_handle"].items():
    setattr(torrent_handle, _n, _x)


def _piece(i):
    i = index(i)
    return i if i >= 0 else 0xFFFFFFFF


def _priority(x):
    x = number(x)
    if not 0 <= x <= 255:
        raise OverflowError("bad numeric conversion: positive overflow")
    return min(x, 7)


# What each status flag adds to a status.
_ASKED = (
    (1, {"distributed_copies": -1.0, "distributed_full_copies": -1, "distributed_fraction": -1}), (4, {"last_seen_complete": 0}),
    (8, {"pieces": list}), (16, {"verified_pieces": list}), (256, {"renamed_files": lambda: renamed_files()}),
)


def _trim(st, asked):
    for bit, fields in _ASKED:
        if not asked & bit:
            for k, empty in fields.items():
                st._v[k] = empty() if callable(empty) else empty


# Saved sessions

_SAVE_SETTINGS, _SAVE_DHT_SETTINGS, _SAVE_DHT, _SAVE_EXTENSIONS, _SAVE_FILTER = 1, 2, 4, 1 << 11, 1 << 12
_DHT_SETTINGS = {
    "max_peers_reply": 100, "search_branching": 5, "max_fail_count": 20, "max_torrents": 2000, "max_dht_items": 700,
    "restrict_routing_ips": True, "restrict_search_ips": True, "max_torrent_search_reply": 20, "extended_routing_table": True,
    "aggressive_lookups": True, "privacy_lookups": False, "enforce_node_id": False, "ignore_dark_internet": True,
    "block_timeout": 300, "block_ratelimit": 5, "read_only": False, "item_lifetime": 0,
}


def _as_bytes(*given):
    """The arguments as bytes. Text will do, as it does for libtorrent, but is outdated."""
    if any(isinstance(x, str) for x in given):
        deprecated("keys, salts and data have to be bytes, and str is deprecated", 4)
    return [x.encode() if isinstance(x, str) else raw(x) for x in given]


class dht_state:
    def __init__(self):
        self._nids, self._nodes, self._nodes6 = [], [], []

    def __eq__(self, other):
        if not isinstance(other, dht_state):
            return NotImplemented
        return (self._nids, self._nodes, self._nodes6) == (other._nids, other._nodes, other._nodes6)

    __hash__ = None

    def _set_nids(self, x):
        if not isinstance(x, list):
            refuse(x, "list")
        self._nids = [(address(ip), sha1_hash(instance(sha1_hash)(h)._b)) for ip, h in x]

    nids = property(lambda self: list(self._nids), _set_nids)
    nodes = property(lambda self: list(self._nodes), lambda self, x: setattr(self, "_nodes", listed(endpoint)(x)))
    nodes6 = property(lambda self: list(self._nodes6), lambda self, x: setattr(self, "_nodes6", listed(endpoint)(x)))
    del _set_nids


class dht_settings:
    def __init__(self):
        deprecated("dht_settings is deprecated")
        self.__dict__.update({"_" + k: v for k, v in _DHT_SETTINGS.items()})


def _dht_setting(name, first):
    take = truth if isinstance(first, bool) else i32
    return property(lambda self: self.__dict__["_" + name], lambda self, x: self.__dict__.__setitem__("_" + name, take(x)))


for _n, _x in _DHT_SETTINGS.items():
    setattr(dht_settings, _n, _dht_setting(_n, _x))


class session_params:
    def __init__(self, settings=None, /):
        if settings is None:
            settings = {}
        elif not isinstance(settings, dict):
            refuse(settings, "dict")
        self._settings = _values.settings_from(settings)
        self._dht = dht_state()
        self._filter = ip_filter()
        self._extensions = {}

    def __eq__(self, other):
        if not isinstance(other, session_params):
            return NotImplemented
        return (self._settings, self._dht, self._filter.export_filter(), self._extensions) == (
            other._settings, other._dht, other._filter.export_filter(), other._extensions)

    __hash__ = None

    def _show(self):
        # The caller may change what it gets, and that counts.
        if self._shown is None:
            self._shown = _values.show_settings(self._kept)
        return self._shown

    def _take(self):
        if self._shown is not None:
            self._kept = _values.settings_from(self._shown)
        return self._kept

    def _keep(self, x):
        self._kept, self._shown = x, None

    def _set_settings(self, x):
        if not isinstance(x, dict):
            refuse(x, "dict")
        self._keep(_values.settings_from(x))

    _shown = None
    _settings = property(_take, _keep)
    settings = property(_show, _set_settings)
    del _show, _take
    dht_state = property(lambda self: self._dht, lambda self, x: setattr(self, "_dht", instance(dht_state)(x)))
    ip_filter = property(lambda self: self._filter, lambda self, x: setattr(self, "_filter", instance(ip_filter)(x)))
    disk_io_constructor = property(lambda self: "default_disk_io_constructor", lambda self, x: string(x) and None)
    del _set_settings


def _pack(ip):
    import ipaddress

    return ipaddress.ip_address(ip).packed


def _unpack(b):
    import ipaddress

    return str(ipaddress.ip_address(b))


def _endpoint_bytes(e):
    return _pack(e[0]) + e[1].to_bytes(2, "big")


def _state_entry(p, asked, dht={}):
    e = {}
    if asked & _SAVE_SETTINGS:
        e[b"settings"] = {k.encode(): int(v) if isinstance(v, bool) else v for k, v in sorted(p._settings.items())}
    if asked & _SAVE_DHT_SETTINGS:
        d = dict(_DHT_SETTINGS, max_peers=500)
        for k, v in d.items():
            d[k] = int(dht.get("dht_" + k, v))
        e[b"dht"] = {k.encode(): d[k] for k in sorted(d)}
    if asked & _SAVE_DHT:
        s = p._dht
        d = {b"node-id": [h._b + _pack(ip) for ip, h in s._nids]}
        if s._nodes:
            d[b"nodes"] = [_endpoint_bytes(n) for n in s._nodes]
        if s._nodes6:
            d[b"nodes6"] = [_endpoint_bytes(n) for n in s._nodes6]
        e[b"dht state"] = d
    if asked & _SAVE_EXTENSIONS:
        e[b"extensions"] = dict(p._extensions)
    if asked & _SAVE_FILTER:
        for key, ranges in zip((b"ip_filter4", b"ip_filter6"), p._filter._all()):
            e[key] = [_pack(a) + _pack(z) + n.to_bytes(4, "big") for a, z, n in ranges]
    return {k: e[k] for k in sorted(e)}


def write_session_params(entry, flags=0xFFFFFFFF):
    return _state_entry(instance(session_params)(entry), _flags(flags))


def write_session_params_buf(buffer, flags=0xFFFFFFFF):
    return _native.encode(_state_entry(instance(session_params)(buffer), _flags(flags)))


def _lists(d, key):
    x = d.get(key)
    return [y for y in x if isinstance(y, bytes)] if isinstance(x, list) else []


def _params_of(e, asked):
    p = session_params()
    if not isinstance(e, dict):
        return p
    saved = e.get(b"settings")
    if not isinstance(saved, dict) or not asked & _SAVE_SETTINGS:
        saved = None
    if saved is not None:
        for k, v in saved.items():
            kind = _values._KINDS.get(k.decode("utf-8", "replace"))
            if kind and isinstance(v, bytes if kind[0] == "s" else int):
                p._settings[k.decode()] = bool(v) if kind[0] == "b" else v
    old = e.get(b"dht")
    if saved is None and asked & _SAVE_DHT_SETTINGS and isinstance(old, dict):
        for k, v in old.items():
            name = "dht_" + k.decode("utf-8", "replace")
            kind = _values._KINDS.get(name)
            if kind and isinstance(v, int):
                p._settings[name] = bool(v) if kind[0] == "b" else v
    d = e.get(b"dht state")
    if asked & _SAVE_DHT and isinstance(d, dict):
        ids = d.get(b"node-id")
        ids = [ids] if isinstance(ids, bytes) else _lists(d, b"node-id")
        for x in ids:
            if len(x) in (24, 36):
                p._dht._nids.append((_unpack(x[20:]), sha1_hash(x[:20])))
            elif len(x) == 20:
                p._dht._nids.append(("0.0.0.0", sha1_hash(x)))
        for key, into, size in ((b"nodes", p._dht._nodes, 6), (b"nodes6", p._dht._nodes6, 18)):
            for x in _lists(d, key):
                if len(x) == size:
                    into.append((_unpack(x[:-2]), int.from_bytes(x[-2:], "big")))
    if asked & _SAVE_EXTENSIONS and isinstance(e.get(b"extensions"), dict):
        p._extensions = {k: v for k, v in e[b"extensions"].items() if isinstance(v, bytes)}
    if asked & _SAVE_FILTER:
        for key, size in ((b"ip_filter4", 4), (b"ip_filter6", 16)):
            for x in _lists(e, key):
                if len(x) == 2 * size + 4:
                    p._filter._rules.append((_unpack(x[:size]), _unpack(x[size : 2 * size]), int.from_bytes(x[-4:], "big")))
    return p


def read_session_params(buffer=None, flags=0xFFFFFFFF, *, dict=None):
    given = buffer if dict is None else dict
    if isinstance(given, (bytes, bytearray)):
        b = bytes(given)
    elif type(given) is not None and hasattr(given, "items"):
        b = _values._entry(given, 3)
    else:
        refuse(given, "bytes")
    return _params_of(_values.parse(b), _flags(flags))


class peer_class_type_filter:
    def __init__(self):
        self._mask = [0xFFFFFFFF] * 5
        self._extra = [0] * 5

    def _kind(self, kind, bit):
        return int(_values.member("peer_class_type_filter_socket_type_t")(kind)), 1 << (number(bit) & 31)

    def add(self, kind, peer_class, /):
        k, b = self._kind(kind, peer_class)
        self._extra[k] |= b

    def remove(self, kind, peer_class, /):
        k, b = self._kind(kind, peer_class)
        self._extra[k] &= ~b

    def allow(self, kind, peer_class, /):
        k, b = self._kind(kind, peer_class)
        self._mask[k] |= b

    def disallow(self, kind, peer_class, /):
        k, b = self._kind(kind, peer_class)
        self._mask[k] &= ~b

    def apply(self, kind, classes, /):
        k = int(_values.member("peer_class_type_filter_socket_type_t")(kind))
        return (u32(classes) & self._mask[k]) | self._extra[k]


for _n, _x in ENUMS["peer_class_type_filter_socket_type_t"].names.items():
    setattr(peer_class_type_filter, _n, _x)


# Sessions


class _Core:
    """A session of btorrent's, shared by the session object, its torrents and its alerts."""

    def __init__(self, settings, state):
        flat = [y for k, v in settings.items() if k in _ours() for y in (k, int(v) if isinstance(v, bool) else v)]
        # Sessions share the processors. Each lane is a thread, and a process has only so many of them.
        self.handle = _native.open_session(flat, state, max(1, (os.cpu_count() or 1) // (len(_open) + 1)))
        self.closed = False
        self.apart = {k: v for k, v in settings.items() if k not in _ours()}
        self.given = dict(settings)
        # What each torrent was added with, until its add_torrent_alert is taken.
        self.added = {}
        # The same for those that were refused, in their order.
        self.refused = []
        self.limited = set()
        self.stop = threading.Event()
        self.listener = None
        self.notify = None
        self.lock = threading.Lock()
        _open.add(self)

    def call(self, op, *arguments):
        return _native.session_call(self.handle, op, *arguments)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
        self.stop.set()
        _native.close_session(self.handle)
        _open.discard(self)

    def listen(self, notify):
        """Calls `notify` whenever there are alerts and there were none before."""
        self.notify = notify
        if self.listener is None:
            self.listener = threading.Thread(target=_listen, args=(weakref.ref(self), self.handle, self.stop), daemon=True)
            self.listener.start()


_open = weakref.WeakSet()


def _poke(fd):
    """Writes a byte to a file or a socket. One that is full or closed is left alone."""
    try:
        if _values.WINDOWS:
            # A socket is no file there, and its number says nothing about which of the two it is.
            try:
                s = socket.socket(fileno=fd)
            except OSError:
                pass
            else:
                try:
                    s.send(b"\0")
                finally:
                    s.detach()
                return
        os.write(fd, b"\0")
    except OSError:
        pass


def _listen(core, handle, stop):
    told = False
    while not stop.is_set():
        found = _native.wait_alerts(handle, 200000000)
        if found < 0:
            return
        c = core()
        if c is None:
            return
        if found == 1 and (not told or c.took):
            c.took = False
            told = True
            try:
                if c.notify is not None:
                    c.notify()
            except Exception:
                import traceback

                traceback.print_exc()
        elif found == 1:
            del c
            stop.wait(0.01)
        else:
            told = False


_Core.took = False


@atexit.register
def _close_all():
    for core in list(_open):
        core.close()


_our_names = set()


def _ours():
    if not _our_names:
        _our_names.update(k.decode() for k in _native.call("defaults"))
    return _our_names


class session:
    def __init__(self, settings=None, flags=1):
        if isinstance(settings, session_params):
            params = settings
        elif settings is None or isinstance(settings, dict):
            params = session_params(settings or {})
        else:
            refuse(settings, "session_params")
        paused = _flags(flags) & 4
        self._core = _Core(params._settings, _native.encode(_state_entry(params, _SAVE_DHT | _SAVE_EXTENSIONS | _SAVE_FILTER)))
        self._extensions = params._extensions
        self._dht = params._dht
        if paused:
            self.pause()

    def __del__(self):
        core = getattr(self, "_core", None)
        if core is not None:
            core.close()

    def _ask(self, op, *arguments):
        return self._core.call(op, *arguments)

    def _handle(self, i):
        h = torrent_handle()
        if i:
            h._core, h._id = self._core, i
        return h

    def _add(self, p):
        w = _values.params_to_wire(p)
        if p._ti is not None and p._ti._wire is not None:
            w[_values._ADD.index("name")] = b""
        try:
            i = self._ask("add", w)[0]
        except RuntimeError:
            self._core.refused.append(p._copy())
            raise
        self._core.added[i] = p._copy()
        return self._handle(i)

    def _params(self, given, wrong):
        if isinstance(given, dict):
            deprecated("%s(dict) is deprecated" % wrong[0], 4)
            p = _values.params_from_dict(given, 5)
            if not p._save_path:
                raise KeyError("save_path must be set in add_torrent_params")
            return p
        p = instance(add_torrent_params)(given)
        if not p._save_path:
            raise wrong[1]("save_path must be set in add_torrent_params")
        return p

    def add_torrent(self, params, /):
        return self._add(self._params(params, ("add_torrent", KeyError)))

    def async_add_torrent(self, params, /):
        p = self._params(params, ("async_add_torrent", ValueError))
        try:
            self._add(p)
        except RuntimeError:
            if self._core.closed:
                raise

    def remove_torrent(self, handle, option=0):
        x = _flags(option)
        h = instance(torrent_handle)(handle)
        if h._core is not self._core:
            raise _bad_handle()
        self._ask("remove", h._id, 2 if x & 1 else 1 if x & 2 else 0)
        self._core.added.pop(h._id, None)

    def find_torrent(self, digest, /):
        if isinstance(digest, sha256_hash):
            digest = digest._b[:20]
        else:
            digest = instance(sha1_hash)(digest)._b
        return self._handle(self._ask("find", digest))

    def get_torrents(self):
        return [self._handle(i) for i in self._ask("torrents")]

    def get_torrent_status(self, pred, flags=0):
        x = _flags(flags)
        out = []
        for h in self.get_torrents():
            try:
                st = h.status(x)
            except RuntimeError:
                continue
            if pred(st):
                out.append(st)
        return out

    def refresh_torrent_status(self, torrents, flags=0):
        x = _flags(flags)
        if not isinstance(torrents, list):
            refuse(torrents, "list")
        out = []
        for old in listed(instance(torrent_status))(torrents):
            try:
                out.append(old.handle.status(x))
            except RuntimeError:
                out.append(old)
        return out

    def get_settings(self):
        d = {k.decode(): v for k, v in self._ask("settings").items()}
        kinds = _values._KINDS
        out = {k: bool(v) if kinds[k][0] == "b" else v for k, v in d.items() if k in kinds}
        for k, (kind, first) in kinds.items():
            if k not in out:
                out[k] = self._core.apart.get(k, first)
        return _values.show_settings(out)

    def apply_settings(self, settings, /):
        if not isinstance(settings, dict):
            refuse(settings, "dict")
        d = _values.settings_from(settings)
        ours = _ours()
        self._core.apart.update({k: v for k, v in d.items() if k not in ours})
        self._ask("apply", [y for k, v in d.items() if k in ours for y in (k, int(v) if isinstance(v, bool) else v)])
        self._core.given.update(d)

    def session_state(self, flags=0xFFFFFFFF):
        x = _flags(flags)
        p = session_params()
        if x & _SAVE_SETTINGS:
            p._settings = dict(self._core.given)
        if x & _SAVE_DHT:
            p._dht = self._dht
        if x & _SAVE_FILTER:
            p._filter = self.get_ip_filter()
        p._extensions = dict(self._extensions)
        return p

    def save_state(self, flags=0xFFFFFFFF):
        x = u32(flags)
        deprecated("save_state() is deprecated")
        e = _state_entry(self.session_state(x), x & (_SAVE_SETTINGS | _SAVE_DHT_SETTINGS | _SAVE_DHT), self._core.given)
        if not self._dht._nids:
            e.pop(b"dht state", None)
        return e

    def load_state(self, entry, flags=0xFFFFFFFF):
        x = u32(flags)
        deprecated("load_state() is deprecated")
        p = _params_of(_values.parse(_values._entry(entry, 3)), x)
        self.apply_settings(p._settings)

    def pop_alerts(self):
        self._core.took = True
        return [_alert(self._core, a) for a in _native.take_alerts(self._core.handle)]

    def wait_for_alert(self, ms, /):
        return _native.wait_alerts(self._core.handle, max(i32(ms), 0) * 1000000) == 1

    @depr
    def set_alert_notify(self, callback, /):
        self._core.listen(callback)

    def set_alert_fd(self, fd, /):
        fd = i64(fd)
        self._core.listen(lambda: _poke(fd))

    def post_torrent_updates(self, flags=0xFFFFFFFF):
        _flags(flags)
        self._ask("post_updates")

    def post_session_stats(self):
        self._ask("post_stats")

    def post_dht_stats(self):
        self._ask("post_dht_stats")

    def is_listening(self):
        return self._ask("listen_port") != 0

    def listen_port(self):
        return self._ask("listen_port")

    def ssl_listen_port(self):
        return self._ask("ssl_listen_port")

    def pause(self):
        self._ask("pause_session")

    def resume(self):
        self._ask("resume_session")

    def is_paused(self):
        return bool(self._ask("is_paused"))

    def add_extension(self, name, /):
        pass

    def set_ip_filter(self, filter, /):
        self._ask("set_ip_filter", instance(ip_filter)(filter)._wire())

    def get_ip_filter(self):
        # The session adds addresses of its own to it.
        f = ip_filter()
        for family in self._ask("ip_filter"):
            f._rules += [(family[i].decode(), family[i + 1].decode(), family[i + 2]) for i in range(0, len(family), 3) if family[i + 2]]
        return f

    def is_dht_running(self):
        return bool(self._ask("is_dht_running"))

    def add_dht_node(self, node, /):
        if not isinstance(node, tuple):
            refuse(node, "tuple")
        self._ask("add_dht_node", string(node[0]), i32(node[1]) & 0xFFFF)

    def get_dht_settings(self):
        deprecated("get_dht_settings() is deprecated")
        d = object.__new__(dht_settings)
        now = self.get_settings()
        for k, v in _DHT_SETTINGS.items():
            d.__dict__["_" + k] = now.get("dht_" + k, v)
        return d

    def set_dht_settings(self, settings, /):
        instance(dht_settings)(settings)
        deprecated("set_dht_settings() is deprecated")
        self.apply_settings({"dht_" + k: getattr(settings, k) for k in _DHT_SETTINGS})

    def dht_get_immutable_item(self, target, /):
        self._ask("dht_get_item", instance(sha1_hash)(target).to_bytes())

    def dht_get_mutable_item(self, key, salt, /):
        key, salt = _as_bytes(key, salt)
        if len(raw(key)) != 32:
            raise ValueError("key has wrong size, should be 32")
        self._ask("dht_get_signed_item", raw(key), raw(salt))

    def dht_put_immutable_item(self, data, /):
        return sha1_hash(self._ask("dht_put_item", _values._entry(data, 3)))

    def dht_put_mutable_item(self, private_key, public_key, data, salt, /):
        private_key, public_key, data, salt = _as_bytes(private_key, public_key, data, salt)
        if len(raw(private_key)) != 64:
            raise ValueError("private key has wrong length, should be 64")
        if len(raw(public_key)) != 32:
            raise ValueError("public key has wrong length, should be 32")
        self._ask("dht_put_signed_item", raw(private_key), raw(public_key), raw(salt), _native.encode(raw(data)))

    def dht_get_peers(self, info_hash, /):
        self._ask("dht_get_peers", instance(sha1_hash)(info_hash).to_bytes())

    def dht_announce(self, info_hash, port=0, flags=0):
        self._ask("dht_announce", instance(sha1_hash)(info_hash).to_bytes(), i32(port) & 0xFFFF, i32(flags) & 0xFF)

    def dht_live_nodes(self, node, /):
        self._ask("dht_live_nodes", instance(sha1_hash)(node).to_bytes())

    def dht_sample_infohashes(self, endpoint, target, /):
        self._ask("dht_sample_infohashes", list(_values.endpoint(endpoint)), instance(sha1_hash)(target).to_bytes())

    def add_port_mapping(self, protocol, external, local, /):
        return self._ask("add_port_mapping", int(_values.member("portmap_protocol")(protocol)), i32(external) & 0xFFFF, i32(local) & 0xFFFF)

    def delete_port_mapping(self, mapping, /):
        n = number(mapping)
        if 0 <= n < 1 << 32:
            self._ask("delete_port_mapping", n)

    def reopen_network_sockets(self, flags, /):
        self._ask("reopen_network_sockets", _flags(flags) & 1)

    def set_peer_class_filter(self, filter, /):
        self._ask("set_class_filter", instance(ip_filter)(filter)._wire())

    def set_peer_class_type_filter(self, filter, /):
        f = instance(peer_class_type_filter)(filter)
        self._ask("set_class_types", [x for pair in zip(f._mask, f._extra) for x in pair])

    def create_peer_class(self, name, /):
        return self._ask("create_class", string(name))

    def delete_peer_class(self, peer_class, /):
        self._ask("delete_class", u32(number(peer_class)))

    def get_peer_class(self, peer_class, /):
        c = self._ask("class", u32(number(peer_class))) or [0, b"", 0, 0, 0, 0, 0]
        return {
            "ignore_unchoke_slots": bool(c[0]), "connection_limit_factor": c[2], "label": c[1].decode(), "upload_limit": c[3],
            "download_limit": c[4], "upload_priority": c[5], "download_priority": c[6],
        }

    def set_peer_class(self, peer_class, info, /):
        c = self.get_peer_class(peer_class)
        for k, v in info.items():
            if k not in _CLASS:
                raise KeyError("unknown name in peer_class_info: " + k)
            c[k] = _CLASS[k](v)
        names = ("ignore_unchoke_slots", "label", "connection_limit_factor", "upload_limit", "download_limit", "upload_priority", "download_priority")
        self._ask("set_class", u32(number(peer_class)), *(int(c[n]) if n == "ignore_unchoke_slots" else c[n] for n in names))


_CLASS = {
    "ignore_unchoke_slots": truth, "connection_limit_factor": i32, "label": string, "upload_limit": i32, "download_limit": i32,
    "upload_priority": i32, "download_priority": i32,
}
for _n, _x in _tables.FLAGS["session"].items():
    setattr(session, _n, _x)
session.tcp = named("portmap_protocol", 1)
session.udp = named("portmap_protocol", 2)


def make_magnet_uri(x, /):
    if isinstance(x, torrent_handle):
        if not x.is_valid():
            return ""
        s = x._status()
        p = add_torrent_params()
        p._info_hashes = info_hash_from(s.info_hash)
        ti = x.torrent_file() if s.has_metadata else None
        if ti is not None:
            p = _values.params_of_info(ti)
        p._name = s.name
        given = [t.tracker for t in _read_trackers(x._ask("trackers"))]
        p._trackers, p._tracker_tiers = [t.url for t in given], [t.tier for t in given]
        p._url_seeds = x._ask("web_seeds")
        return _values.magnet_of(p)
    if isinstance(x, torrent_info):
        return _values.magnet_of(_values.params_of_info(x))
    return _values.magnet_of(instance(add_torrent_params)(x))


# Alerts


class alert:
    def __init__(self, *_, **__):
        raise RuntimeError("This class cannot be instantiated from Python")

    def message(self):
        return self._message.decode("utf-8", "replace")

    def __str__(self):
        return self.message()

    def what(self):
        return self._what

    def category(self):
        return self._category

    def timestamp(self):
        return datetime.datetime.fromtimestamp(time.time() - (time.monotonic_ns() - self._at) / 1e9)


class _category_t:
    pass


_category_t.__name__ = _category_t.__qualname__ = "category_t"
_category_t.__module__ = "libtorrent"
for _n, _x in _tables.FLAGS["alert.category_t"].items():
    setattr(_category_t, _n, _values.outdated("alert.category_t", _n, _x))
alert.category_t = _category_t


def _fault(name="error"):
    return lambda a: error_from(getattr(a._f, name))


def _plain(name):
    return lambda a: getattr(a._f, name)


def _moved(a):
    f = a._f
    return [f.sent_data, f.sent_protocol, f.received_data, f.received_protocol, f.sent_headers, 0, 0, f.received_headers, 0, 0]


def _place(name):
    return lambda a: path_text(getattr(a._f, name))


def _file(name):
    return lambda a: file_text(getattr(a._f, name))


def _said(name):
    return lambda a: getattr(a._f, name).decode()


def _op(a):
    return named("operation_t", a._f.operation)


def _socket(a):
    return named("socket_type_t", a._f.transport)


def _digest(name):
    return lambda a: sha1_hash(getattr(a._f, name))


def _info_from(wire):
    ti = object.__new__(torrent_info)
    ti._from(wire)
    return ti


def _of(a, i):
    h = torrent_handle()
    if i is not None:
        h._core, h._id = a._core, i
    return h


def _transport(a):
    return named("portmap_transport", 1 if a._f.upnp else 0)


def _item(b):
    try:
        return _values.parse(b)
    except RuntimeError:
        return b""


def _nodes(a):
    return [{"nid": sha1_hash(i), "endpoint": e} for i, e in a._f.nodes]


def _dht_requests(a):
    return [
        {
            "type": x.kind.decode(), "outstanding_requests": x.outstanding, "timeouts": x.timeouts, "responses": x.responses,
            "branch_factor": x.branch_factor, "nodes_left": x.nodes_left, "last_sent": x.last_sent, "first_timeout": x.first_timeout,
        }
        for x in a._f.lookups
    ]


def _counters(a):
    return {name: a._f.values[at] for name, _, at in _values.metrics() if at < len(a._f.values)}


def _availability(a):
    """libtorrent keeps no counts for a torrent that has everything."""
    try:
        return [] if a.handle._status().state == 5 else a._f.counts
    except RuntimeError:
        return a._f.counts


_NO_TRACKER = {"local_endpoint": ("0.0.0.0", 0), "url": b"", "v2": False}


def _tracked(name):
    return lambda a: getattr(a._f, name, _NO_TRACKER[name])


_block = {"block_index": _plain("block"), "piece_index": _plain("piece")}
_hashes = {"info_hash": lambda a: info_hash_from(a._f.info_hash).get_best(), "info_hashes": lambda a: info_hash_from(a._f.info_hash)}
_words = lambda a: error_from(a._f.error).message()

# How each thing an alert has is read from btorrent's alert.
_READ = {
    "torrent_alert": {"handle": lambda a: _of(a, a._f.torrent), "torrent_name": lambda a: path_text(a._name)},
    "peer_alert": {"endpoint": _plain("peer"), "ep": _plain("peer"), "pid": _digest("peer_id")},
    "tracker_alert": {
        "local_endpoint": lambda a: getattr(a._f, "local", ("0.0.0.0", 0)), "tracker_url": lambda a: getattr(a._f, "url", b"").decode(),
        "version": lambda a: named("protocol_version", 1 if getattr(a._f, "v2", False) else 0),
    },
    "add_torrent_alert": {"error": _fault(), "params": lambda a: a._params()},
    "alerts_dropped_alert": {"dropped_alerts": lambda a: [i in a._f.dropped for i in range(101)]},
    "block_downloading_alert": _block, "block_finished_alert": _block, "block_timeout_alert": _block,
    "block_uploaded_alert": _block, "request_dropped_alert": _block, "unwanted_block_alert": _block, "cache_flushed_alert": {},
    "dht_announce_alert": {"ip": lambda a: a._f.address[0], "port": lambda a: a._f.address[1], "info_hash": _digest("info_hash")},
    "dht_bootstrap_alert": {}, "dht_get_peers_alert": {"info_hash": _digest("info_hash")},
    "dht_get_peers_reply_alert": {"info_hash": _digest("info_hash"), "num_peers": lambda a: len(a._f.peers), "peers": _plain("peers")},
    "dht_immutable_item_alert": {"item": lambda a: _item(a._f.item), "target": _digest("target")},
    "dht_live_nodes_alert": {"node_id": _digest("node"), "nodes": _nodes, "num_nodes": lambda a: len(a._f.nodes)},
    "dht_log_alert": {"log_message": _said("message"), "module": lambda a: _module(a._f.module)},
    "dht_mutable_item_alert": {
        "authoritative": _plain("authoritative"), "item": lambda a: _item(a._f.item), "key": _plain("key"), "salt": _plain("salt"),
        "seq": _plain("sequence"), "signature": _plain("signature"),
    },
    "dht_outgoing_get_peers_alert": {"endpoint": _plain("address"), "info_hash": _digest("info_hash"), "obfuscated_info_hash": _digest("sent")},
    "dht_pkt_alert": {"pkt_buf": _plain("packet")},
    "dht_put_alert": {
        "num_success": _plain("stored"), "public_key": lambda a: a._f.key or bytes(32), "salt": _plain("salt"), "seq": _plain("sequence"),
        "signature": _plain("signature"), "target": lambda a: sha1_hash(bytes(20) if a._f.key else a._f.target),
    },
    "dht_reply_alert": {"num_peers": _plain("peers")},
    "dht_sample_infohashes_alert": {
        "endpoint": _plain("address"), "interval": lambda a: datetime.timedelta(microseconds=a._f.interval // 1000), "nodes": _nodes,
        "num_infohashes": _plain("total"), "num_nodes": lambda a: len(a._f.nodes), "num_samples": lambda a: len(a._f.samples),
        "samples": lambda a: [sha1_hash(x) for x in a._f.samples],
    },
    "dht_stats_alert": {
        "active_requests": _dht_requests,
        "routing_table": lambda a: [{"num_nodes": x.nodes, "num_replacements": x.replacements} for x in a._f.buckets],
    },
    "external_ip_alert": {"external_address": _plain("address")},
    "fastresume_rejected_alert": {"error": _fault(), "file_path": _place("path"), "op": _op},
    "file_completed_alert": {"index": _plain("file")}, "file_error_alert": {"error": _fault(), "filename": _place("path")},
    "file_prio_alert": {}, "file_progress_alert": {"files": _plain("bytes")},
    "file_rename_failed_alert": {"error": _fault(), "index": _plain("file")},
    "file_renamed_alert": {"index": _plain("file"), "new_name": _file("new"), "old_name": _file("old")},
    "hash_failed_alert": {"piece_index": _plain("piece")}, "i2p_alert": {"error": _fault()},
    "incoming_connection_alert": {"endpoint": _plain("address"), "socket_type": _socket},
    "invalid_request_alert": {"request": lambda a: _values.request_from(a._f.request)},
    "ip_ban_alert": {"banned_address": _plain("address")},
    "listen_failed_alert": {
        "address": lambda a: a._f.address[0], "error": _fault(), "listen_interface": _said("interface"), "op": _op,
        "port": lambda a: a._f.address[1], "socket_type": _socket,
    },
    "listen_succeeded_alert": {"address": lambda a: a._f.address[0], "port": lambda a: a._f.address[1], "socket_type": _socket},
    "log_alert": {"log_message": _said("message")}, "lsd_error_alert": {"error": _fault()},
    "metadata_failed_alert": {"error": _fault()}, "metadata_received_alert": {}, "oversized_file_alert": {},
    "peer_ban_alert": {}, "peer_blocked_alert": {"reason": lambda a: named("reason_t", a._f.reason)}, "peer_connect_alert": {},
    "peer_disconnected_alert": {
        "error": _fault(), "op": _op, "reason": lambda a: named("close_reason_t", a._f.reason), "socket_type": _socket,
    },
    "peer_error_alert": {"error": _fault(), "op": _op}, "peer_info_alert": {"peer_info": lambda a: [_peer(p) for p in a._f.peers]},
    "peer_log_alert": {"log_message": _said("message")}, "peer_snubbed_alert": {}, "peer_unsnubbed_alert": {},
    "performance_alert": {"warning_code": lambda a: named("performance_warning_t", _WARNINGS[a._f.warning])},
    "picker_log_alert": {"blocks": lambda a: [(x.piece, x.start // _BLOCK) for x in a._f.blocks], "picker_flags": lambda a: _picked(a._f.reason)},
    "piece_availability_alert": {"piece_availability": _availability}, "piece_finished_alert": {"piece_index": _plain("piece")},
    "piece_info_alert": {"piece_info": lambda a: _queue(a._f.pieces)},
    "portmap_alert": {
        "external_port": _plain("external_port"), "map_protocol": lambda a: named("portmap_protocol", 2 if a._f.udp else 1),
        "map_transport": _transport, "mapping": _plain("mapping"),
    },
    "portmap_error_alert": {"error": _fault(), "map_transport": _transport, "mapping": _plain("mapping")},
    "portmap_log_alert": {"map_transport": _transport},
    "read_piece_alert": {"buffer": _plain("data"), "error": _fault(), "piece": _plain("piece"), "size": lambda a: len(a._f.data)},
    "save_resume_data_alert": {"params": lambda a: a._params()}, "save_resume_data_failed_alert": {"error": _fault()},
    "scrape_failed_alert": {"error": _fault(), "error_message": _said("reason")},
    "scrape_reply_alert": {"complete": _plain("complete"), "incomplete": _plain("incomplete")},
    "session_stats_alert": {"values": _counters}, "session_stats_header_alert": {},
    "socks5_alert": {"error": _fault(), "ip": _plain("address"), "op": _op},
    "state_changed_alert": {"prev_state": lambda a: _state(getattr(a._f, "from")), "state": lambda a: _state(a._f.to)},
    "state_update_alert": {"status": lambda a: [_status(a._core, s) for s in a._f.status]},
    "stats_alert": {"interval": _plain("interval"), "transferred": _moved},
    "storage_moved_alert": {"old_path": _place("old"), "storage_path": _place("path")},
    "storage_moved_failed_alert": {"error": _fault(), "file_path": _place("path"), "op": _op}, "torrent_checked_alert": {},
    "torrent_conflict_alert": {"conflicting_torrent": lambda a: _of(a, a._f.other), "metadata": lambda a: _info_from(a._f.metainfo)},
    "torrent_delete_failed_alert": dict(_hashes, error=_fault()), "torrent_deleted_alert": _hashes, "torrent_removed_alert": _hashes,
    "torrent_error_alert": {"error": _fault()}, "torrent_finished_alert": {}, "torrent_log_alert": {"log_message": _said("message")},
    "torrent_need_cert_alert": {}, "torrent_paused_alert": {}, "torrent_resumed_alert": {},
    "tracker_announce_alert": {"event": lambda a: named("event_t", a._f.event)},
    "tracker_error_alert": {"error": _fault(), "error_message": _said("reason"), "failure_reason": _said("reason"), "times_in_row": _plain("times")},
    "tracker_list_alert": {"trackers": lambda a: [_tracker(t) for t in a._f.trackers]}, "tracker_reply_alert": {"num_peers": _plain("peers")},
    "tracker_warning_alert": {}, "udp_error_alert": {"endpoint": _plain("address"), "error": _fault()},
    "url_seed_alert": {"error": _fault(), "error_message": _said("message"), "server_url": _said("url")},
}


def _module(name):
    return ENUMS["dht_module_t"].names.get(name.decode(), named("dht_module_t", 0))


def _picked(reason):
    table = _tables.FLAGS["picker_flags_t"]
    return sum(table.get(w, 0) for w in reason.decode().split())


def _alert_params(a):
    if a._kept is None:
        if a._what == "save_resume_data":
            p = _values.params_from(_native.call("read_resume", [1 << 62, 0xFFFFFFFF, 1000, 0xFFFFFFFF], a._f.data), True)
            p._flags &= _TOLD
            for name in ("_max_uploads", "_max_connections", "_num_complete", "_num_incomplete", "_num_downloaded"):
                if p.__dict__[name] == -1:
                    p.__dict__[name] = 0xFFFFFF
            if all(x == 4 for x in p._file_priorities):
                p._file_priorities = []
            a._kept = p
        else:
            p = add_torrent_params()
            p._info_hashes = info_hash_from(a._f.info_hash)
            p._info_hash = p._info_hashes.get_best()
            # A torrent without a name has its hash there.
            h = p._info_hashes
            p._name = b"" if a._name in (str(h.v1).encode(), str(h.v2).encode()) else a._name
            a._kept = p
    return a._kept


alert._params = _alert_params

ALERTS = {"alert": alert}


def _alert_class(name):
    if name in ALERTS:
        return ALERTS[name]
    base, members = _tables.ALERTS[name]
    parent = alert if base == "alert" else _alert_class(base)
    body = {"__module__": "libtorrent"}
    for m in members:
        read = _READ[name][m]
        if m in _CALLED:
            read.__name__ = m
            body[m] = read
        elif (name, m) == ("torrent_removed_alert", "info_hash"):
            body[m] = property(_values.warning(m, read))
        else:
            body[m] = property(read)
    ALERTS[name] = type(name, (parent,), body)
    return ALERTS[name]


# These are called, and the others are only read.
_CALLED = {
    "tracker_url", "num_peers", "peers", "log_message", "file_path", "filename", "new_name", "old_name", "listen_interface", "blocks",
    "error_message", "failure_reason", "storage_path", "server_url", "old_path",
}
_NOT_CALLED = {("tracker_reply_alert", "num_peers"), ("dht_reply_alert", "num_peers")}
for _n in _tables.ALERTS:
    _alert_class(_n)
for _n, _x in _NOT_CALLED:
    setattr(ALERTS[_n], _x, property(_READ[_n][_x]))


def _snake(name):
    return "".join("_" + c.lower() if c.isupper() else c for c in name).lstrip("_")


_NAMES = {
    "Performance": "performance", "Trackerid": "trackerid", "FilePrio": "file_prio", "I2p": "i2p", "Socks5": "socks5",
    "DhtOutgoingGetPeers": "dht_outgoing_get_peers",
}
_KINDS = {}


def _kind(n):
    """The class, name and reader of the alert with this number. Those without a class of their own are plain alerts."""
    if n not in _KINDS:
        name, fields = _wire.ALERTS[n]
        what = _NAMES.get(name) or _snake(name)
        names = [f[0] for f in fields]
        ofs = [reader(f[1]) for f in fields]
        _KINDS[n] = (ALERTS.get(what + "_alert", alert), what, names, ofs)
    return _KINDS[n]


def _alert(core, wire):
    cls, what, names, ofs = _kind(wire[0])
    a = object.__new__(cls)
    a._core, a._at, a._name, a._message = core, wire[1], wire[2], wire[3]
    a._what, a._category, a._kept = what, _wire.CATEGORIES.get(wire[0], 0), None
    a._f = _native.Struct(names, [f(x) for f, x in zip(ofs, wire[4:])])
    if what == "add_torrent":
        a._kept = core.added.pop(a._f.torrent, None) if a._f.torrent is not None else core.refused.pop(0) if core.refused else None
        if a._kept is not None and a._f.info_hash is not None:
            a._kept._info_hashes = info_hash_from(a._f.info_hash)
    return a


for _x in list(globals().values()):
    if isinstance(_x, type) and _x.__module__ == __name__ and not _x.__name__.startswith("_"):
        _x.__module__ = "libtorrent"
