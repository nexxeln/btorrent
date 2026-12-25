# utp

uTP (BEP 29) carries a stream over UDP and gives way to other traffic. `btorrent.utp.Sockets` holds the connections of one UDP socket, or of one lane's share of it. It does no IO and needs no effects: packets, bytes and the time go in, packets and events come out.

## Using it

Keep one `Output` and one buffer. For each batch of datagrams, with one `now` for all of it:

1. Give each datagram to `packet`. It answers false when the datagram is not uTP, so the DHT and the trackers can have it.
2. Handle `out.events`. On `Readable` call `receive`; an empty buffer trades places with the socket's own, so nothing is copied. `send` here too, so that acks ride on data.
3. Call `flush`. It acks what nothing else acked, and may add events.
4. Send `out.packets`, then clear them and the events.

- `send` answers how many bytes it took. `Writable` follows when it takes more.
- A `Failed` connection still has to be let go with `close`. After `close` the peer gets every byte that `send` took, then the end of the stream.
- Call `tick` at `next_deadline`.
- Give a datagram that the system refused to `refused`, but not for `WouldBlock`: keep `out` and send it later.
- Wait for the socket to be readable. Don't sleep: a sleep of 20 µs between reads halved the speed on loopback.

A `Run` in `out.packets` is up to 64 datagrams of one size to one address, made for `Device.send_segments`. Runs marked `probe` must carry the don't-fragment bit.

Several `Sockets` can share a port: set `Options.lane` and `lanes`, and route datagrams with `lane_of`.

## The same as libtorrent

Every decision about sending is libtorrent 2.1.2's: LEDBAT, slow start, when a packet counts as lost, the search for the packet size, timeouts. `replay_tests.blood` proves it. `traces/` holds what two real libtorrent sockets were given and what they sent over a simulated link with loss, late and damaged packets, a small packet size, a slow link, and other settings. btorrent has to send the same packets and count the same.

The tests turn `Options.quick_recovery` off, which is the largest of the differences below. The program that recorded the traces is not included. 300 random links and 300 with damaged packets were replayed as well.

## Different from libtorrent

| What | libtorrent | btorrent |
|---|---|---|
| A packet that is lost again, or losses at the end of a window | waits for the timeout, at least 500 ms, and starts over with a window of one packet | `quick_recovery`: finds them by when they were sent, as TCP's RACK does. Sends the first missing packet again when acks stop for two round trips. The window shrinks as for any loss |
| Selective acks | can leave out the last packets that arrived | cover all of them, in multiples of 4 bytes as BEP 29 asks |
| `utp_syn_resends` | has no effect: one SYN, then the connection fails | that many SYNs, spread over `utp_connect_timeout` |
| The same SYN twice | opens a second connection | acks it again |
| A closed receive window that opens again | says nothing, and the sender can wait for ever | says so. A sender also asks, and does not give up on a peer that has stopped reading |
| A packet the system refuses because its buffer is full | is made again later and counts as sent again: 239 of 1,025 in a stream of 1 MB through 5,000 bytes of buffer | waits in `out`. Sockets make no more once 1 MiB waits |
| After a path swallowed a large packet | limits later connections to the size it was about to try | to one byte less than what got lost |
| A packet for a connection that isn't here, such as one of a program that ran before | says nothing | answers with a reset, to 50 packets a second at most for each lane and port, and calls the peer again if that peer had turned us away |
| A peer from an earlier session that takes the connection and hangs up before the handshake | is called again after `min_reconnect_time`, a minute | after 5 and 15 s, and then as any other. It may hold the connection to the program that ran before, and lets go of it when nothing answers there. That holds only for a refusal over uTP: with `peer_transport_order` 1 or 2, a peer that hangs up over TCP is called again after a minute |

A download limit holds uTP to the byte, because a connection reads no more than it was granted. The rest waits in the receive window.

Some network devices refuse a send that the system should split into datagrams, which showed on a virtual link with a delay. The datagrams then go out one by one.

There is no counterpart to the `utp-log` build choice. `status` and the counters say how a connection is doing, and a trace shows every packet.

## Speed

Measured on 4 vCPUs of an AMD EPYC with Linux 6.1, both ends on it, one connection, socket buffers at the system's limit of 212,992 bytes. Build `btorrent.utp.bench.main` with `--release`; libtorrent's side drives its own sockets without the rest of its session. That program, and the relay that delays and drops packets, are not included.

| From | To | Loopback, MB/s |
|---|---|---|
| btorrent | btorrent | 1,360 to 1,995 in four runs |
| btorrent | libtorrent | 259 to 379 in six runs |
| libtorrent | libtorrent | 82 to 172 in six runs |

Whole clients, 64 MiB over uTP on loopback: libtorrent downloads from btorrent at 46 to 78 MB/s in 29 runs with 1 and 3 lanes, and from libtorrent at 32 to 50 in three.

Without `quick_recovery`, btorrent sent to libtorrent at 32 to 41 MB/s. It sends in large bursts that overflow the receive buffer, and most of the time went into timeouts. About 5% of the packets still have to go again there.

With a round trip of 50 ms and 1% loss each way, both move about 0.6 MB/s. LEDBAT's answer to loss sets that speed, and it is the sender's choice: a faster answer would only speed up uploads, and take more from other traffic than libtorrent does.

One system call for each datagram costs more than everything here. In C on the same machine, single sends moved 140 MB/s, `sendmmsg` 240, and segmentation at both ends 2,340.

## Reaching a peer: uTP or TCP

libtorrent calls a peer that may speak both over uTP first. When that gives up, after 3 s by default, it tries TCP. btorrent calls over uTP first too, but does not wait that long. `peer_transport_order` changes the order:

- **0, the default: uTP goes first,** as in libtorrent.
- **1: TCP goes first.** It starts sooner and is faster on long ways.
- **2: TCP goes first while a torrent downloads, and uTP once it only uploads.** Both fill the line, but uTP makes way for everything else on it.

**1 and 2 have a known fault** with a peer that takes only uTP. Its system accepts the TCP connection, the peer hangs up, and btorrent calls it over uTP only when it is due again, about a minute later.

The other transport joins after `utp_fallback_delay` (250 ms), or at once when the first is refused. The first to connect is kept, and the other is closed before it said anything, so a peer never has two connections. With `utp_fallback_delay` = 0 the second waits until the first has failed, as in libtorrent.

Downloads from a libtorrent 2.1.2 seed that takes both, on a link of 1 Gbit/s, with order 1 or 2 (TCP first) and with the default (uTP first). Each number is the middle one of 6 runs:

| Round trip | First MiB: TCP / uTP first | Speed: TCP / uTP first |
|---|---|---|
| 5 ms | 76 / 106 ms | 70 / 54 MB/s |
| 50 ms | 484 / 772 ms | 22 / 15 MB/s |
| 200 ms | 1,826 / 2,856 ms | 6 / 4 MB/s |

A home line with 100 Mbit/s down and 10 up, 40 ms away from everybody, on which we seed to four peers. The middle one of 3 runs:

| We seed over | Somebody else's upload | A ping without that upload |
|---|---|---|
| nothing | 1.20 MB/s | 42 ms |
| uTP | 0.92 MB/s | 141 ms |
| TCP | 0.19 MB/s | 222 ms |

The same line while we download 256 MiB from two seeds and give to four others, with somebody else's upload running. The middle one of 7 runs, over TCP alone and with the default:

| We call over | Download done after | Somebody else's upload | A ping |
|---|---|---|---|
| TCP | 29.5 s (28.9 to 33.0) | 0.98 MB/s | 212 ms |
| uTP first | 45.5 s (40.4 to 51.9) | 1.06 MB/s | 210 ms |

So uTP makes a download take half as long again there and leaves others hardly more. Order 2 is meant for that, once its fault is gone.

What a peer that never answers uTP costs when uTP goes first, as the median time until the first 256 KiB are here:

| Round trip | TCP alone | btorrent, 250 ms | libtorrent's way |
|---|---|---|---|
| 50 ms | 512 ms | 754 ms | 3,505 ms |
| 200 ms | 1,830 ms | 2,086 ms | 4,850 ms |

- **Remembering:** a peer where uTP failed is called over TCP from then on. When TCP was only faster and the peer then hangs up before the handshake, uTP is tried at once, alone and with its full time. When TCP was first by the settings, uTP is tried that way only the next time the peer is due.
- **Encryption:** both attempts use the same choice, so `out_enc_policy` holds either way. A peer that hangs up on an encrypted hello is called again without encryption over the same transport.
- **Limits:** while a peer may have both sockets, it counts twice against `connections_limit`.
- **No race:** behind a proxy, with one of `enable_outgoing_tcp` and `enable_outgoing_utp` off, or with nowhere to send uTP from. Behind a proxy uTP goes first, because TCP always gets as far as the proxy.

The race is in `lane/race.blood`, and the session's side of it in `session/peers.blood`.
