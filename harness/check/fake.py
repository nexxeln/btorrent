"""A peer that does what a check wants, over TCP and without encryption."""

import select
import socket
import struct
import time

CHOKE, UNCHOKE, INTERESTED, HAVE, BITFIELD, REQUEST, PIECE, EXTENDED = 0, 1, 2, 4, 5, 6, 7, 20
REJECT, HASH_REQUEST, HASHES, HASH_REJECT = 16, 21, 22, 23


class Fake:
    def __init__(self, torrent, address, to, name=None, extended=False, v2=False):
        self.torrent, self.address = torrent, address
        self.id = name or b"-FF0001-" + address.encode().ljust(12, b"_")[:12]
        self.extended, self.v2, self.got = extended, v2, set()
        if to is None:
            self.door = socket.create_server((address, 0))
            self.port = self.door.getsockname()[1]
        else:
            self.greet(socket.create_connection(to, 5, (address, 0)))

    def accept(self, limit=20):
        self.door.settimeout(limit)
        self.greet(self.door.accept()[0])

    def greet(self, s):
        self.socket, self.left, self.messages, self.open = s, b"", [], True
        bits = bytes([0, 0, 0, 0, 0, 0x10 if self.extended else 0, 0, 0x14 if self.v2 else 4])
        self.send(b"\x13BitTorrent protocol" + bits + self.torrent.hash + self.id)
        self.greeted = False

    def send(self, b):
        try:
            self.socket.sendall(b)
        except OSError:
            self.open = False

    def message(self, kind, body=b""):
        self.send(struct.pack(">IB", len(body) + 1, kind) + body)

    def listen(self, seconds, answer=None):
        """Reads for a while, or until the other side hangs up. `answer` gets each message."""
        end = time.monotonic() + seconds
        while self.open and time.monotonic() < end:
            if not select.select([self.socket], [], [], max(0, end - time.monotonic()))[0]:
                break
            try:
                b = self.socket.recv(1 << 16)
            except OSError:
                b = b""
            if not b:
                self.open = False
            self.left += b
            if not self.greeted and len(self.left) >= 68:
                self.greeted, self.theirs, self.left = True, self.left[48:68], self.left[68:]
            while self.greeted and len(self.left) >= 4:
                n = struct.unpack(">I", self.left[:4])[0]
                if len(self.left) < 4 + n:
                    break
                m, self.left = self.left[4 : 4 + n], self.left[4 + n :]
                if m:
                    self.messages.append((m[0], m[1:]))
                    if answer:
                        answer(m[0], m[1:])
        return self.open

    def offer(self, data):
        """Says that it has every piece, and will `answer` with `data`."""
        pieces = len(self.torrent.pieces)
        self.data = data
        self.message(BITFIELD, bytes(sum(128 >> b for b in range(8) if i + b < pieces) for i in range(0, pieces, 8)))
        self.message(UNCHOKE)

    def answer(self, kind, body):
        if kind == REQUEST:
            piece, start, length = struct.unpack(">III", body)
            at = piece * self.torrent.piece + start
            self.message(PIECE, body[:8] + self.data[at : at + length])

    def seed(self, data, seconds):
        """Has every piece and gives `data` for what is asked."""
        self.offer(data)
        return self.listen(seconds, self.answer)

    def close(self):
        self.socket.close()
