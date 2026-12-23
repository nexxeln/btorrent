"""Routers that say no: what a session tells when its ports cannot be mapped, or neighbours cannot be looked for."""

import concurrent.futures
import http.server
import os
import re
import socket
import struct
import threading

import hands
import tell
from node import Node, OURS, THEIRS
from peers import TCP
from tell import check

# The address of a session behind the routers, and those of the routers.
HOME, ROUTER, FIRST = "7.7.7.1", "7.7.7.200", 201


def over_there(make):
    """What `make` returns, made on the machine of the routers. Sockets stay where they were made."""

    def run():
        with open("/run/netns/far") as f:
            os.setns(f.fileno(), os.CLONE_NEWNET)
        return make()

    # A thread of its own, since it does not come back from there.
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(run).result()


def udp(address, port, group=None):
    def make():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("" if group else address, port))
        if group:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(group) + socket.inet_aton(address))
        s.settimeout(0.1)
        return s

    return over_there(make)


class Router:
    """Answers PCP and NAT-PMP with an error, on UDP port 5351 of its own address."""

    def __init__(self, address, pcp, code):
        self.pcp, self.code = pcp, code
        self.socket = udp(address, 5351)
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                b, who = self.socket.recvfrom(2000)
            except TimeoutError:
                continue
            except OSError:
                return
            if len(b) < 2:
                continue
            if b[0] == 2 and self.pcp:
                answer = bytes([2, b[1] | 128, 0, self.code]) + struct.pack(">II", 30, 1000) + bytes(12) + b[24:]
            elif b[0] == 2:
                # It knows only NAT-PMP, and says so in that.
                answer = struct.pack(">BBHI", 0, 128, 1, 1000)
            elif b[1] == 0:
                answer = struct.pack(">BBHI4s", 0, 128, 0, 1000, socket.inet_aton("5.6.7.9"))
            else:
                answer = struct.pack(">BBHI", 0, 128 + b[1], self.code, 1000) + b[4:6] + bytes(6)
            self.socket.sendto(answer, who)

    def close(self):
        self.socket.close()


ROOT = """<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>
<URLBase>http://%s:%d</URLBase><device><deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType>
<friendlyName>box</friendlyName><manufacturer>x</manufacturer><modelName>none</modelName><UDN>uuid:0001</UDN><deviceList><device>
<deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType><deviceList><device>
<deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType><serviceList><service>
<serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType><serviceId>urn:upnp-org:serviceId:WANIPConnection</serviceId>
<controlURL>/control</controlURL><eventSubURL>/event</eventSubURL><SCPDURL>/scpd</SCPDURL></service></serviceList></device></deviceList>
</device></deviceList></device></root>"""
SAYS = """<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>%s</s:Body></s:Envelope>"""
FAULT = """<s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">
<errorCode>%d</errorCode><errorDescription>no</errorDescription></UPnPError></detail></s:Fault>"""
WAN = """<u:GetExternalIPAddressResponse xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1"><NewExternalIPAddress>5.6.7.9</NewExternalIPAddress></u:GetExternalIPAddressResponse>"""


class Box:
    """A router with UPnP that answers every request for a port with an error."""

    def __init__(self, code):
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def answer(self, status, body):
                self.send_response(status)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())

            def do_GET(self):
                self.answer(200, ROOT % self.server.server_address)

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                if "GetExternalIPAddress" in self.headers["SOAPAction"]:
                    self.answer(200, SAYS % WAN)
                else:
                    self.answer(500, SAYS % (FAULT % code))

            def log_message(self, *_):
                pass

        self.web = over_there(lambda: http.server.ThreadingHTTPServer((ROUTER, 0), Handler))
        self.group = udp(ROUTER, 1900, "239.255.255.250")
        self.talk = udp(ROUTER, 0)
        for run in (self.web.serve_forever, self.run):
            threading.Thread(target=run, daemon=True).start()

    def run(self):
        while True:
            try:
                b, who = self.group.recvfrom(2000)
            except TimeoutError:
                continue
            except OSError:
                return
            if b.startswith(b"M-SEARCH"):
                answer = "HTTP/1.1 200 OK\r\nST:upnp:rootdevice\r\nUSN:uuid:0001::upnp:rootdevice\r\nLocation: http://%s:%d/root.xml\r\n\r\n"
                self.talk.sendto((answer % self.web.server_address).encode(), who)

    def close(self):
        self.web.shutdown()
        self.web.server_close()
        self.group.close()
        self.talk.close()


def told(library, kinds, count=1, address=HOME, **settings):
    with Node(library, listen_interfaces=address + ":0", **TCP, **settings) as a:
        a.do(hands.port)
        a.do(hands.heard, kinds, count, 10)
        return sorted(tell.masked(tell.words(x), (re.escape(address) + r":\d+", address + ":PORT")) for x in a.do(hands.rest, 1) if x["what"] in kinds)


REFUSALS = [("PCP", True, 2), ("PCP", True, 8), ("NAT-PMP", False, 2), ("NAT-PMP", False, 3), ("NAT-PMP", False, 4), ("NAT-PMP", False, 5)]
for place, (name, pcp, code) in enumerate(REFUSALS):

    @check("a router refuses to map ports: %s error %d" % (name, code))
    def refused(pcp=pcp, code=code, address="7.7.7.%d" % (FIRST + place)):
        router = Router(address, pcp, code)
        try:
            return tell.differ(*[told(x, ("portmap_error", "portmap"), 2, enable_natpmp=True, natpmp_gateway=address) for x in (THEIRS, OURS)])
        finally:
            router.close()


@check("a router refuses to map ports: UPnP errors")
def refused_by_upnp():
    wrong = []
    # One after another, since a search reaches every router on the network.
    for code in (402, 501, 715, 716, 718, 724, 727, 999):
        box = Box(code)
        try:
            wrong += tell.differ(*[told(x, ("portmap_error", "portmap"), 2, enable_upnp=True) for x in (THEIRS, OURS)])
        finally:
            box.close()
    return wrong


@check("no local discovery when its port is taken")
def alone():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", 6771))
    with s:
        return tell.differ(*[told(x, ("lsd_error",), enable_lsd=True) for x in (THEIRS, OURS)])
