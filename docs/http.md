# HTTP

`http/` holds everything btorrent says over HTTP/1.1: addresses, a client for trackers and routers, gzip, and web seeds. This page is for people who call it from the session, the lanes, `tracker/` or `nat/`.

Nothing here opens a socket or reads a clock. A caller passes in the time and the bytes that arrived, and gets back what to do next.

## Fetching an address

`Client.start(request, now, mut steps)` begins a fetch. Carry out every `Step` in order:

| Step | Do this | Then call |
| --- | --- | --- |
| `Resolve(host)` | look the name up, through `Names` | `resolved` |
| `Connect(dial)` | drop the old connection and open this one | `connected`, or `failed` |
| `Send(bytes)` | send them | `feed` with each read, `closed` at the end |
| `Close` | drop the connection | nothing |
| `Done(response)` | the fetch is over | nothing |

Call `tick` when `next_deadline` passes.

- Once you have dropped a connection, throw away what still comes from it. The client cannot tell it from the new one.
- `Dial.address` may be an address you have to refuse, because of the IP filter for example. Call `failed` with the reason. This also covers hosts written as a number, which never get a `Resolve`.
- `Dial.tls` asks for TLS to `Dial.host`. `Dial.tunnel` asks for SOCKS, or for `CONNECT` through an HTTP proxy.
- `Response.failure()` is `None` when the body is whole. A body without a size ends when the server closes, and only `Response.fault` mentions that.

## Fetching on real sockets

`Fetches` carries out those steps for you on a poller you own. Nothing in it waits. Every call that can lead to a result takes `mut out`, a list of `Fetched`.

- `start` takes a `Fetch`: a whole `Request`, the `Way` to leave this machine, and an id. It ends in one `Done` or `Refused`, now or later.
- `carry` does one `Step` for a caller with a `Client` of its own, such as `nat.Upnp`. What happens comes back as `Heard`, whose cases are named after the `Client` methods to call. Call `cancel` after the client's `Done`.
- `ready` takes the poll events for which `is_fetch(token)` holds. `tick` gives up what took too long; `next_deadline` says when to call it.
- `screen` gets each address before a connection is made to it, and returns those that may be used. Put the IP filter there. When it leaves none, a fetch from `start` ends in `Refused`, and `screen` is where to note why.
- `LookUp(host)` asks for a name. Give it to `Asks.ask`, start a task with `Asks.serve` when that says so, and give what `Asks.found` has to `Fetches.found`. The tasks end once no name waits, and there are four at most. All fetches share one cache.
- End it with `close`, which wipes TLS keys.

A fetch leaves only the way it was told to. If it can't reach the proxy, bind to the address or stay on the interface in `Way`, it fails and never connects directly. `carry` has no proxy, so a step that asks for one fails.

With `proxy_hostnames`, only the proxy's own name is looked up here. SOCKS 4 can't take a name, so with that setting on it reaches only hosts written as an address. libtorrent looks the name up itself there.

Certificates are always checked, against the `roots` given to `new`. With `sharing` the list may still have to be read: `asks_roots` says when, and `trusted` lets the connections that waited go on. An answer without a length counts as cut short when a TLS connection ends without a goodbye.

`Fetches` sets no limit on how many run at once. The tracker manager keeps `max_concurrent_http_announces`.

`http/check/run.sh` tries all this against real TLS servers.

## Where names are looked up

The system looks host names up, unless `dns_servers` is set. That setting is for programs that keep to one interface, such as a VPN's: the system asks over any way it likes and can't be told otherwise.

**With `dns_servers`** the session asks those servers itself, for every name: trackers, web seeds, DHT nodes, the STUN server, and the proxy's and the I2P bridge's own names.

- **Never the system.** When no server answers, the lookup fails and says so. Then `/etc/hosts` and names that only the system knows don't count either. `localhost` is always this machine.
- **The value** is a list like `10.64.0.1,[fd00::1]:5353`. Port 53 is the default. `apply` and `start` refuse anything that is no address.
- **The way out** is `outgoing_interfaces`, as for every other connection. When it can't be taken, nobody is asked. Only a server on this machine, such as `127.0.0.53`, is asked without it, and that one then asks others its own way.
- **A proxy goes first.** With `proxy_hostnames` on, names still go to the proxy, and these servers are asked only for the proxy's own name.
- **While the session changes its way out** nobody is asked. A lookup that was under way begins again with the new settings. One that the system had begun can't be stopped.
- **Each question** has a random number and a socket of its own, and only an answer from the server asked that repeats the question counts. An answer that was cut off is asked for again over TCP.
- **Time:** the next server is asked too after a second, or at once when one refuses. After 10 seconds the lookup fails. IPv4 and IPv6 addresses are asked for together, and once one kind is here the other has 300 ms.

The questions go out unencrypted, as the system's usually do, and signatures (DNSSEC) aren't checked. `http/dns.blood` writes and reads the messages, and `http/resolver.blood` asks.

`session/check/vpn.sh` watches all traffic of a session with `dns_servers` while the server answers, is silent and is gone, and while the interface goes away and comes back.

## Web seeds

Two parts share the work. `WebSeeds` belongs to the session: it knows a torrent's servers, when to connect to each, which files each has, and where they redirect. `WebSeed` belongs to a lane: it is one connection.

The session calls `WebSeeds.connect` once a second while the torrent downloads. It answers with a list of `SeedStep`s. For `Connect`, the lane opens the connection and makes a `WebSeed` from the `SeedSource`.

The lane gives a `WebSeed` leases with `request` and reads blocks with `next`, in the same way as `wire.Reader`:

- `Payload` names a part of the buffer you passed in, and where it goes in the piece. Nothing is copied.
- `Zeros` stands for bytes in a pad file. No server has those.
- `Kept` is the start of a block that an earlier connection left. `WebSeed.kept` has the bytes.
- `payload_left` and `took` let the lane read from the socket straight to where the bytes belong.

After a fault, close the connection and pass `WebSeed.report` to `WebSeeds.closed`. That is how the session learns of missing files, redirects and servers that ask to be left alone.

Never skip the hash check for a web seed's pieces. When only one server sent a piece that fails, call `WebSeeds.sent_bad_piece`.

## What the server's answer means

| Answer | What happens |
| --- | --- |
| An error status | The file counts as missing there. The server rests for `Retry-After`, or `urlseed_wait_retry`. |
| A redirect | The new place becomes a server of its own, for that file only. It is not saved in resume data. |
| No length, or a redirect to nowhere | The server is not used again in this session. |
| Another range than was asked for, or no HTTP | The connection closes and the server rests for `urlseed_wait_retry`. |
| Nothing for `urlseed_timeout`, a hang-up or a reset | The connection closes and opens again a second later. It opens at once when the server had said it would close. |

`WebSeeds.second` gives the way to a second connection for pieces with a deadline, and `leave_second` says when the next may open. How that one ends changes nothing else about the server. [picker.md](picker.md) says when the session uses it.

The start of a block survives a closed connection, and the next one asks for the rest. `session/slowseed_tests.blood` holds this to a run of libtorrent 2.1.2.

## Safety

- With `ssrf_mitigation`, a server on the local network never gets a query, and a server on the internet cannot redirect to the local network. For trackers, `Request.guard_loopback` lets only paths that start with `/announce` reach this machine. `0.0.0.0` and `::` count as this machine too, however they are written, because the address is looked at after the name was resolved.
- With `allow_idna` off, names in Punycode are refused, also after a redirect.
- Passwords do not follow a redirect to another scheme, host or port, and neither do `Authorization` and `Cookie`. Other headers you add to a web seed do.
- Nothing in an address or a header can add a line to a request.

## Differences from libtorrent

[better.md](better.md) lists what btorrent does differently from libtorrent.

## Speed

2 GiB of made-up bytes, 1 MiB pieces, from nginx 1.24 on the same machine (4 processors of an AMD EPYC, everything in memory). Each download was compared with the source.

Whole sessions with their default settings, called through both Python modules. MB/s, medians of 5 runs in turn, measured on 2026-12-23:

| | btorrent when only one lane worked for a connection | btorrent | libtorrent 2.1.2 |
| --- | --- | --- | --- |
| 1 server, one file | 793 | 1858 | 1699 |
| 1 server, 64 files | 759 | 1661 | 1650 |
| 1 server, one file, HTTPS | 636 | 826 | 775 |
| 3 servers, one file | 1809 | 1820 | 1586 |

The other lanes help with a web server as they do with a peer ([lane.md](lane.md), "Lanes that help"). With one server and one file the process took 30 MiB at its peak, 23 before, and libtorrent's 150. HTTPS runs were between 803 and 1196 for btorrent and between 728 and 1238 for libtorrent, so these two are about as fast as each other.

Single connections without a session, MB/s, median of 5 runs:

| | 1 server | 3 servers |
| --- | --- | --- |
| btorrent, `http/bench` | 590 | 1157 |
| libtorrent 2.1.2, default settings | 733 | 840 |
| libtorrent 2.1.2, tuned | 573 | 774 |
| libtorrent 2.1.2, tuned, 64 MiB requests | 748 | 758 |

`http/bench` is not a whole client: it receives, checks SHA-1 and writes with `WebSeed`, but has no session or picker. It does all three on one thread for each server, which is why it loses with one server. Single runs were up to 41% away from their median, so small differences mean nothing.

```
blood build btorrent.http.bench.main --release -o webseed
./webseed <torrent> <folder> write 16 http://127.0.0.1:8080/
```
