# policy

Decisions about peers and torrents: which addresses are allowed, who to connect to, who to unchoke, how limited bandwidth is shared, and which torrents run. Nothing here does IO or reads a clock. Every call takes `now` in nanoseconds, and `next_deadline` says when to call again. [The calls](#the-calls) lists them.

## How it works

- **`filter.blood`** keeps the places where flags change, sorted, and finds an address by binary search. Neighbouring ranges always differ, so an exported filter has the fewest ranges. `add_rules` loads a whole blocklist and sorts it first when every rule has the same flags.
- **`bandwidth.blood`** is libtorrent's limiter. Every class with a limit is a channel, each channel splits what it may send by priority, and a peer gets the least of its shares. A peer under no limit is never metered.
- **`classes.blood`** has libtorrent's peer classes: 0 for everyone who is not local, 1 for TCP, 2 for local networks.
- **`peers.blood`** keeps a 12-byte record for each known peer and a 4-byte place in the search order. IPv6 addresses, I2P names, transfer history and connections are stored beside the records, only for the peers that have them. `Known` is a handle with a generation, so it stops matching once its peer is erased.
- **`choke.blood`** gives each peer one number to sort by and keeps the best in a heap, instead of sorting all peers.
- **`connect.blood`** spreads connection attempts evenly over a second, up to `connection_speed`, instead of making them in a burst each second. It also picks which connections to close when there are too many, and `admit` decides about a peer that connects to a full torrent.
- **`queue.blood`** keeps the order of torrents and decides which ones run and announce.

## Rules for the caller

- Call `PeerList.closed` when deciding to close a connection, not when the lane is done with it.
- On `Arrival.Refuse` with `also`, close both connections and report `also` with `closed(failed: true)`. On `Keep` with `replaces`, close the old connection as `DuplicatePeerId` and add its totals to the new one.
- When `choke` returns true, count `down` and `up` from 0 again. When a verdict makes a peer optimistic, call `PeerList.set_optimistic`.
- After `Dialer.missed`, call `want` again once the peer list's deadline has passed or it learns of a peer.
- With `rate_limit_ip_overhead` on, call `PeerClasses.overhead` for each peer once a second.

## In the session

- `session/peers.blood` has the peer list and the dialer, `session/limits.blood` the limits and peer classes.
- The session's own limits are for class 0, so they don't count for peers on a local network, loopback included. A torrent's limits count for all of its peers. To limit local peers too, put their addresses in class 0 with `Session.set_peer_class_filter`.
- `session/filter.blood` has the IP and port filters. Trackers, peers and the DHT share the same rules. A blocked peer is neither called nor let in, `PeerBlocked` tells of it, and a new filter closes the connections it blocks. An IPv4 address written as IPv6 counts as IPv4. A peer that asks for a hash our own DHT node made up for its searches is banned: it can only know the hash from watching DHT traffic. `IpBan` tells of it.
- `session/choke.blood` gives out the upload slots. Peers in a class with `ignore_unchoke_slots`, such as local ones, take none.
- `session/line.blood` starts and stops auto-managed torrents. It looks at them every `auto_manage_interval`, and soon after a torrent is added, removed, moved, finished or changes how busy it is. With thousands of torrents, the looks are further apart. `pause`, `resume` and an error take a torrent out of the queue's hands.

## Differences from libtorrent

- **More attempts for a torrent in need.** libtorrent tries 30 peers at once (`torrent_connect_boost`) and then 30 a second. When most of them never answer, a stream waits for that. btorrent tries twice as many again after `connect_race_delay` (250 ms), and doubles that every 250 ms. It stops once 10 peers answered or half of `connections_limit` is in use. Only torrents without metadata, or with a deadline on a piece, do this. 0 turns it off and leaves libtorrent's pace. Until the first 5 MiB from a magnet on the network `goal`, in seconds, two rounds of 14 runs each:

  | Peers the tracker names | Of them alive | With the race | Without | libtorrent 2.1.2, TCP only |
  |---|---|---|---|---|
  | 40 | 10 | 1.59, 1.58 | 1.62, 1.54 | 2.41, 2.18 |
  | 100 | 10 | 1.58, 1.67 | 1.95, 2.02 | 2.74, 2.42 |
  | 200 | 10 | 1.80, 1.95 | 1.83, 1.85 | 3.88, 4.45 |

  With 190 dead peers the race stops at 100 connections, half of the default limit, and gains nothing. 200 attempts at once took 1.47 s there, but would leave no connection for other torrents until the dead ones time out.
- A search for the next peers looks at up to 4,096 of them. libtorrent looks at 300.
- A peer under a limit gets bytes as soon as its share is worth a block, 16 KiB. libtorrent waits until it can give everything the peer asked for, or for 20 ticks. The replays run by libtorrent's rule, through `Bandwidth.worth`.
- The session shares bytes out every `rate_limit_interval` (100 ms), not every `tick_interval` (500 ms). 0 shares them out with the ticks, as libtorrent does. 4.5 MB under a limit of 4 MB/s takes 1.2 to 1.3 s, where 1.13 s would be exact without packet headers.
- A peer that connects while the torrent's files are still being checked waits until that is done. libtorrent turns it away, and it would come back after `min_reconnect_time`, a minute.
- When a peer with an upload slot leaves, the peer that has waited longest gets the slot at once. libtorrent leaves the slot empty until its next round.
- Uploads for each torrent are counted from the new round. A better peer can take a slot at once in a torrent that is at its upload limit, where libtorrent makes it wait for the next round.
- libtorrent 2.1.2 miscounts its connect candidates when a peer of a finished torrent stops being a seed: `peer_list::set_seed` counts down but never up. This counts right.

## How it is checked

- libtorrent's own tests for the limiter, filters, classes, peer list and ranks are ported with their values.
- `replay_tests.blood` runs 10,137 recorded lines of random calls and expects the decisions libtorrent made: grants, bytes still waiting, who to connect to, how many candidates are left, who gets a slot, and class values. A test for each of nine settings shows that its replay fails when that setting keeps its default.
- The recordings come from libtorrent 2.1.2's own `bandwidth_manager`, `peer_list`, `peer_class_pool`, `peer_class_type_filter` and `choker.cpp`. The choker is compiled against a small stand-in for `peer_connection`. The split between regular and optimistic slots is written out in the recorder, because in libtorrent it is part of the session.
- The recorder avoids two things that cannot be replayed. libtorrent picks at random between equally bad peers to drop, so the recorder makes one of them worse first. It also makes libtorrent count again after the `set_seed` mistake.
- The filters, limiter, peer list, choker, queue and dialer have random tests that were run with 20,000 seeds. The limiter's use limits and sizes up to the largest integers, and the peer list's include I2P names.

The recorder is not included.

## Speed and memory

23 December 2026, on a shared virtual machine (AMD EPYC, 4 processors), against libtorrent 2.1.2 built with `-O3 -march=x86-64-v3`. Times are medians.

| | btorrent | libtorrent | |
|---|---|---|---|
| Choke round, 1,000 peers, downloading | 12.7 µs | 56.0 µs | 4.4x faster |
| Choke round, 1,000 peers, seeding | 13.6 µs | 73.2 µs | 5.4x faster |
| Choke round, 1,000 peers, 200 slots | 21.3 µs | 52.1 µs | 2.4x faster |
| Learning of 3,000 peers | 0.50 ms | 1.15 ms | 2.3x faster |
| Finding the next peers, one search | 44 µs for 3,000 peers | 10 µs for 300 | slower for each search, 2.4x faster for each peer |
| Loading a blocklist of 200,000 ranges | 58 ms | 280 ms | 4.8x faster |
| One blocklist lookup | 0.12 µs | 0.84 µs | 6.9x faster |
| Memory for each IPv4 peer, 3,000 in a list | 20.1 bytes | 48.6 bytes | 0.41x |
| Memory for each IPv6 peer, 3,000 in a list | 36.3 bytes | 55.3 bytes | 0.66x |

- The choke rows are the middle of three runs of each side in turn. The others are single runs. Repeated runs differed by up to 1.8x for choking, and one search took between 26 and 77 µs.
- Before a choke round the session fills in the list of peers, which takes another 2 to 3 µs here. libtorrent's time includes gathering its peers. With that counted, a round is 3.7x, 4.5x and 2.2x faster.
- Memory misses the goal of 0.25x. btorrent's figure is the growth of the process over 200 lists, and libtorrent's is what its allocator reports for one list. In one list of a million peers btorrent uses 28.8 bytes for IPv4 and 45.8 for IPv6.

`blood bench -k bench_policy --samples 40` gives btorrent's times. The programs for its memory and for libtorrent are not included.

## The calls

- `btorrent.policy.PeerList`: `add(mut l, address, source, hints, rules, mut erased) -> Option<Added>`, `next(mut l, rules, now, mut erased) -> Option<Known>`, `linked`, `arrived(mut l, link, rules, now, mut erased) -> Arrival`, `closed`, `failed`, `ban`. `Known` is a 4-byte handle that stops matching once its peer is erased, and `erased` lists the handles to drop. `Arrival` says which connections to close and why.
- `btorrent.policy.choke(mut c: Choker, peers, torrents, settings, now, mut out)`. The caller fills in `peers`, one flat record each, and `out` gets only the peers whose state changes.
- `btorrent.policy.Bandwidth`, one for each direction: `ask` grants at once or queues, `tick(mut b, now, mut out)` gives grants of bytes, and `limits(b, channels)` says whether a peer needs metering at all.
- `btorrent.policy.PeerClasses` holds both limiters: `for_peer` gives a new peer its classes, `metered` says whether it needs metering, and `ask_up` and `ask_down` ask for bytes. `overhead` charges packet headers, counted by `ip_overhead`.
- `btorrent.policy.Dialer`: `want` and `rest` say which torrents want peers, `next(mut d, s, connections, now) -> Option<TorrentId>` names the one that may connect now, and `boost` is for the first tracker answer. `Turnover` and `worst_peers` pick connections to close when full, and `admit(peers, rank, most, limit) -> Entry` decides about a peer that connects to a full torrent, with ranks from `Ourselves.rank`.
- `btorrent.policy.Queue`: places in line, and `manage(q, torrents, s, mut out)` says which torrents run and announce. `Idle`, `seed_rank` and `Clocks` keep what it needs.
- `btorrent.policy.IpFilter`, `PortFilter`. `IpFilter.add_rules` loads a blocklist.
