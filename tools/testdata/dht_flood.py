#!/usr/bin/env python3
"""Prints how many messages libtorrent's dht_flood.py sends, and the SHA-1 of them all with their random parts as zeros.

    python3 dht_flood.py <libtorrent's tools folder, with python3.patch applied>
"""
import hashlib
import runpy
import socket
import sys

sent = hashlib.sha1()
count = 0


class Socket:
    def __init__(self, *_):
        pass

    def sendto(self, message, _flags, address):
        global count
        count += 1
        message = bytearray(message)
        if count >= 30000:
            message[12:32] = bytes(20)
        message[46:66] = bytes(20)
        sent.update(b"%d %s %d\n" % (len(message), message, address[1]))


script = f"{sys.argv[1]}/dht_flood.py"
socket.socket = Socket
sys.argv = [script, "6881"]
runpy.run_path(script)
print(count, sent.hexdigest())
