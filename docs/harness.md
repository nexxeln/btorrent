# The harness

`harness/` is a package of its own, so its programs may start processes and read arguments without the library asking for that. Build it with `blood build btorrent.harness.main -o .blood/harness`.

## A seed that is never the slow side

```
.blood/harness make <folder> <MiB> <files> <piece KiB> [tracker]
.blood/harness seed <folder>/data.torrent <folder>/data.wire <ip:port> [connections]
```

`make` writes made-up data, its v1 torrent, and `data.wire`: every block as the `piece` message that carries it. `seed` answers each run of requests with one `sendfile` from that file, so the sender copies nothing. Keep the folder in `/dev/shm`, so no disk is involved. The seed takes no encryption, has no limits or fairness, and prints `ready` once it listens.

Use it for every download measurement. libtorrent's own seeds are slower than its download, so with them a benchmark measures the seeds.

## What the machine could do

```
.blood/harness pull <torrent> <folder> <drop|hash|write> <tasks> <window MiB> <ip:port>...
.blood/harness processor <file> <hash|write> <tasks> <MiB each>
```

`pull` downloads with only the work the bytes need: receive, SHA-1, write. It has no picker and no session, so its speed is close to the most a real client could reach here. `processor` leaves the network out as well.

## The goal benchmarks

Three commands compare whole clients. Each runs the clients in turns, prints every run and then the middle one of each client, and compares it with the first client. In a client's command, `{torrent}`, `{folder}` and `{peers}` stand for the torrent, the target folder and one `peer=<ip:port>` for each seed. A client prints one line of JSON with `seconds`, from adding the torrent to the last byte written to its file, and `first_s`, to the first 5 MiB.

libtorrent's client is a small program on a release build of libtorrent 2.1.2, called `reference` in the commands below. It is not included.

Private memory is `RssAnon` and `RssShmem`, read every 5 ms. Resident memory adds the pages of mapped files.

### How the two clients differ

Both clients run with the same settings. `reference settings fetch 127.0.0.1:7000 tcp` and `harness settings fetch 127.0.0.1:7000` print all of them, sorted, so that `diff` shows what is left; `library` instead of `fetch` does the same for the memory benchmark. Everything is libtorrent's default except these, which both set:

| Setting | Value | Why |
|---|---|---|
| `allow_multiple_connections_per_ip` | on | the seeds on one machine share its address, and without this only one is used |
| `enable_dht`, `enable_lsd`, `enable_upnp`, `enable_natpmp` | off | the seeds are given, and nothing should reach the network |
| `enable_outgoing_utp`, `enable_incoming_utp` | off | libtorrent is faster over TCP |
| `out_enc_policy` | disabled | the seeds take plain connections |
| `unchoke_slots_limit`, `alert_queue_size` | 100, 200000 | |
| `alert_mask` | errors and status, and with one torrent trackers, connections and finished pieces | |

What stays different, on purpose:

- `user_agent` and `peer_fingerprint` name the client. `tracker_race_delay`, `utp_fallback_delay`, `quick_requests`, `deadline_race`, `urlseed_urgent_connection`, `ascii_names` and `follow_links` exist only in btorrent and keep their defaults.
- libtorrent gets the seeds with `connect_peer`, btorrent in the parameters of the torrent.
- For the first 5 MiB, libtorrent gets a deadline for each piece, 100 ms apart, and downloads the rest in order. btorrent has a call for a range, `want_range`, and picks the rest as usual.
- libtorrent says a torrent is finished before its last writes are done, so its client also waits for `cache_flushed_alert`.
- btorrent runs one lane for each processor. libtorrent has one network thread, one hashing thread and ten for the disk, and more did not make it faster.

Results from before 23 December 2026 with more than one seed are not comparable, because of three mistakes:

- btorrent's client left `allow_multiple_connections_per_ip` and other settings at their defaults, and downloaded from only one of the seeds on 127.0.0.1.
- All seeds sent the same peer id. libtorrent keeps one connection for each id, so it downloaded from one to three of four seeds.
- libtorrent connects to the peers it is given at its next tick, and ticks every 500 ms by default, so it did nothing for the first half second.

### Speed: `btorrent-throughput`

```
harness make /dev/shm/one 4096 1 1024
harness bench-speed /dev/shm/one /dev/shm 4 5 \
  -- reference fetch {torrent} {folder} 127.0.0.1:7000 0 {peers} tcp tick_interval=100 max_peer_recv_buffer_size=8388608 \
  -- harness fetch {torrent} {folder} 127.0.0.1:7000 0 0 0 0 {peers}
```

One 4 GiB file from 4 seeds that copy nothing, written to ordinary memory (`tmpfs`), and hashed again after every run. The value is btorrent's middle speed divided by libtorrent's, and the guard value is the same for private memory. The label also has the ratio with 1 seed. libtorrent runs over TCP because uTP on the same machine is far slower for it. Its settings are the fastest of 40 sets, tried in turns on Linux 6.18 with 16 processors and 4 seeds, 5 or 7 runs each. With `tick_interval=100` it connects at once instead of after half a second. The rest change little or make it slower. Its one hashing thread is probably the limit: a processor hashes 2.1 GB/s here, and more hashing threads made it slower. The middle speeds, with `tick_interval=100` in all:

| Setting | GB/s |
|---|---|
| `max_peer_recv_buffer_size` 8 MiB, **used in the goal** | 1.84, 1.85 |
| defaults | 1.81, 1.82 |
| `aio_threads` 1, 4, 16, 32 (default 10) | 1.83, 1.80, 1.75, 1.84 |
| `max_out_request_queue` 250, 1000, 2000, 5000 (default 500) | 1.85, 1.64, 1.67, 1.43 |
| `request_queue_time` 10 | 1.81 |
| `max_queued_disk_bytes` 2, 4, 16, 64, 512 MiB (default 100 MiB) | 1.42, 1.45, 1.52, 1.70, 1.75 |
| `hashing_threads` 0, 2, 4, 8 (default 1) | 0.91, 1.45, 1.45, 1.44 |
| `hashing_threads` 2 with `aio_threads` 1, 2 or 4 | 1.46 to 1.47 |
| `recv_socket_buffer_size` 128 KiB, 256 KiB, 1 MiB, 4 MiB (default: the system decides) | 1.33, 1.40, 1.41, 1.40 |
| disk with `pread` (the default), `mmap`, `posix` | 1.80, 1.15, 0.70 |
| `file_pool_size` 500 | 1.71 |
| the reference client's `tuned`, many of these together | 1.28 |

One file in ordinary memory is a limit of its own. On Linux 6.1, `harness pull`, which only receives, hashes and writes, reached 1.7 GB/s there and 5.9 GB/s with 64 files. The limit is the file system. Linux lets one writer at a time into a file, and here it also has to find and clear a page for every 4 KiB. With no network and no hashing, `harness processor` wrote one new file at 2.3 GB/s with 1 task and 1.8 GB/s with 8, and most of the 8 were waiting inside `generic_file_write_iter`, where that lock is taken. More tasks cannot help. Bigger pages do: `pull` reached 4.6 GB/s with one file on `tmpfs` mounted with `huge=always`.

The machine matters as much as the client. The goal is measured on Linux 6.18 with 16 processors (AMD EPYC 9xx4, one thread for each core). Middle speeds with 4 seeds, 23 December 2026, and 24 December for 49c044d:

| | btorrent | libtorrent | |
|---|---|---|---|
| Linux 6.18, one file (the goal), 49c044d | 2.89 GB/s (2.79 to 3.26) | 1.46 GB/s (0.61 to 1.79) | 1.98x |
| Linux 6.18, one file from 1 seed, 49c044d | 2.67 GB/s (2.52 to 2.95) | 1.42 GB/s (1.29 to 1.64) | 1.88x |
| Linux 6.18, one file (the goal), c22d2e0 | 3.20 GB/s | 1.45 GB/s | 2.20x |
| Linux 6.18, one file from 1 seed, c22d2e0 | 2.76 GB/s | 1.33 GB/s | 2.08x |
| Linux 6.18, one file (the goal), 6f6d3f4 | 2.89 GB/s | 1.44 GB/s | 2.00x |
| Linux 6.18, 64 files, 6f6d3f4 | 9.24 GB/s | 1.43 GB/s | 6.48x |
| Linux 6.18, one file from 1 seed, 6f6d3f4 | 2.96 GB/s | 1.38 GB/s | 2.14x |
| Linux 6.18, one file (the goal), e39ec15 | 3.23 GB/s | 1.79 GB/s | 1.80x |
| Linux 6.18, 64 files, e39ec15 | 7.64 GB/s | 1.82 GB/s | 4.20x |
| Linux 6.18, one file from 1 seed, e39ec15 | 1.96 GB/s | 1.46 GB/s | 1.35x |
| Linux 6.1, one file, 0f780da | 1.52 GB/s | 1.35 GB/s | 1.13x |
| Linux 6.1, one file, just before 2b47f4b, `tick_interval=100` | 1.44 GB/s | 1.51 GB/s | 0.95x |

On 24 December the machine was slower than the day before. c22d2e0 and 49c044d took turns there with 4 seeds, 21 runs each, and both were as fast: 2.92 and 2.91 GB/s.

The same machine was slower for the runs of 6f6d3f4 than for those of e39ec15 five hours before, and libtorrent lost the most. Only runs in turns can be compared, so never put a speed from one row beside a speed from another. Older seeds, the older reference client and memory made contiguous again changed nothing. Nine other sets of settings gave libtorrent 1.06 to 1.44 GB/s then, so none was better than the ones above.

On Linux 6.1.158, on a virtual machine with two threads for each core that lost processor time to others, everything that goes through the kernel takes two to three times as long, and work inside a program is only a little slower. That machine writes one new file at 2.5 GB/s, this one at 4.4 GB/s. btorrent is close to that limit there, and libtorrent is not. The newer lanes (eebe5d3) were never measured on it.

### Memory: `btorrent-memory`

```
harness make /dev/shm/lib 256 1 256 "" 1000
harness bench-memory /dev/shm/lib /dev/shm 1000 10 5 \
  -- reference library {torrent} {folder} 127.0.0.1:7000 1000 {peers} tcp \
  -- harness library {torrent} {folder} 127.0.0.1:7000 1000 0 {peers}
```

A session with 1,000 torrents of 256 MiB and 1,024 pieces each. Ten download, each from a seed of its own, and the others run without peers. The value is the ratio of private memory at its highest. The label has the ratio with mapped files. `small` after `tcp` gives libtorrent its own preset for little memory, which takes far longer.

| Runs in turns on Linux 6.18 | btorrent | libtorrent | | with mapped files |
|---|---|---|---|---|
| 49c044d, 22 runs | 50.3 MiB (44.5 to 53.5) | 93.3 MiB (49.0 to 202.2) | 0.54x | 0.55x |
| c22d2e0, 22 runs | 50.1 MiB (44.6 to 53.2) | 110.0 MiB (70.3 to 159.1) | 0.46x | 0.47x |
| 6f6d3f4, 11 runs | 47.1 MiB (47.0 to 47.3) | 123.6 MiB (78.6 to 184.1) | 0.38x | 0.40x |
| 8fca742, 11 runs | 68.5 MiB | 144.1 MiB | 0.48x | 0.49x |

libtorrent's highest value depends on how many blocks wait for its disk threads, so it varies by a factor of two from run to run. btorrent's has had short peaks of 3 to 8 MiB more since 6f6d3f4. The cause is not known yet.

Where btorrent's memory was on 23 December 2026, by `heaptrack`, which also counts memory that was reserved and never touched:

| | MB |
|---|---|
| Piece hashes, 20 bytes for each of 1,024,000 pieces | 20.6 |
| Receive buffers of 512 KiB: one for each of 16 lanes, and 8 spare | 12.6 |
| Records of torrents and their pickers | 3.6 |
| Stacks and rings of 36 tasks | 2.7 |
| Buffers for reading pieces back | 1.0 |
| Records of open files | 1.0 |

The hashes stay in memory, since every piece is checked against them. Receive buffers of half the size save about 5 MiB, but were up to 8% slower.

### Start: `btorrent-start-time`

```
harness make /dev/shm/start 512 1 1024
sudo harness bench-start /dev/shm/start /mnt/ram $PWD/reference 10 5 \
  -- env STOP_AT_FIRST=1 reference fetch {torrent} {folder} 0.0.0.0:7000 5 tcp \
  -- harness fetch {torrent} {folder} 0.0.0.0:7000 0 5242880 0 stop
```

The time from a magnet to the file's first 5 MiB, checked and written. The magnet names one UDP tracker, which knows ten libtorrent seeds with an address each. Every run gets new seeds. Every run counts at its real length, and a client that needs more than 10 minutes is stopped and counts as 10 minutes. libtorrent runs over TCP only, which starts sooner than its defaults: 2.03 s against 2.64 s on the network below, and its defaults sometimes stall for half a minute. A shorter `tick_interval` did not make it start sooner.

Both listen on every address, because a btorrent session does not stay on a single one yet. The clients run where only 10.77.0.1 leads out.

Middle times of 11 runs each at c22d2e0, on Linux 6.18:

| Network | btorrent | libtorrent | |
|---|---|---|---|
| `goal` | 1.42 s | 1.95 s | 0.73x |
| `home`: 2 ms, 200 Mbit/s | 0.27 s | 0.32 s | 0.84x |
| `near`: 30 ms, 100 Mbit/s | 0.71 s | 0.73 s | 0.98x |
| `far`: 100 ms, 100 Mbit/s, no loss | 1.26 s | 1.41 s | 0.89x |

The same at 49c044d on 24 December, with the fastest and slowest run:

| Network | btorrent | libtorrent | |
|---|---|---|---|
| `goal` | 1.53 s (1.45 to 1.68) | 1.88 s (1.57 to 2.24) | 0.81x |
| `home` | 0.27 s (0.26 to 0.29) | 0.34 s (0.31 to 0.45) | 0.81x |
| `near` | 0.71 s (0.70 to 0.74) | 0.73 s (0.72 to 0.87) | 0.98x |
| `far` | 1.25 s (1.24 to 1.26) | 1.41 s (1.41 to 1.41) | 0.89x |

On `goal`, c22d2e0 and 49c044d also took turns, twice: 1.44 s and 1.50 s in 22 runs each, then 1.46 s and 1.49 s in 33 runs each. On the other networks both were the same.

Nobody can start in less than about 1 s on `goal`. The first data comes after six round trips: two to the tracker, then one each to connect, shake hands, ask for the metadata and ask for data. 5 MiB then takes 0.4 s on the line.

The goal is measured on the network called `goal`, and that must not change: 100 ms there and back, 0.5% of packets lost each way, 100 Mbit/s down and 20 Mbit/s up, and 20 Mbit/s from each seed. The others are for comparison.

## A network with delay and loss

```
sudo .blood/harness net rtt=100 loss=0.5 down=100 up=20 host=20
```

It makes two network namespaces with a link between them: `bt-near` has 10.77.0.1, and `bt-far` has 10.77.1.1 to 10.77.1.16. A program in one reaches the other only through the link, which delays, drops and slows its packets as asked: `down` and `up` are the near side's line, `host` is what each far address can send, and `queue` is how many milliseconds of traffic a line holds. Run programs inside with `sudo ip netns exec bt-near <command>`. It needs `socat` and `ip`, and it runs until stopped.

The host of a virtual machine can stop the link for 20 ms, and the packets that waited then arrive at once. So that this does not look like loss, `net` raises the system's UDP buffers to 64 MiB while it runs, for every program on the machine. `bench-start` puts them back and says when the link lost packets of its own. If you kill `net` yourself, run `sysctl -w net.core.rmem_default=212992 net.core.rmem_max=212992`.

```
.blood/harness tracker <ip:port> <peer ip:port>...
```

answers every UDP and HTTP announce with those peers.

## Beside libtorrent

```
bash harness/check/libtorrent.sh            every check
bash harness/check/libtorrent.sh BEP uTP    those with one of these in their name
```

It gives btorrent and libtorrent 2.1.2 the same calls and compares every alert with all its fields, every
request a tracker gets, and what other peers see. In other checks the two download from each other. Both have a
Python module called `libtorrent`, so the same lines drive either. CI runs it as the job `libtorrent`.

The first run downloads libtorrent's release and builds its module, which takes some minutes, in
`.blood/libtorrent-2.1.2` or where `LIBTORRENT` says. Everything runs in a network namespace that leads nowhere.
Its loopback interface has addresses that look public, because both libraries treat local ones differently. Three
more namespaces are the routers that `routers.py` plays and two machines behind firewalls.

| File in `harness/check/` | What is in it |
|---|---|
| `beside.py`, `tell.py` | runs the checks; what they share |
| `node.py`, `hands.py` | a session in a process of its own; what it can be told to do |
| `fake.py` | a peer that does what a check says |
| `trackers.py`, `peers.py`, `sessions.py`, `routers.py`, `dhts.py`, `early.py`, `i2p.py`, `i2pd.py`, `proxies.py`, `webseeds.py`, `encryption.py`, `connecting.py` | the checks |

A check with `waits` is for something btorrent does not do yet. It runs only when you name it.

The checks allow for these differences, where libtorrent 2.1.2 is wrong:

- Its names `announce_to_all_trackers` and `announce_to_all_tiers` are swapped, so each switches the other on. In btorrent they do what they say.
- It drops the reason a UDP tracker gives when it refuses. btorrent tells it.

## libtorrent's simulations

libtorrent runs whole sessions on a simulated network and clock. The harness runs its cases on real
sessions over loopback instead: `pair.blood` has two of them, `swarm.blood` one among others, and
`fake_peer.blood` peers that only shake hands. A slow link or an upload limit stands in for the
simulated network where a test acts in the middle of a transfer.

The transfer matrix (`matrix_tests.blood`) has 208 cases, run once with nothing on disk and once with
half of the torrent there. libtorrent lists web seeds as well, but skips every one of those cases:
`run_matrix_test` in `transfer_sim.cpp` says `flags && tx::resume_restart` where it means `&`, which
is always true. Web seeds have tests of their own.

## Swarms with other clients

```
LIBTORRENT=$PWD/reference harness/check/clients.sh [part of a case's name]
```

btorrent downloads from real libtorrent, Transmission 4.0.5 and aria2 1.37, and each of them from btorrent: v1 and hybrid torrents, and v2 ones with libtorrent, each from a file and a magnet link, with and without forced RC4. The files are compared byte for byte. Then all clients want the same torrent at once, and btorrent has to give some of it to the others. It needs Linux, sudo and about 20 minutes, most of them for Transmission, which waits 75 s before it asks a lone seed for anything, and 140 s with a magnet link, whether that seed is libtorrent or btorrent.

`harness client <torrent> <folder> <listen ip:port> [<setting>=<value>|peer=<ip:port>]...` is the session it uses. With `alert_mask=-1` it says everything that happens.
