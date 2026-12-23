"""Proxies: a made-up one hears the same from both libraries."""

import socket
import threading

import tell
import trackers
from node import Node, OURS, THEIRS
from tell import SERVER, check

ONE = tell.Torrent()


class Proxy:
    """An HTTP proxy that keeps the first words of everybody and refuses them."""

    def __init__(self):
        self.heads = []
        self.door = socket.create_server((SERVER, 0))
        self.port = self.door.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            c, _ = self.door.accept()
            head = b""
            while b"\r\n\r\n" not in head and (b := c.recv(4096)):
                head += b
            self.heads.append(head.decode("latin1"))
            c.sendall(b"HTTP/1.1 403 No\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            c.close()


def announce(h, url):
    trackers.add(h, ONE.bytes, [(url, 0)])
    h.wait(trackers.said("tracker_error", "tracker_reply"))


def asked(library, **settings):
    """What the proxy hears of an HTTPS tracker."""
    proxy = Proxy()
    way = {"proxy_type": 4, "proxy_hostname": SERVER, "proxy_port": proxy.port}
    with Node(library, **dict(way, **settings)) as n:
        n.do(announce, "https://server.test:8443/announce")
    return proxy.heads[:1]


@check("a proxy hears the name or the address of an HTTPS tracker, as proxy_send_host_in_connect and proxy_hostnames say")
def connect_lines():
    wrong = []
    for send in (False, True):
        for hostnames in (False, True):
            how = {"proxy_send_host_in_connect": send, "proxy_hostnames": hostnames}
            theirs = asked(THEIRS, **how)
            named = "CONNECT server.test:8443" in "".join(theirs)
            if named != (send or hostnames):
                wrong.append("libtorrent with %r: %r" % (how, theirs))
            wrong += tell.differ(theirs, asked(OURS, **how))
    return wrong
