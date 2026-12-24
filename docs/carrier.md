# carrier

What sits between a socket and the peer protocol: protocol encryption (MSE), SOCKS 4 and 5 with UDP, HTTP CONNECT, and I2P's SAM. Nothing here opens a socket or reads a clock. The caller hands in bytes, the time in nanoseconds and random bytes, and gets back bytes to send.

## Layers on one connection

| | Start | Then |
|---|---|---|
| A proxy | `Tunnel.start(proxy, target, mut out)`, `None` when no proxy is set | `feed` |
| A stream over I2P | `Sam.connect(bridge.id(), destination, mut out)` or `Sam.accept(bridge.id(), mut out)` | `feed` |
| Encryption | `Mse.start(keys, hash, first, options, random, mut out)` or `Mse.accept(keys, options, random)` | `feed`, `found`, `finish` |

Send `out` after every call. Give what arrives to `feed(bytes, mut out, mut plain)` until it answers `Done`. `plain` then has the bytes that came early and belong to the next layer. **When a layer of a proxy fails, close the connection. Never fall back to a direct one.**

Encryption has one more step for an incoming connection. `feed` answers `Torrent(name)`: look the name up with `Skeys.find` and give the hash to `found`, or close with `Mse.unknown()`. At the end `finish()` gives a `Cipher` when the connection goes on in RC4, and `None` when it goes on in the clear.

- `Opening.plan(policy, supports, sealed)` says how to open a connection. Keep `supports` for each peer: a peer that closes an encrypted handshake is tried in the clear at once, and the other way round the next time, as in libtorrent.
- `admit(policy, encrypted)` says whether an incoming connection may go on.
- `sendfile` cannot be used on an RC4 connection. It can on one that goes on in the clear, and on one through a proxy.

## Layers a session has one of

`Relay` keeps UDP open through a SOCKS 5 proxy and `Bridge` keeps an I2P session open. Both give `Step`s to do, and take `resolved`, `connected`, `received`, `failed` and `tick`. Both try again by themselves; `next_deadline` says when.

**Relay.** One for each UDP socket.
- Bind its TCP connection to the same local address, and set keep-alive to 30 seconds idle and 1 second between probes.
- Hand `resolved` only addresses that this interface can reach.
- `UdpRoute.out` and `UdpRoute.into` say for each packet whether it goes directly, through the relay, or nowhere. `wrap_udp` and `unwrap_udp` write and read the header.
- `accepts_directly(settings)` is false when peers are proxied. Then open no TCP listener, and tell trackers no port of ours.

**Bridge.** One for each session, when `i2p_hostname` is set.
- `session/i2p.blood` runs it, and `lane/i2p.blood` each connection. Lane 0 keeps one `Sam.accept` open, starts the next when a peer arrives on it, and waits before it asks again after a refusal.
- Names shorter than 516 characters go through `look_up` first. Longer ones are destinations and can be connected to.
- Only torrents with the flag `i2p_torrent`, a tracker on I2P or `allow_i2p_mixed` have peers there. Those with the flag have no others unless `allow_i2p_mixed` is on.
- Trackers hear of a new destination at once, then at most once a minute.
- Peers on I2P have no address, so nothing bans, filters or counts them by one.
- libtorrent gives everything over I2P four times as long.

## Limits

| | |
|---|---|
| Padding in an encrypted handshake | 512 bytes, as in libtorrent |
| Bytes that wait while a torrent is looked up | 4,096 |
| An answer to CONNECT | 65,536 bytes |
| A line from the SAM bridge | 8,192 bytes |
| I2P names waiting for an answer | 1,000 |

## Speed

Measured on 23 December 2026 on 4 virtual processors of an AMD EPYC, one thread, five runs of ours and libtorrent 2.1.2's in turn. Ours: `blood bench -k carrier`. libtorrent's: a small program that calls its `rc4_handler` and `dh_key_exchange`, release build. The machine was not idle, so these are ranges.

| | btorrent | libtorrent |
|---|---|---|
| RC4, 16 KiB blocks | 0.76 to 0.82 GB/s | 0.61 to 0.72 GB/s |
| Key pairs | 95,000 to 104,000 a second | 23,000 to 26,000 a second |
| Shared secrets | 27,000 to 30,000 a second | 23,000 to 27,000 a second |
| Whole handshakes, both ends | 8,800 to 11,000 a second | not measured |

Each byte of RC4 depends on the one before, so one direction of one connection cannot use a second processor and stays near 0.8 GB/s. This matters only for connections that choose RC4: with `prefer_rc4`, or to a peer that takes nothing else. All others are encrypted only while they shake hands.

## What it was checked against

| | |
|---|---|
| `carrier/check/run.sh <peer>` | libtorrent 2.1.2 in both directions, every pair of encryption levels, `prefer_rc4` on and off; SOCKS 4, SOCKS 5 and UDP ASSOCIATE through Dante; CONNECT through tinyproxy; passwords and refusals |
| `carrier/check/i2p.sh <peer>` | the I2P router i2pd and libtorrent: it announces to us over I2P, we connect to it, shake hands with RC4 and fetch a block |

`<peer>` is a small C++ program around libtorrent, which is not in this repository. The I2P router runs in a network namespace with only loopback and tunnels without hops, so real tunnels and the public I2P network are untested. `harness/check/i2p.py` runs whole sessions of both libraries over a made-up router, and `i2pd.py` over two real ones that know only each other, in both directions.

## Where it differs from libtorrent

[better.md](better.md) lists what btorrent does differently from libtorrent. Besides:

- A SOCKS relay may answer with a name or with no address, which means the proxy's own.
- Spaces and control characters in an I2P destination fail, so it cannot add a command.
- Each new try of the bridge uses a new session id.
- Encryption and I2P are always built in. `in_enc_policy` and `out_enc_policy` set to `Disabled` turn the first off, and an empty `i2p_hostname` the second.
