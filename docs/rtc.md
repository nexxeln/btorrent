# rtc

WebTorrent: peers that are web browsers, or clients that speak to them, reached over WebRTC data channels. `btorrent.rtc.Rtc` holds every such connection of a session and the WebSocket trackers that introduce the peers. It does no IO and needs no effects.

## Using it

Make one `Rtc` for the session, with 32 fresh random bytes and the time. Tell `rtc.peers.set_network` which UDP sockets there are and where the STUN servers in `webtorrent_stun_server` are. These are the sockets that uTP and the DHT use; WebRTC needs no port of its own.

One `Output` and one list of `Task`s collect what comes out. For each batch, with one `now` for all of it:

1. Give each datagram for which `is_rtc` holds to `rtc.peers.packet`. It answers false when the datagram belongs to nobody here.
2. Give each `tracker.Action.Signal` to `ask`. The request ends in one `Task.Answered` or `Task.Failed`, which go to its torrent's `Announcer`.
3. Give `Task.Step` to `http.Fetches.carry`, what that hears to `heard`, and `Task.Drop` to `http.Fetches.cancel`.
4. Handle `out.events`. On `Connected` the connection works like one over TCP: `peers.send` answers how many bytes it took, and `Writable` follows when it takes more; on `Readable` call `peers.receive`. On `Lookup` find the `.local` name over multicast DNS, and give what comes of it to `peers.found`. After `Failed`, call `peers.close`.
5. Call `flush`, then send `out.runs` and `out.clear()`.

Call `tick` at `next_deadline`, `forget` when a torrent goes, and `abort` when the session ends. `end` wipes the keys.

A `Run` is up to 64 datagrams of one size to one address, made for `Device.send_segments`. Wait for the socket to be readable; don't sleep.

DTLS packets say nothing about which connection they belong to, only where they come from. So one lane has to own the `Rtc` and get all its datagrams.

## In the session

`lane/rtc.blood` puts the `Rtc` in lane 0, made when the first `ws` or `wss` tracker is asked. The other lanes hand lane 0 the WebRTC datagrams that reach them.

- `session/webtorrent.blood` does what needs the network: it looks up the STUN server, carries the connections to the trackers, and finds the names that peers give for their addresses.
- A connected peer waits until the session lets it in. After that it is a peer like any other, with `Transport.Rtc`. Both sides count it as one they connected to, as in libtorrent.
- With any proxy set, or while the session has no way it may use, WebRTC is off: no tracker, STUN server or peer hears from it, and WebSocket trackers fail with "network unreachable". `session/route_tests.blood` checks the settings that leave no way.
- `ws` and `wss` trackers are not asked for SSL torrents, whose peers have to speak TLS. They fail with the error for peers without TLS.
- No counter stands for these peers alone. libtorrent has none either, and counts them as `num_ssl_peers` by mistake.

## How it works

| File | What it does |
|---|---|
| `trackers.blood` | `Rtc`: one WebSocket for each tracker, shared by its torrents |
| `websocket.blood` | frames and the handshake (RFC 6455) |
| `signal.blood`, `sdp.blood` | the tracker's JSON messages, and session descriptions (RFC 8866) |
| `peers.blood` | `Peers`: all connections over the session's UDP sockets |
| `ice.blood`, `stun.blood` | finds a pair of addresses that reach each other (RFC 8445, RFC 8489) |
| `dtls.blood` | DTLS 1.2 with a certificate for each connection (RFC 6347) |
| `sctp.blood` | a reliable stream and the data channel on it (RFC 9260, RFC 8831, RFC 8832) |

- One question to the STUN servers serves all connections. It is asked again after 20 seconds while anybody waits.
- Each connection has its own key and certificate, so two peers can't tell that they talk to the same client.
- A peer's certificate has to have the hash its description promised. Nothing else in the certificate counts: libtorrent's peers show certificates of version 1.
- Peers that don't bind the keys to the handshake (RFC 7627, the extended master secret) are refused. Browsers and libtorrent do it.
- When two peers make each other an offer at once, one connection stays.
- A connection that we close waits up to 10 seconds for the peer to close its side of the channel. libdatachannel loses what it has not read when DTLS ends before that.

## The same as libtorrent

The rows in `parity/rows/rtc.tsv` name the tests. Error numbers and texts are those of libtorrent's libraries, for example `boost.beast.websocket` 18 for a server that declines.

It is always built in, so there is no counterpart to the `webtorrent` build choice. Without a `ws` or `wss` tracker nothing of it runs, and no STUN server is asked.

## Different from libtorrent

| What | libtorrent | btorrent |
|---|---|---|
| UDP ports | a new one for each connection | the session's own |
| WebSocket trackers and the proxy | connects past the proxy, whatever the settings say | refuses while a proxy is set |
| A tracker that falls silent | noticed when TCP gives up | given up after 60 seconds without an answer to pings |
| A lost packet | three reports that pass it over, or a timeout of at least 200 ms | also by when it was sent, and the last packet is sent again after two round trips |

## Checking it against libdatachannel

`rtc/check/main.blood` is one peer over a real UDP socket. `rtc/check/run.sh` runs two of them against each other, and with `PEER=path` against another implementation, in both roles and directions. We used a small peer on the libdatachannel that libtorrent 2.1.2 ships. It is not in this repository.

## Checking it against libtorrent

A session of ours and libtorrent 2.1.2, built with WebRTC, found each other through a WebSocket tracker and downloaded one from the other. Both directions ended with the same bytes. The scripts for it are not in this repository. libtorrent alone needs an address that is not link-local on the machine, because its WebRTC library offers no other.

## Speed

Measured on 4 vCPUs of an AMD EPYC with Linux 6.1, both ends on it, one connection, one way, 60 to 300 MB, socket buffers at the system's limit of 212,992 bytes.

| From | To | Loopback, MB/s |
|---|---|---|
| btorrent | btorrent | 362 to 657 in four runs |
| btorrent | libdatachannel | 25 to 88 in twenty runs |
| libdatachannel | btorrent | 31 to 58 in four runs |
| libdatachannel | libdatachannel | 21 to 52 in nine runs |

Without sockets, `blood bench -k rtc` moves 5,650 MB/s through SCTP and 815 MB/s through SCTP and DTLS, sealing and opening on one processor.

- Half of the time goes to the kernel, and a quarter to AES-GCM.
- Inside DTLS a checksum proves nothing, so both sides agree to leave it out (RFC 9653). libdatachannel does too. That was a fifth of the sender's time.
- The kernel's receive buffer holds about 200 packets. When it overflows, the window shrinks. A larger `net.core.rmem_max` helps.

### Whole sessions

One torrent of 1 GiB between two sessions in processes of their own, on the same machine over loopback, files in memory, timed from the first connection to the last piece. Measured on 23 December 2026. libtorrent is 2.1.2, built with WebRTC and OpenSSL 3.0.13.

| From | To | WebRTC, MB/s | Median |
|---|---|---|---|
| btorrent | btorrent | 328 to 370 in six runs | 346 |
| btorrent | libtorrent | 101 to 139 in four runs | 133 |
| libtorrent | btorrent | 117 to 129 in four runs | 120 |
| libtorrent | libtorrent | 58 to 73 in four runs | 69 |

That is with four lanes. With one lane btorrent moved 350 to 367 MB/s in six runs. Over TCP it moved 795 to 803 MB/s with one lane and 1,100 to 1,172 with four, in three runs each.

All WebRTC peers are on lane 0, so more lanes help them little. A busy one does not hold up what else lane 0 does:

| With one lane | Beside a WebRTC peer | Beside a TCP peer | Idle |
|---|---|---|---|
| A TCP peer's download from the same seed, MB/s, four runs | 632 to 774 | 571 to 703 | |
| The DHT's answer to a ping, median of each run, ms | 0.2 to 0.8 | 0.4 to 7.1 | 0.4 |
| The slowest answer, ms | 3.6 | 13.4 | 1.1 |

The WebRTC peer itself gets less beside a busy TCP peer: 230 to 269 MB/s in four runs.
