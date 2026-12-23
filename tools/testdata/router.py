#!/usr/bin/env python3
"""router.py <own address> <external address>: a router that maps ports with UPnP and NAT-PMP, to run
upnp_test against. It prints each request it gets."""
import http.server
import re
import socket
import socketserver
import struct
import sys
import threading

OWN, OUTSIDE = sys.argv[1], sys.argv[2]
SERVICE = "urn:schemas-upnp-org:service:WANIPConnection:1"
DEVICE = f"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>
<device><deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType><friendlyName>stand-in</friendlyName>
<manufacturer>nobody</manufacturer><modelName>stand-in</modelName><UDN>uuid:0</UDN><serviceList><service>
<serviceType>{SERVICE}</serviceType><serviceId>urn:upnp-org:serviceId:WANIPConn1</serviceId>
<controlURL>/control</controlURL><eventSubURL>/event</eventSubURL><SCPDURL>/scpd.xml</SCPDURL>
</service></serviceList></device></root>"""


def say(text):
    print(text, flush=True)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


class Web(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body.encode())
        self.close_connection = True

    def do_GET(self):
        say(f"GET {self.path}")
        self.answer(DEVICE)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        action = re.search(r"<u:(\w+)", body)[1]
        what = {k: v for k, v in re.findall(r"<(New\w+)>([^<]*)<", body)}
        say(f"{action} {what.get('NewProtocol', '')} {what.get('NewExternalPort', '')} -> {what.get('NewInternalClient', '')}:{what.get('NewInternalPort', '')}".rstrip(" ->:"))
        result = f"<NewExternalIPAddress>{OUTSIDE}</NewExternalIPAddress>" if action == "GetExternalIPAddress" else ""
        self.answer(
            '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
            f'<u:{action}Response xmlns:u="{SERVICE}">{result}</u:{action}Response></s:Body></s:Envelope>'
        )

    def log_message(self, *_):
        pass


def discovery():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", 1900))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton("239.255.255.250") + socket.inet_aton(OWN))
    while True:
        data, who = s.recvfrom(2000)
        if not data.startswith(b"M-SEARCH"):
            continue
        s.sendto(
            f"HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\nST: upnp:rootdevice\r\nUSN: uuid:0::upnp:rootdevice\r\nEXT:\r\nSERVER: stand-in\r\nLOCATION: http://{OWN}:5000/device.xml\r\n\r\n".encode(), who
        )


def natpmp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((OWN, 5351))
    while True:
        d, who = s.recvfrom(100)
        if d[0] != 0:
            s.sendto(struct.pack(">BBHI", 0, 128, 1, 1), who)
        elif d[1] == 0:
            say("NAT-PMP address")
            s.sendto(struct.pack(">BBHI", 0, 128, 0, 1) + socket.inet_aton(OUTSIDE), who)
        else:
            _, op, _, inside, outside, life = struct.unpack(">BBHHHI", d[:12])
            say(f"NAT-PMP {'udp' if op == 1 else 'tcp'} {inside} -> {outside} for {life}")
            s.sendto(struct.pack(">BBHIHHI", 0, 128 + op, 0, 1, inside, outside, life), who)


only = sys.argv[3:] or ["upnp", "natpmp"]
if "upnp" in only:
    threading.Thread(target=discovery, daemon=True).start()
    threading.Thread(target=Server((OWN, 5000), Web).serve_forever, daemon=True).start()
if "natpmp" in only:
    threading.Thread(target=natpmp, daemon=True).start()
threading.Event().wait()
