"""Tests of our own, for alerts that libtorrent's tests leave out, and for its bugs that we fix.

Those in `AlertsTest`, `RouterTest` and `DhtTest` pass on libtorrent's module too. `FixedTest` and `PathTest`
have what fails there. `docs/better.md` lists the bugs.
"""

import ctypes
import datetime
import errno
import http.server
import os
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.parse
import warnings

import libtorrent as lt

from . import lib


class MoreTest(unittest.TestCase):
    def start(self, **settings):
        s = lt.session({**lib.get_isolated_settings(), "alert_mask": 0x7FFFFFFF, **settings})
        self.addCleanup(s.pause)
        return s

    def wait_for(self, session, kind, wanted=lambda a: True, timeout=15):
        for _ in lib.loop_until_timeout(timeout, msg=kind.__name__):
            session.wait_for_alert(100)
            for a in session.pop_alerts():
                if isinstance(a, kind) and wanted(a):
                    return a

    def made(self, *files, flags=0):
        """A torrent with these files, whose bytes are all the same, and the folder they are in."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, size in files:
            path = os.path.join(folder.name, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"x" * size)
        maker = lt.create_torrent([lt.create_file_entry(name, size) for name, size in files], 16384, flags)
        lt.set_piece_hashes(maker, folder.name)
        return maker, folder.name

    def params(self, maker, folder):
        p = lt.load_torrent_buffer(lt.bencode(maker.generate()))
        p.save_path = folder
        return p

    def seeding(self, session, maker, folder):
        h = session.add_torrent(self.params(maker, folder))
        for _ in lib.loop_until_timeout(10, msg="the torrent seeds"):
            if h.status().is_seeding:
                return h

    def add(self, session, name=b"a"):
        """A magnet link with nobody to load it from."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p = lt.add_torrent_params()
        p.info_hashes = lt.info_hash_t(lt.sha1_hash(name * 20))
        p.save_path = folder.name
        p.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        return session.add_torrent(p)


class AlertsTest(MoreTest):
    def test_nameless(self):
        """Alerts call a torrent without a name by its hash, the v2 one if it has one."""
        for link, name in (("btih:" + "ab" * 20, "ab" * 20), ("btih:%s&xt=urn:btmh:1220%s" % ("ab" * 20, "cd" * 32), "cd" * 32)):
            s = self.start()
            h = s.add_torrent(self.magnet(link))
            h.pause()
            self.assertEqual(self.wait_for(s, lt.torrent_paused_alert).torrent_name, name)
            self.assertEqual(h.status().name, "")

    def magnet(self, link):
        p = lt.parse_magnet_uri("magnet:?xt=urn:" + link)
        p.save_path = "/tmp"
        p.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        return p

    def test_udp_error(self):
        s = self.start()
        port = s.listen_port()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as closed:
            closed.bind(("127.0.0.1", 0))
            nobody = closed.getsockname()
        # An error waits on the session's socket once it sent something to a port where nobody listens.
        for name in os.listdir("/dev/fd"):
            try:
                x = socket.socket(fileno=os.dup(int(name)))
            except OSError:
                continue
            with x:
                if x.type == socket.SOCK_DGRAM and x.family == socket.AF_INET and x.getsockname()[1] == port:
                    x.connect(nobody)
                    x.send(b"x")
        a = self.wait_for(s, lt.udp_error_alert)
        self.assertEqual(a.endpoint, ("127.0.0.1", port))
        self.assertEqual(a.error.value(), errno.ECONNREFUSED)
        self.assertEqual(a.error.category(), lt.system_category())

    def test_torrent_log(self):
        s = self.start()
        h = self.add(s)
        a = self.wait_for(s, lt.torrent_log_alert)
        self.assertEqual(a.handle, h)
        self.assertIn(a.log_message(), a.message())
        self.assertNotEqual(a.log_message(), "")


# Speaks NAT-PMP at 10.0.0.1, gives port + 1000 to TCP and nothing to UDP. Says "ready" once it listens.
ROUTER = r"""
import socket, struct, subprocess, sys, time
while subprocess.run(["ip", "addr", "add", "10.0.0.1/24", "dev", "far0"], stderr=subprocess.DEVNULL).returncode:
    time.sleep(0.02)
subprocess.run(["ip", "link", "set", "far0", "up"], check=True)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("10.0.0.1", 5351))
print("ready", flush=True)
while True:
    ask, who = s.recvfrom(1100)
    if ask[0] != 0:
        s.sendto(struct.pack(">BBHI", 0, 128 | ask[1], 1, 1), who)
    elif ask[1] == 0:
        s.sendto(struct.pack(">BBHI4s", 0, 128, 0, 1, bytes([5, 6, 7, 8])), who)
    else:
        inside, _, life = struct.unpack(">HHI", ask[4:12])
        refused = ask[1] == 1
        s.sendto(struct.pack(">BBHIHHI", 0, 128 | ask[1], 2 if refused else 0, 1, inside, 0 if refused else inside + 1000, life), who)
"""


class RouterTest(MoreTest):
    """In a network of its own, with a router."""

    @classmethod
    def setUpClass(cls):
        who = "0 %d 1" % os.getuid(), "0 %d 1" % os.getgid()
        if ctypes.CDLL(None, use_errno=True).unshare(0x10000000 | 0x40000000):
            raise unittest.SkipTest("this system gives us no network of our own")
        for name, text in (("setgroups", "deny"), ("uid_map", who[0]), ("gid_map", who[1])):
            with open("/proc/self/" + name, "w") as f:
                f.write(text)
        cls.router = subprocess.Popen(["unshare", "-n", sys.executable, "-c", ROUTER], stdout=subprocess.PIPE)
        inside = os.readlink("/proc/self/ns/net")
        while os.readlink("/proc/%d/ns/net" % cls.router.pid) == inside:
            time.sleep(0.01)
        for line in (
            "link set lo up", "link add lan0 type veth peer name far0 netns %d" % cls.router.pid,
            "addr add 10.0.0.7/24 dev lan0", "link set lan0 up", "route add default via 10.0.0.1",
        ):
            subprocess.run(["ip"] + line.split(), check=True)
        assert cls.router.stdout.readline() == b"ready\n"

    @classmethod
    def tearDownClass(cls):
        cls.router.kill()
        cls.router.wait()
        cls.router.stdout.close()

    def test_lsd_error(self):
        # Local service discovery needs port 6771, and shares it only with programs that share it too.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
            taken.bind(("0.0.0.0", 6771))
            a = self.wait_for(self.start(listen_interfaces="10.0.0.7:0", enable_lsd=True), lt.lsd_error_alert)
            self.assertEqual(a.error.value(), 98)
            self.assertEqual(a.error.category(), lt.system_category())

    def test_mappings(self):
        s = self.start(listen_interfaces="10.0.0.7:6881", enable_natpmp=True)
        seen = {}
        for _ in lib.loop_until_timeout(20, msg="mappings"):
            s.wait_for_alert(100)
            for a in s.pop_alerts():
                if isinstance(a, lt.portmap_alert) and "good" not in seen:
                    seen["good"] = (a.external_port, a.map_protocol, a.map_transport, type(a.mapping))
                if isinstance(a, lt.portmap_error_alert) and "bad" not in seen:
                    seen["bad"] = (a.error.value(), a.error.category().name(), a.map_transport, type(a.mapping))
                if isinstance(a, lt.portmap_log_alert) and "log" not in seen:
                    seen["log"] = a.map_transport
            if len(seen) == 3:
                break
        self.assertEqual(seen["good"], (7881, lt.portmap_protocol.tcp, lt.portmap_transport.natpmp, int))
        self.assertEqual(seen["bad"][2:], (lt.portmap_transport.natpmp, int))
        self.assertEqual(seen["bad"][:2], (2, "pcp error"))
        self.assertEqual(seen["log"], lt.portmap_transport.natpmp)


class DhtTest(MoreTest):
    def test_spy(self):
        """Who asks for a torrent that only our DHT node could have named gets its address banned."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as node:
            node.bind(("127.0.0.1", 0))
            node.settimeout(20)
            s = self.start(enable_dht=True, dht_bootstrap_nodes="127.0.0.1:%d" % node.getsockname()[1])
            # A session listens to no peer unless a torrent runs.
            h = self.add(s)
            for _ in lib.loop_until_timeout(10, msg="the torrent runs"):
                if not h.status().flags & lt.torrent_flags.paused:
                    break
            while True:
                ask, _ = node.recvfrom(2000)
                at = re.search(b"(?:9:info_hash|6:target)20:", ask)
                wanted = at and ask[at.end() : at.end() + 20]
                if wanted and wanted != b"a" * 20:
                    break
        with socket.create_connection(("127.0.0.1", s.listen_port())) as spy:
            spy.sendall(b"\x13BitTorrent protocol" + bytes(8) + wanted + b"-XX0000-abcdefghijkl")
            a = self.wait_for(s, lt.ip_ban_alert)
        self.assertEqual(a.banned_address, "127.0.0.1")

    def test_reply(self):
        """One session announces a torrent, and another asks the DHT for it."""
        first = self.start(enable_dht=True, dht_restrict_routing_ips=False, dht_restrict_search_ips=False)
        self.add(first)
        node = "127.0.0.1:%d" % first.listen_port()
        second = self.start(enable_dht=True, dht_restrict_routing_ips=False, dht_restrict_search_ips=False, dht_bootstrap_nodes=node)
        self.wait_for(second, lt.dht_bootstrap_alert)
        h = self.add(second)
        h.force_dht_announce()
        third = self.start(enable_dht=True, dht_restrict_routing_ips=False, dht_restrict_search_ips=False, dht_bootstrap_nodes=node)
        self.wait_for(third, lt.dht_bootstrap_alert)
        h = self.add(third)
        for _ in lib.loop_until_timeout(20, msg="dht_reply_alert"):
            h.force_dht_announce()
            third.wait_for_alert(300)
            found = [a.num_peers for a in third.pop_alerts() if isinstance(a, lt.dht_reply_alert)]
            if found:
                break
        self.assertGreater(found[0], 0)


class FixedTest(MoreTest):
    def test_no_error(self):
        """No error has the same words whatever failed before, and on Windows they are those of Windows."""
        with self.assertRaises(OSError):
            os.stat("/no/such/file")
        said = "The operation completed successfully" if os.name == "nt" else "Success"
        self.assertEqual((lt.error_code().message(), lt.system_category().message(0)), (said, said))
        if os.name == "nt":
            self.assertEqual(lt.system_category().message(-1), "Unknown error (-1)")
            self.assertFalse(lt.system_category().message(5).endswith((".", "\n")))

    def test_file_entry_flags(self):
        self.assertEqual(lt.create_file_entry("a", 1, lt.file_flags_t.flag_hidden).flags, lt.file_flags_t.flag_hidden)

    def test_full_pipe(self):
        """A pipe that is full or gone costs no alert, no word on stderr and no later call."""
        s = self.start()
        r, w = os.pipe()
        os.set_blocking(w, False)
        with self.assertRaises(BlockingIOError):
            while True:
                os.write(w, b"x" * 4096)
        with unittest.mock.patch("traceback.print_exc") as said:
            s.set_alert_fd(w)
            for _ in range(3):
                s.post_torrent_updates()
                self.wait_for(s, lt.state_update_alert)
            while select.select([r], [], [], 0)[0]:
                os.read(r, 4096)
            for _ in lib.loop_until_timeout(10, msg="a byte in the pipe"):
                s.post_torrent_updates()
                s.wait_for_alert(100)
                s.pop_alerts()
                if select.select([r], [], [], 0.05)[0]:
                    break
            os.close(w)
            s.post_torrent_updates()
            self.wait_for(s, lt.state_update_alert)
            time.sleep(0.3)
        os.close(r)
        said.assert_not_called()

    def test_scripts(self):
        """Web servers with a script that hands out pieces (BEP 17), which libtorrent's calls ignore."""
        asked = []

        class Script(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                body = b"x" * min(16384, 40000 - 16384 * int(q["piece"][0]))
                if "ranges" in q:
                    body = b"".join(body[int(a) : int(b) + 1] for a, b in (r.split("-") for r in q["ranges"][0].split(",")))
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Script)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/seed" % server.server_port
        maker, _ = self.made(("a", 40000))
        warnings.simplefilter("ignore", DeprecationWarning)
        maker.add_http_seed(url)
        d = maker.generate()
        self.assertEqual(d[b"httpseeds"], [url.encode()])
        plain = lt.torrent_info({b"info": d[b"info"]})
        plain.add_http_seed(url)
        for how in ("file", "info", "call"):
            asked.clear()
            with tempfile.TemporaryDirectory() as folder:
                ti = plain if how == "info" else lt.torrent_info(d if how == "file" else {b"info": d[b"info"]})
                h = self.start().add_torrent({"ti": ti, "save_path": folder})
                if how == "call":
                    self.assertEqual(h.http_seeds(), [])
                    h.add_http_seed(url)
                self.assertEqual(h.http_seeds(), [url])
                for _ in lib.loop_until_timeout(15, msg="downloading"):
                    if h.status().is_seeding:
                        break
                self.assertTrue(asked)
                h.remove_http_seed(url)
                self.assertEqual(h.http_seeds(), [])

    def test_buffers(self):
        """The bytes of a torrent file are those that the dictionaries give."""
        maker, folder = self.made(("a", 40000))
        maker.set_creation_date(1)
        self.assertEqual(maker.generate_buf(), lt.bencode(maker.generate()))
        p = self.params(maker, folder)
        self.assertEqual(lt.write_torrent_file_buf(p, 0), lt.bencode(lt.write_torrent_file(p, 0)))

    def test_open_files(self):
        maker, folder = self.made(("a", 40000))
        h = self.seeding(self.start(), maker, folder)
        h.read_piece(0)
        for _ in lib.loop_until_timeout(10, msg="an open file"):
            files = h.file_status()
            if files:
                break
        self.assertEqual(files[0].open_mode, lt.file_open_mode.read_only)
        age = datetime.datetime.now() - files[0].last_use
        self.assertLess(abs(age), datetime.timedelta(seconds=30))

    def test_posted_lists(self):
        """What the alerts of the post functions carry is what the functions without an alert give."""
        maker, folder = self.made(("t/a", 20000), ("t/b", 40000), flags=lt.create_torrent.v1_only)
        seed = self.start()
        theirs = self.seeding(seed, maker, folder)
        theirs.add_tracker({"url": "http://127.0.0.1:1/a", "tier": 3})
        s = self.start()
        with tempfile.TemporaryDirectory() as empty:
            h = s.add_torrent(self.params(maker, empty))
            h.set_download_limit(20000)
            h.connect_peer(("127.0.0.1", seed.listen_port()))
            for _ in lib.loop_until_timeout(15, msg="a piece on its way"):
                h.post_download_queue()
                found = self.wait_for(s, lt.piece_info_alert).piece_info
                if found:
                    break
            self.assertEqual(set(found[0]), {"piece_index", "blocks_in_piece", "blocks"})
            self.assertEqual(found[0]["blocks_in_piece"], len(found[0]["blocks"]))
            h.post_peer_info()
            peers = self.wait_for(s, lt.peer_info_alert).peer_info
            self.assertEqual([p.ip for p in peers], [("127.0.0.1", seed.listen_port())])
            h.pause()
            s.remove_torrent(h)
        theirs.post_file_progress(0)
        self.assertEqual(self.wait_for(seed, lt.file_progress_alert).files, [20000, 40000])
        theirs.post_trackers()
        trackers = self.wait_for(seed, lt.tracker_list_alert).trackers
        self.assertEqual([(t["url"], t["tier"]) for t in trackers], [("http://127.0.0.1:1/a", 3)])

    def test_dht_state(self):
        """What a program puts into the state of the DHT is saved with it, and comes back."""
        h = lt.sha1_hash(b"a" * 20)
        p = lt.session_params()
        state = p.dht_state
        state.nids = [("1.2.3.4", h)]
        state.nodes = [("1.2.3.4", 5)]
        state.nodes6 = [("2001::1", 6)]
        p.dht_state = state
        back = lt.read_session_params(lt.write_session_params_buf(p)).dht_state
        self.assertEqual((back.nids, back.nodes, back.nodes6), ([("1.2.3.4", h)], [("1.2.3.4", 5)], [("2001::1", 6)]))
        self.assertEqual(back, state)
        self.assertNotEqual(back, lt.dht_state())

    def test_session_params_settings(self):
        p = lt.session_params()
        p.settings["user_agent"] = "me"
        self.assertEqual(p.settings["user_agent"], "me")

    def test_magnet_not_text(self):
        uri = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=%ff"
        self.assertEqual(lt.parse_magnet_uri(uri).name, "_")
        self.assertEqual(lt.parse_magnet_uri_dict(uri)["name"], "_")

    def test_web_seed_without_login(self):
        maker, _ = self.made(("a", 40000))
        info = lt.torrent_info(lt.bencode(maker.generate()))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            info.set_web_seeds([{"url": "http://example.com/"}])
            self.assertEqual(info.web_seeds()[0]["url"], "http://example.com/")
            self.assertEqual(info.web_seeds()[0]["auth"], "")

    def test_padding_priority(self):
        """The priority of a padding file is the same whichever way it is set or asked for."""
        maker, folder = self.made(("t/a", 20000), ("t/b", 40000), flags=lt.create_torrent.canonical_files)
        h = self.start().add_torrent(self.params(maker, folder))
        self.assertEqual(h.torrent_file().num_files(), 4)
        for change in (lambda: h.prioritize_files([4, 4, 4]), lambda: h.file_priority(1, 4), lambda: h.file_priority(0, 1)):
            change()
            time.sleep(0.2)
            self.assertEqual([h.get_file_priorities()[i] for i in (1, 3)], [0, 0])
            self.assertEqual([h.file_priority(i) for i in (1, 3)], [0, 0])


class FullDiskTest(MoreTest):
    """No file of this process may grow past 64 KiB for a while, which a download takes for a full disk."""

    def fill(self, managed):
        """Changes another flag while the disk is full. Then there is room again, and the download has to end."""
        import resource

        size = 40 * 16384
        maker, folder = self.made(("full/a", size))
        save = tempfile.TemporaryDirectory()
        self.addCleanup(save.cleanup)
        # The two leave each other while the download only uploads, and call again a second later.
        seed, leech = self.start(), self.start(optimistic_disk_retry=2, min_reconnect_time=1)
        self.seeding(seed, maker, folder)
        p = self.params(maker, save.name)
        p.flags &= ~lt.torrent_flags.paused
        if not managed:
            p.flags &= ~lt.torrent_flags.auto_managed
        up, other = lt.torrent_flags.upload_mode, lt.torrent_flags.sequential_download
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (65536, limits[1]))
        try:
            h = leech.add_torrent(p)
            h.connect_peer(("127.0.0.1", seed.listen_port()))
            for _ in lib.loop_until_timeout(15, msg="the disk is full"):
                if h.flags() & up:
                    break
            h.set_flags(other)
            if not managed:
                self.assertEqual(h.status().flags & (up | other), up | other)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        if not managed:
            h.unset_flags(up)
        for _ in lib.loop_until_timeout(20, msg="the download goes on"):
            if h.status().is_seeding:
                break
        self.assertEqual(h.flags() & (up | other), other)
        with open(os.path.join(save.name, "full", "a"), "rb") as f:
            self.assertEqual(f.read(), b"x" * size)

    def test_goes_on_by_itself(self):
        self.fill(True)

    def test_goes_on_when_told(self):
        self.fill(False)


class WindowsPathTest(unittest.TestCase):
    r"""What the module makes of `\` and `/` on Windows, tried on any system. libtorrent's tests show it there too."""

    def setUp(self):
        patch = unittest.mock.patch.object(lt._values, "WINDOWS", True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_files(self):
        fs = lt.file_storage()
        fs.add_file("t\\sub\\a", 1)
        fs.add_file("t/sub/b", 1, lt.file_flags_t.flag_symlink, 0, "sub\\a")
        fs.add_file("D:/other\\c", 1)
        self.assertEqual(fs.name(), "t")
        self.assertEqual([fs.file_path(i) for i in range(3)], ["t\\sub\\a", "t\\sub\\b", "D:\\other\\c"])
        self.assertEqual([fs.file_path(i, "C:\\x") for i in range(3)], ["C:\\x\\t\\sub\\a", "C:\\x\\t\\sub\\b", "D:\\other\\c"])
        self.assertEqual([fs.file_path(0, x) for x in ("C:\\", "C:/x/", ".")], ["C:\\t\\sub\\a", "C:/x/t\\sub\\a", "t\\sub\\a"])
        self.assertEqual([fs.file_name(0), fs.symlink(1)], ["a", "t\\sub\\a"])
        self.assertEqual([fs.file_absolute_path(i) for i in range(3)], [False, False, True])
        # Neither a path without a drive nor a drive without a separator is whole.
        for path in ("\\a", "C:a"):
            fs.rename_file(0, path)
            self.assertFalse(fs.file_absolute_path(0))

    def test_torrent(self):
        """A torrent has the parts of a path, whichever separator the program used."""
        maker = lt.create_torrent([lt.create_file_entry("t\\sub\\a", 5), lt.create_file_entry("t/b", 5)], 16384, lt.create_torrent.v1_only)
        for i in range(maker.num_pieces()):
            maker.set_hash(i, b"x" * 20)
        info = maker.generate()[b"info"]
        self.assertEqual((info[b"name"], [f[b"path"] for f in info[b"files"]]), (b"t", [[b"sub", b"a"], [b"b"]]))

    def test_names(self):
        p = lt.add_torrent_params()
        p.renamed_files = {0: "t\\a", 1: "t/b"}
        self.assertEqual(p.renamed_files, {0: "t\\a", 1: "t\\b"})
        p.save_path = "C:\\\udcff"
        self.assertEqual((p.save_path, lt.write_resume_data(p)[b"save_path"]), ("C:\\\udcff", b"C:\\\xed\xb3\xbf"))
        p.save_path = b"C:\\\xff"
        self.assertEqual(p.save_path, "C:\\\udcff")


class PathTest(MoreTest):
    """Names whose bytes are not UTF-8. libtorrent uses them, but its Python module cannot read them back."""

    def test_torrent(self):
        """Files with such names are found, hashed and written into the torrent with every byte."""
        with tempfile.TemporaryDirectory() as folder:
            top = os.fsencode(folder) + b"/t"
            os.makedirs(top + b"/\xfed")
            for name in (b"/\xff.txt", b"/\xfed/b", b"/c\xc3\xa9"):
                with open(top + name, "wb") as f:
                    f.write(b"x" * 20000)
            os.symlink(b"\xff.txt", top + b"/\xfal")
            files = lt.list_files(os.fsdecode(top), flags=lt.create_torrent.symlinks)
            self.assertEqual({os.fsencode(f.filename) for f in files}, {b"t/\xff.txt", b"t/\xfed/b", b"t/c\xc3\xa9", b"t/\xfal"})
            for kind in (lt.create_torrent.v1_only, 0, lt.create_torrent.v2_only):
                maker = lt.create_torrent(files, 16384, kind | lt.create_torrent.symlinks)
                lt.set_piece_hashes(maker, folder)
                info = maker.generate()[b"info"]
                if kind != lt.create_torrent.v2_only:
                    paths = [b"/".join(f[b"path"]) for f in info[b"files"] if b"p" not in f.get(b"attr", b"")]
                    self.assertEqual(set(paths), {b"\xff.txt", b"\xfed/b", b"c\xc3\xa9", b"\xfal"})
                    self.assertEqual([f[b"symlink path"] for f in info[b"files"] if b"symlink path" in f], [[b"\xff.txt"]])
                if kind != lt.create_torrent.v1_only:
                    self.assertEqual(list(info[b"file tree"]), [b"c\xc3\xa9", b"\xfal", b"\xfed", b"\xff.txt"])

    def test_download(self):
        """A torrent goes into such a folder, gets such a name, moves, and is found again from its resume data."""
        maker, source = self.made(("t/a", 40000))
        seed = self.start()
        self.seeding(seed, maker, source)
        s = self.start()
        with tempfile.TemporaryDirectory() as folder:
            top = os.fsencode(folder)
            p = self.params(maker, top + b"/\xfds")
            h = s.add_torrent(p)
            self.assertEqual(os.fsencode(h.status().save_path), top + b"/\xfds")
            h.connect_peer(("127.0.0.1", seed.listen_port()))
            for _ in lib.loop_until_timeout(15, msg="downloading"):
                if h.status().is_seeding:
                    break
            h.rename_file(0, os.fsdecode(b"t/\xfca"))
            a = self.wait_for(s, lt.file_renamed_alert)
            self.assertEqual(os.fsencode(a.new_name()), b"t/\xfca")
            a.message()
            h.move_storage(top + b"/m\xfb/n")
            a = self.wait_for(s, lt.storage_moved_alert)
            self.assertEqual(os.fsencode(a.storage_path()), top + b"/m\xfb/n")
            with open(top + b"/m\xfb/n/t/\xfca", "rb") as f:
                self.assertEqual(f.read(), b"x" * 40000)
            self.assertFalse(os.path.exists(top + b"/\xfds/t"))
            h.save_resume_data(lt.save_resume_flags_t.save_info_dict | lt.save_resume_flags_t.flush_disk_cache)
            kept = lt.write_resume_data_buf(self.wait_for(s, lt.save_resume_data_alert).params)
            d = lt.bdecode(kept)
            self.assertEqual((d[b"save_path"], d[b"mapped_files"]), (top + b"/m\xfb/n", [b"t/\xfca"]))
            s.remove_torrent(h)
            back = self.start().add_torrent(lt.read_resume_data(kept))
            for _ in lib.loop_until_timeout(10, msg="the torrent seeds"):
                if back.status().is_seeding:
                    break
            self.assertEqual({0: b"t/\xfca"}, {k: os.fsencode(v) for k, v in lt.read_resume_data(kept).renamed_files.items()})
