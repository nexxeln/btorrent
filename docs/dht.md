# DHT

`btorrent.dht.Node` is one node of the BitTorrent DHT (BEPs 5, 32, 33, 42, 43, 44 and 51), on as many sockets as you give it. It opens no socket and reads no clock: packets and the time go in, packets and events come out. This page is for people who call it from the session.

## Using it

Keep one `Output`. After every call, send `out.packets`, handle `out.events`, then call `out.clear()`.

1. `Node.new(state, settings, random)` with the `State` from the last run and 32 random bytes. `State.empty()` for the first run.
2. `add_socket(number, local, external, now, out)` for each UDP socket. `external` is our address as the internet sees it, if known. Call `set_external` when that changes, since our id follows it.
3. `add_router` for each address that `dht_bootstrap_nodes` resolves to. This can happen after `start`: a lookup does not wait for the names.
4. `start`.
5. Give each datagram to `packet`. It answers false when the datagram is not for the DHT. Give a "port unreachable" to `unreachable`.
6. Call `tick` at `next_deadline`. Ask for the deadline again after every call.

| To do this | Call | It ends with |
| --- | --- | --- |
| Find peers | `get_peers` | `Peers` for each node that knows some, then `PeersDone` |
| Find peers and say that we are one | `announce` | the same |
| Fetch a value by its hash | `get_item` | `ImmutableItem`, empty when nobody has it |
| Fetch the newest value of a key | `get_signed` | `MutableItem`, the last one `authoritative` |
| Store a value | `put_item` | `Put` |
| Store a signed value | `put_signed` | `ItemWanted`. Answer with `write_item`, then `Put` comes |
| Ask a node which torrents it knows | `sample` | `Samples` |
| Send a query of your own | `request` | `Response`, empty when none came |

Each of these answers a number, and its events carry the same one.

- **Queries you answer yourself:** name them with `set_hooks`. They come as `Event.Query`. Answer with `respond`.
- **Your own store:** implement the trait `Storage` and make the node with `with_store`.
- **What the session reports:** `status` for lookups and buckets, `live_nodes`, `stored`, and `count`, which adds what changed since its last call to the session's counters.
- **Peers' `port` messages:** give the address to `add_node`.
- **Saving:** `state().write()`. It writes what libtorrent writes, and under two keys of our own the ids of the nodes. libtorrent skips those.

## In the session

`session/dht.blood` runs the node for `Session`. Calls only note what is wanted. `run_dht` does it, on each turn of the session's loop, and sends what the node wrote through lane 0, from the port that uTP uses.

- **When it runs:** while `enable_dht` is on and the session may contact the network. It starts once a UDP port is open and it knows someone to ask: a node from saved state or a bootstrap node. When no name in `dht_bootstrap_nodes` is found, it starts anyway and waits for others.
- **Turned off, or no way to the network:** everything it had begun ends at once and it looks up no name. It keeps the nodes it knew for the next start. `restart_dht` forgets them.
- **Who announces:** a torrent that runs, unless it is private, has `disable_dht`, is only for I2P, or `use_dht_as_fallback` is on and one of its trackers has answered. An SSL torrent announces the SSL port. While the session has none, it only looks for peers.
- **When:** torrents that start with fewer than 50 known peers go first, one every 4 seconds at most. After that they take turns, so that each announces once in `dht_announce_interval`.
- **The port:** `announce_port`, or the port of the socket when that is 0. With incoming uTP on, nodes are then asked to use the port the packet came from.
- **Nodes from elsewhere:** peers and their `port` messages, torrent files, resume data and `add_dht_node`. At most 200 wait until the DHT runs.
- **Behind a proxy:** packets go through the relay of a SOCKS5 proxy, or nowhere. With `proxy_hostnames` no name is looked up here. The session pings a node by its name through the relay, and takes the address that answers: four pings, three seconds apart, then again after five minutes. Bootstrap nodes are pinged only when no other node is known.
- **Saved state:** `Config.state` gives the nodes, the IP filter and what extensions saved, and `save_state` writes them. Settings in the state are not used, since `Config.settings` is given beside it.
- **Tests:** a session with default settings looks up `dht.libtorrent.org`, so turn `enable_dht` off in tests that are not about the DHT. `check.sh` runs the tests through `offline.sh`, which has no network but loopback and fails when a test looks up a public name.

| Call | Alert |
| --- | --- |
| `dht_get_peers`, `dht_announce` | `DhtGetPeersReply` for each node that knows some |
| `dht_get_item`, `dht_get_signed_item` | `DhtImmutableItem`, `DhtMutableItem` |
| `dht_put_item`, `dht_put_signed_item`, `dht_put_item_signed_with`, `dht_put_presigned_item` | `DhtPut` |
| `dht_sample_infohashes` | `DhtSampleInfohashes` |
| `dht_direct_request` | `DhtDirectResponse` |
| `dht_live_nodes`, `post_dht_stats` | `DhtLiveNodes`, `DhtStats` for each of our nodes |

A program can answer queries of other nodes itself, built-in ones as well. `add_dht_query` names them, `wait_alerts` returns when one is there, `take_dht_queries` hands them over and `answer_dht_query` answers.

A program can also keep what the DHT stores for others itself, in any type with `btorrent.dht.Storage`. With `Config.own_dht_store`, or `set_own_dht_store` before the DHT starts, queries that need the store wait for the program:

```
for a in s.wait_alerts(timeout)? { ... }
s.serve_dht_store(mut store)
```

The node still checks queries, makes tokens and picks the nodes for an answer. The 41 recordings below play the same with a store kept this way. The session does not hold the store or its functions, because Blood 0.0.19 refuses correct code when `Session` has a field that is a function.

## The same as libtorrent

`replay_tests.blood` proves it. `traces/` holds 41 recordings of a real libtorrent 2.1.2 node: what it was given, each packet it sent, what it told its session and its counters. btorrent has to do the same. For each of 21 settings there is a recording that btorrent no longer matches when the setting is left out.

Left out of the comparison: tokens, transaction numbers, the version string, random targets, and the order of lists of nodes. libtorrent finds the closest nodes without sorting them. The moment the bootstrap is reported as over may come sooner, as the next section says.

Whole sessions were compared as well. A libtorrent session and one of btorrent went through the same 16 scenarios, each beside a DHT node and tracker that write down what they are asked: one torrent and several, a seed, an SSL torrent, a set port, no uTP, private and paused torrents, `disable_dht`, the fallback, the DHT turned on and off, no bootstrap node, one whose name nobody finds, each packet in the log, each call, and a node and a peer that ask us, one query of which the program answers. Requests, their fields and the alerts were the same, but for the order of what happens at the same moment and for the last three rows but one in the next section. `btorrent.dht_check.main session <scenario> <port> <seconds>` is our side of it; the rest is not included.

libtorrent's own tests are ported too, with its simulations. `fuzz_tests.blood` sends broken packets and broken state to a node.

## Different from libtorrent

| What | libtorrent | btorrent |
| --- | --- | --- |
| Nodes that don't answer (`dht_silent_delay`) | the lookup ends when each has failed, after up to 15 s. An announce or a put waits for that | after 1 s a silent node no longer holds the lookup open. An answer that comes later still counts for the table |
| The bootstrap (`dht_silent_delay`) | over when each node it asked has answered or failed, after up to 15 s. Then it greets the nodes it did not ask | reported as over when only nodes silent for 1 s are left, so that lookups can go on. It asks and greets the same nodes as libtorrent, at the same times |
| Saved nodes (`dht_quick_start`) | addresses only, so each has to be asked for its id first | addresses and ids, so the first lookup starts at the closest ones |
| A lookup while the table is nearly empty (`dht_quick_start`) | uses the nodes there are | also asks the routers, and takes in what the bootstrap finds |
| A torrent added before the DHT runs (`dht_quick_start`) | announces when its turn in the interval comes, up to 15 minutes later | announces as soon as the DHT runs |
| Torrents added together | the first ones may announce at once, the others every 4 s | one every 4 s from the start |
| A bootstrap name nobody finds | looked up and reported twice | once |
| `DhtBucket.last_active` | never filled in | when a node of the bucket last answered or was last looked after |

The settings in brackets bring libtorrent's way back: `dht_silent_delay` = 0 and `dht_quick_start` = false. With both, all 41 recordings play to the moment, the end of the bootstrap included. `Settings.like_libtorrent()` sets them.

The limits on what we send are the same, and so is the number of requests. These are means over runs in the swarm below:

| Requests sent | Runs | btorrent | libtorrent |
| --- | --- | --- | --- |
| First 4 s, first start | 40 | 55 | 55 |
| First 25 s, first start | 30 | 113 | 118 |
| First 4 s, with saved state | 200 | 61 | 59 |
| First 25 s, with saved state | 30 | 134 | 140 |

Asking one more node before a slow one has been silent for a second was tried. It cost more requests and found peers no sooner.

Neither of the two reads `dht_max_torrent_search_reply`.

## Speed and memory

Measured on 4 vCPUs of an AMD EPYC with Linux 6.1, release builds. The programs for libtorrent's side, and the swarm of its nodes, are not included.

### One node, no network

btorrent's side is `check load <what> <n>`, built from `btorrent.dht_check.main`. Both get the same packets from the same addresses. Times are of one run of 400,000 queries or 5,000 lookups. Memory was the same within 2% in three runs, except for the smallest store, where libtorrent took 50 to 65 bytes.

| | btorrent | libtorrent |
| --- | --- | --- |
| Answer `ping` | 1.1 µs | 3.6 µs |
| Answer `find_node` | 2.7 µs | 7.9 µs |
| Answer `get_peers` with 100 peers stored | 5.4 µs | 19.4 µs |
| Answer `get` | 2.8 µs | 9.5 µs |
| A lookup that asks 11 nodes | 77 µs | 167 µs |
| Memory of a node with 136 others in its table | 17.6 KB | 22.7 KB |
| Take an announce, 2,000 torrents with 100 peers each | 13 µs | 32 µs |
| Memory for each of those peers | 18 bytes | 54 bytes |
| The same with 500 peers each | 13 bytes | 42 bytes |

### In a swarm

1,000 real libtorrent nodes ran on loopback with a median round trip of 100 ms and 2% loss. A quarter of the nodes were dead. A btorrent and a libtorrent node looked up the same torrents.

| Median | Runs | btorrent | libtorrent |
| --- | --- | --- | --- |
| First peers, first start | 40 | 120 ms | 121 ms |
| First peers, with saved state | 200 | 127 ms | 137 ms |
| Bootstrap over, with saved state | 30 | 1.3 s | 15.4 s |
| Value stored, first start | 12 | 1.5 s | 15.9 s |

- On a first start the two are level: the first answer has to come from a router, then from a node close to the torrent.
- With saved state, how much is gained depends on which nodes were saved. The 200 runs start from ten states of each client. btorrent was sooner in 128 of them. With one of its states alone, whose saved nodes were poor, it was slower: 162 ms against 137 ms over 100 runs.
- The last row counts from the call to its end. libtorrent's call came 2 s after the start, btorrent's right at the start. An announce waits for the same kind of lookup.
- How much slower libtorrent is there depends on how many nodes are dead.

## Checking against live nodes

The two were made to use each other: each finds the peer the other announced, fetches values and signed values the other stored, and starts from state the other saved.

The same over IPv6, among 1,000 IPv6 nodes in a network of their own. All nine checks passed.

A whole session, `dht_check.main live`, ran on both families among 400 libtorrent nodes on each. Nodes of each family found the torrent it announced, at its address of that family, and it found the peers announced on both.

## What a recording says

The program that plays these scripts to a real libtorrent node is not included. Lines that start with `> ` are what the node did. The rest are commands:

| Command | Does |
| --- | --- |
| `node <own address> <id> [setting=value ...]` | a new node |
| `start` | starts it |
| `in <address> <message>`, `flood <n> <address> <message>` | gives it a packet once, or n times. `{token}` is the last token that address got |
| `answer <address> <values>`, `refuse <address>`, `lost <address>` | the address answers the last request it got, answers with an error, or cannot be reached |
| `wait <ms>` | time passes |
| `greet <address>`, `router <address>`, `filter <address>` | `add_node`, `add_router`, and an address the IP filter blocks |
| `look`, `announce`, `get`, `put`, `signed`, `sign`, `sample`, `direct` | the calls above |
| `count`, `table`, `status`, `live` | prints counters, bucket sizes, lookups, and live nodes |

Bytes outside printable ASCII are written `\xx`.
