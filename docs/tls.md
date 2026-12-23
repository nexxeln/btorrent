# tls

TLS for HTTPS trackers and web seeds, for WebSocket trackers, and between the peers of SSL torrents. It does no IO and needs no effects: bytes go in, bytes and news come out. The parts of TLS that DTLS shares are here too; [rtc](rtc.md) uses them.

## Using it

A connection is a `Handshake` until it is done, then a `Conn`. The random `seed` must be 32 fresh bytes for each.

| To | Start with |
|---|---|
| reach a web server | `Handshake.web(host, seed, now)` |
| reach a peer of an SSL torrent | `Handshake.connect(club, own, sni, seed, now)`, where `sni` is the info hash in hex |
| let in a peer of an SSL torrent | `Handshake.accept(seed, now)` |

Call `step` with what arrived. Send what it writes after every call, also one that failed, because that tells the other side why. It answers:

- `More`: wait for more bytes.
- `Check`: call `check` with the trusted roots, and step again at once. `believe` takes any certificate instead. `unchecked_certificates` hands out what the server sent, to tell a person why it was refused.
- `offer`, before the first step, names the protocols a web server may choose from (ALPN).
- `Asked`: a peer names a torrent. Call `admit` with that torrent's `Club` and identity and step again, or `refuse` when there is no such SSL torrent.
- `Done`: the other side is proved. The `Conn` seals and opens.

`Conn.seal` turns bytes into records and `Conn.open` turns them back. `close` says goodbye. A connection that ends without one may have been cut short: `Conn.is_closed` tells. End every `Handshake` with `abort` and every `Conn` with `end`, which wipe the keys.

`http.Shields` wraps this for a table of connections to web servers. New code that talks to web servers should use `http.Fetches`.

Two things are slow and should happen once. Loading the system's roots reads every certificate the machine trusts, so share one `TrustStore`. A session does that with `http.Roots`: the first HTTPS connection has the list read in a task of its own (84 ms on a Mac), and waits for it once the server has shown its certificates. `Session.trust_roots` gives it a program's own list instead, which is shared and not copied; it may come at any time, also while the machine's is read. `Session.trusted_roots` shares the list that is in use, once there is one. A list that is missing or empty fails every HTTPS connection with `certificate verify failed` and the reason. Reading an RSA key takes about 0.1 s, so make one `Identity` for each torrent and `duplicate` it for each connection.

## SSL torrents in a session

A torrent is an SSL torrent when its metadata has a certificate or `AddTorrent.root_certificate` is set. The session then posts `torrent_need_cert`; answer with `Session.set_ssl_certificate`, because no peer lets us in without a certificate. Start from a magnet link with `root_certificate`, since the metadata only comes from peers that need TLS.

An `s` after a port in `listen_interfaces` opens it for these peers, over TCP and uTP: `0.0.0.0:6881,0.0.0.0:6882s`. `Session.ssl_listen_port` says which one it got. Plain ports turn SSL torrents away, SSL ports turn all others away, and neither side falls back to a connection without TLS.

`lane/veil.blood` lies between the socket and the peer protocol, `tls/badges.blood` says which torrents need what, and `session/ssl.blood` has the calls. Traffic is counted without what TLS adds, as in libtorrent.

HTTPS trackers and web seeds of an SSL torrent need a certificate signed by the torrent's own; no other is trusted, not even those the machine trusts. It has to name the host, not the torrent. A server that asks for a certificate gets the one from `set_ssl_certificate`. One with TLS 1.2 that does not bind its keys to the handshake (RFC 7627) is told that there is none. `Fetch.member_of` and `Shields.start_member` do this.

## What is checked

- A web server's certificate has to lead to a trusted root, be valid now and name the host. Only a program can turn this off, with `validate_https_trackers`, which counts for trackers, WebSocket trackers and web seeds, as in libtorrent. Then nobody knows who the server is.
- For an SSL torrent the only trusted root is the torrent's certificate, and its trackers and web seeds are always checked.
- An SSL torrent trusts only the certificate in the torrent. A peer has to show one signed by it that carries `*` or the torrent's name. Both sides check.
- TLS 1.3 and 1.2, with web servers and between peers. Nothing older, and only suites with a fresh key for each connection and authenticated encryption.
- Two sides that both have 1.3 can't be talked down to 1.2 unseen.
- Peers with TLS 1.2 have to bind the keys to the handshake (RFC 7627), which OpenSSL does since 1.1.0.

## Different from libtorrent

| What | libtorrent | btorrent |
|---|---|---|
| Where TLS comes from | OpenSSL, GnuTLS or wolfSSL, chosen when it is built | written in Blood, always there |
| Peers of SSL torrents that have only TLS 1.2 and can't check RSA signatures with PSS | let in | refused when our certificate has an RSA key, because Blood signs only with PSS |
| `num_ssl_peers` and the counters after it | off by one: SSL peers count as `num_ssl_socks5_peers`, those over uTP as `num_peers_half_open` | each counts what its name says |
| A key with a passphrase in `set_ssl_certificate_buffer` | asks for it on the terminal | refused as `bad decrypt` |
| A CA between the root and the server or peer whose basicConstraints isn't marked critical | accepted | refused by Blood's certificate code |
| A root that names its own issuer (authorityKeyIdentifier) without a key ID | accepted | refused by Blood's certificate code |
| A web server's certificate that has its host only as the common name | accepted | refused: the host has to be an alternative name (RFC 9525) |
| Suites without a fresh key, or with CBC | whatever the library allows | refused |

The build choices `gnutls`, `openssl-*` and `wolfssl-*` have no counterpart because there is no library to choose or find.

## Speed

One peer downloads a 1 GiB SSL torrent with 1 MiB pieces from another over loopback, both on the same machine: 4 virtual processors of an AMD EPYC (2 cores), files in memory, 4 lanes. Six runs each, in turns, on 23 December 2026:

| MB/s, median (lowest to highest) | btorrent | libtorrent 2.1.2 with OpenSSL 3.5.8 |
|---|---|---|
| SSL torrent | 807 (374 to 1023) | 197 (174 to 215) |
| the same data without TLS | 859 (514 to 1293) | 396 (293 to 525) |

The machine is shared, which is why the runs differ so much. Both ends and the piece hashes compete for the same four processors, so this says little about a single end.

Without sockets or files, on one processor of the same machine (`blood bench -k tls`, and `openssl speed -evp NAME -bytes 16384` of OpenSSL 3.0.13, both on 23 December 2026):

| | seal 1 MiB | seal it and open it again | OpenSSL's cipher alone |
|---|---|---|---|
| AES-128-GCM | 3,803 MB/s | 1,774 MB/s | 11,258 MB/s |
| AES-256-GCM | 2,967 MB/s | 1,509 MB/s | 9,292 MB/s |
| ChaCha20-Poly1305 | 2,180 MB/s | not measured | 3,706 MB/s |

Both ends of a handshake together take 0.47 ms with P-256 keys. An RSA key costs far more, about 4 ms for each signature.

## Checking it against OpenSSL

`tls/v12/recorded_tests.blood` plays connections that OpenSSL recorded, and `web_tests.blood` one where the server takes only TLS 1.2; both have to come out byte for byte. The errors carry OpenSSL's numbers and words. `http/check/run.sh` fetches from servers with good and bad certificates.

`tls/older_tests.blood` plays handshakes that libtorrent took when it was held to TLS 1.2, once calling and once called. With OpenSSL 3.0.13 every kind of key, suite and curve was tried in both roles.

SSL torrents were also run against libtorrent 2.1.2, over TCP and uTP and with either side as the seed: downloads, magnet links, missing certificates, a plain peer, and a member that asks for another torrent. Both sides reported the same errors. The one difference in what a peer sees is over uTP, where libtorrent can miss the reason we give for closing and reports a cut stream; it does the same with its own peers.
