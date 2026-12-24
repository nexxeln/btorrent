# lane

A lane owns some of the peer connections. It alone reads and writes their sockets, decrypts, parses, hashes, and writes pieces to disk. The session decides which peers to connect to and which pieces to ask for. Payload never passes through the session.

There is one lane for each processor. While little happens they share one task, and otherwise each has its own. `lane.run` is a lane by itself. The two sides send each other batches of `Command` and `Event`, all in `messages.blood`. What every lane needs of a torrent is in its `Home`, kept once in `Homes` and shared: the info hash, our peer id, the piece hashes, the files, and the table of pieces in progress.

| File | What is in it |
|---|---|
| `lane.blood` | the loop, commands, reading and sending |
| `together.blood` | lanes that share a task, and move to their own |
| `conn.blood` | one connection, and what it does with blocks |
| `join.blood`, `race.blood` | connecting, listening and shaking hands; uTP with TCP behind it |
| `pieces.blood`, `home.blood` | which blocks are written and hashed; what lanes share |
| `crew.blood` | lanes that write and hash for each other |
| `writer.blood` | the task that writes for lanes with uTP peers |
| `digest.blood` | the hash of a piece so far, alone or with others |
| `udp.blood` | uTP, and the datagrams of the DHT and trackers |
| `veil.blood`, `badges.blood` | TLS for SSL torrents |
| `seed.blood` | web seeds |
| `counts.blood` | libtorrent's counters |

## From the socket to a piece that passed

- **Each block has one writer.** A second copy, from a slow or hostile peer, can't overwrite bytes that were checked. Between two reads a connection in the middle of a block lets go of it. Another peer's copy waits in memory, 16 KiB at most, and takes the block over if it is whole first. So a peer that freezes within a block holds nobody up.
- **Blocks are written as they arrive.** Bytes that come in order are hashed on the way. A block that comes before its turn is written, and read back when the blocks before it are hashed. Nothing waits in memory for that.
- **A piece passes once it is hashed and written.** A write that fails starts the piece over, and its blocks can be asked for again.
- **Written blocks outlive a pause and a restart.** `Pieces.written` lists them for resume data, and `Content.begin` and `go_on` bring them back. Only their places are believed. Once the piece is whole, its old blocks are read from the files and hashed like the others, and nobody is blamed for a block that was there before.
- **Busy files are tried again.** While a job moves or checks a torrent's files, blocks for them wait and the connection stops reading. The lane tries again after 1 ms, then up to every 10 ms.

**`disable_hash_checks` turns all of this off, and nothing in btorrent turns it on.** With it, whatever peers send counts as right: a piece passes as soon as it is written, a check of the files only finds out whether they can be read, and a seed in seed mode gives pieces away without looking at them. Wrong or harmful data is then kept and passed on to others. libtorrent has it for tests and simulations. Only the tests of the switch itself may set it, and never a benchmark.

## Room to receive

Linux sizes a socket's receive buffer by how much arrives between two reads. A lane that empties it quickly can leave it at the 128 KiB it starts with for the whole download. That happened in about a quarter of the downloads from one fast seed. They ran at 0.97 GB/s instead of 2, because reads that small aren't handed to other lanes. So after 16 large reads in a row that were not full, the lane asks for 2 MiB with `Device.widen`. It doesn't use `SO_RCVBUF`, which would fix the size. This needs Linux 4.18; before that it changes nothing.

## Lanes that help

Writing and hashing take longer than receiving, so one fast peer would keep one processor busy and leave the others idle. After 20 ms of large reads, a lane gives full receive buffers to lanes that have been quiet for 50 ms. They write the blocks. When a piece is complete, the lane with the least to do reads it back and hashes it.

From then on a lane writes neighbouring blocks of a read with one call, up to 512 KiB, whether it hands them on or not. Only one thread at a time can write to a file, and with a call for each 16 KiB block the lanes spent most of their time waiting for each other.

- A buffer has one owner at a time and comes back with the outcome. At most 8 are out, 4 MiB in all, or up to 24 while lanes read for each other.
- Only the lane that received a block tells the piece table and the session about it.
- Writes to one file go to one lane, because two threads that write one file wait for each other.
- When no lane is free, the lane does the work itself. It then hashes the blocks from the buffer as soon as they are written, if it is their turn, and reads back only the others.

### They also read

A lane that does nothing but copy bytes out of the system still limits a very fast peer. So while at least two lanes are free for each busy one, a busy lane gives the next read of its connection away too. Whoever reads the bytes has them in its processor's cache, so it also writes and hashes them. The lane that owns the connection only parses what came, and tells the next one to read on before it does.

- **One reader at a time.** While a read is out, the owner neither reads nor sends on that socket and doesn't watch it in the poller. The system lets one thread at a socket, so sending would only wait.
- **A read ends where a piece ends,** if the peer sends what it was asked for in that order (`Peer.whole_pieces`). `WebSeed.whole_pieces` does the same for a web server and guesses that its next headers are as long as the last. Then each lane hashes whole pieces from its own cache. It takes up to 1 MiB of blocks.
- **A socket outlives its connection while someone reads from it.** It waits in `Lane.parked` until the answer is here, so its number can't go to another file meanwhile.
- **Only plain TCP without a limit** is read this way: no encryption, no TLS, no uTP.
- **With more fast connections each lane does it all itself.** That is as fast then, and needs less memory.

Medians of 7 runs in turn, in GB/s, with 4 GiB in memory:

| | one lane reads | free lanes read too |
|---|---|---|
| 64 files, 4 seeds, 16 processors | 7.9 | 10.3 |
| 64 files, 16 seeds, 16 processors | 13.3 | 13.4 |
| one file, 4 seeds, 16 processors | 3.1 | 3.8, between 3.3 and 3.9 |
| one file, 1 seed, 16 processors | 2.0 | 3.0 |
| one file, 1 seed, 4 processors | 2.0 | 2.2 |

The price is memory at full speed. The download with 64 files and 4 seeds took 60 MiB at its peak instead of 20, and one file from one seed 22 instead of 13. With 1,000 torrents and 10 downloading it stayed at 48.5 MiB. For one to three busy lanes at most 6 buffers each exist. With 24 each, one seed was 5 to 10% faster and took 50 MiB.

### A disk that stands still

A drive that has to wake up can keep a write waiting for many seconds. TCP connections outlive that, because the system answers for them. uTP and WebRTC live in the lane, and libtorrent gives up on a uTP peer that hasn't answered for about four seconds. So a lane with such peers never writes itself, nor does one that shares its task with such a lane.

- **A task of its own writes for them** (`Homes.write_on`). The lane hashes the blocks first, while its processor has them near. It starts with the first block and ends after a second without one. It looks for work ten times a second, and the lane as often for what came of it, so that neither wakes up for each block. Both go on at once when somebody waits: for the last block of a piece, for a torrent or a session that stops, or once 1 MiB has come.
- **Blocks are gathered whole.** Those of small reads are copied, 16 KiB at a time, and a large read gives its buffer away.
- **Once too much waits, the connections rest.** Their peers find the window closed, which uTP can keep up, and go on once half of it is written. While the disk keeps going that is 4 MiB, because more would only take memory. Once a write has taken half a second it is `max_queued_disk_bytes`.
- **While a job has the files, the connections rest too.** What had to wait for it is written by the lane itself.
- **Without a thread for that task,** each lane writes for itself after 100 ms.
- **Reads for uploads still run in the lane.** A disk that hangs while the lane reads holds up its peers.

Downloads of 168 MB at 6 MB/s from five peers with libtorrent 2.1.2, over uTP, whose disk was frozen with `fsfreeze`. One run each on one machine, December 24, 2026:

| Frozen for | came meanwhile | nothing came afterwards for | peak memory | before (`d6e078f`): came meanwhile |
|---|---|---|---|---|
| 5 s | 31.4 MB | 0.3 s | 47 MB | 0.8 MB |
| 10 s | 58.6 MB | 0.4 s | 82 MB | 0.7 MB |
| 20 s | 110.1 MB | 0.4 s | 138 MB | 1.7 MB |

Before, nothing came after any of the three until the run ended at 80 s. The price is memory while the disk hangs, up to `max_queued_disk_bytes`.

**Without a hanging disk,** medians of runs in turn, all in memory on 4 processors:

| | `d6e078f` | with the writer |
|---|---|---|
| 5 uTP peers at full speed, 5 runs | 1,164 MB/s, 29 MB peak | 1,273 MB/s, 45 MB peak |
| 60 uTP peers, 7.4 MB/s together, 3 runs | 8.1% of a processor | 7.5% |

## Pieces that come in turn

SHA-1 is the largest cost once all processors are busy. The processor's own SHA-1 instructions take one piece at a time. Eight pieces at once in vector registers take about half the time (`disk/sha1x8.blood`), but only if all eight have data at the same moment.

So a lane asks a very fast peer for four blocks of each of eight pieces in turn, instead of one piece after the other. Then a read of 512 KiB has about four blocks of each, wherever it begins. The lane hashes them together before it writes them, while they are still in the processor's cache.

- **When:** a lane has read a lot for 20 ms without a break, and no other lane is free to help. With helpers the usual order is faster, because they read whole pieces back.
- **What peers see:** ordinary requests, and no more of them at once than before.
- **A piece stays with the way it began,** because `std.crypto.Sha1` can't take over a state. One that was hashed with others and has much left when it falls out of turn is read back and hashed anew, alone.
- **Bytes that are hashed as they arrive never join a shared hash,** because they come in parts of any length, and a shared one takes only whole rows of 64 bytes. Such blocks are read back later.
- **`interleave_pieces` turns it off.**

With 64 files and 16 seeds this gave 13.5 GB/s instead of 11.9, medians of 7 runs in turn on 16 processors. Hashing one download of 4 GiB took about 1.2 s of processor time instead of 2.0.

## Lanes that share a task

A thread that only waits still costs memory, and a client is idle most of the time. So one task has all lanes at first: their sockets are in its poller, and it does the work of each in turn.

- **They part** when that task has been awake 4 ms longer than asleep. Every lane but the first then moves to a task and a poller of its own, with all its sockets and torrents. Nothing about peers, listeners or the split of UDP datagrams changes.
- **They come back** once none of them was awake for a tenth of its time in a second. If that was too early, it takes more to part them the next time, up to 64 ms, and after that they stay apart for longer, up to 64 s.
- **The shared task rests** for up to 30 ms before it looks for news, while small pieces of it keep coming. What came meanwhile is done in one go, which spares most of the wake-ups of a slow download with many peers. A rest is meant to be so short that no socket gets more than 32 KiB in it, going by how fast peers were lately. All peers over uTP and WebRTC count as one there. It is at most 10 ms while uTP or WebRTC is in use. There is none for two seconds after an upload, and none while a download gets faster. It ends before the next timer, but commands of the session wait for its end. When a system ends a rest far too late, there is none for the next ten seconds.
- **Without a thread to spare** a lane that waited 50 ms for its task goes on in the first one.

10 torrents without peers, in the harness's `library` on 16 processors:

| | One task for each lane | Shared |
|---|---|---|
| Threads, 16 lanes | 39 | 24 |
| Private memory, 16 lanes | 5.6 MiB | 3.8 MiB |
| Threads, 4 lanes | 15 | 12 |
| Private memory, 4 lanes | 2.6 MiB | 2.3 MiB |

Speed stayed within the scatter of the runs, with 1, 4 and 16 seeds, and on 4 processors too.

**After a busy time the threads may stay.** The tasks end, but Blood's pool lets a thread go only after 5 s, only above the number of processors, and only the newest first. In a test with 2 processors all of them went. With 16 all stayed.

## Torrents without peers cost nothing here

A lane takes a torrent from `Homes` when its first peer comes, and lets go 60 s after its last. Receive buffers are freed after a second without large reads.

## UDP

A datagram belongs to the lane its uTP connection id names, and one that is not uTP to lane 0. When each lane has a socket on the port, the system sorts them that way itself. Otherwise lane 0 reads for all and passes them on.

## When a way out isn't built

A lane opens nothing while the settings ask for a way it can't take, and nothing before its first settings came. No datagram and no connection goes around a proxy. `udp_tests.blood` and `loopback_tests.blood` test it.

## Different from libtorrent

| What | libtorrent | btorrent |
|---|---|---|
| Network code | one thread for all peers | one task for each processor |
| `net.recv_bytes` when a peer breaks the protocol | counts up to the byte that broke it | counts the whole read |
| `peer.incoming_connections` | leaves out peers it turns away at once | counts every peer that connects |
| `peer.perm_peers` | counts "operation not permitted" | counts it as `no_access_peers`, because Blood's `IoError` has one kind for both |
| No file descriptor for a peer that connects | tries again at once, over and over ([better.md](better.md)) | waits 100 ms before each new try, so a lane does not spin |
| "too high disk queue limit" | adds up the bytes of each block | adds up the bytes of each read, which may hold many blocks |
| "send buffer watermark too low" | never comes, which is a bug ([better.md](better.md)) | comes when a peer over TCP takes more than sockets hold, 16 MiB, in turns that the limit cut short. Above 256 KiB the limit changes nothing, because a lane buffers no more for one peer |

The other counters of connections, their ends and their bytes were compared with libtorrent 2.1.2 for 17 scripted peers and for uTP that falls back to TCP. The expected numbers are in `counts_tests.blood`.

## Speed

A 1 GiB v1 torrent with 1 MiB pieces, received over loopback TCP, hashed and written to `/dev/shm`. 4 vCPUs of an AMD EPYC, Linux 6.1, with the seeds on the same machine. Medians of 11 runs in MB/s, slowest and fastest in brackets. All five columns took turns, because that machine's speed changed by a factor of two within an hour.

| | 1 lane | 2 lanes | 4 lanes | libtorrent | libtorrent, tuned |
|---|---|---|---|---|---|
| 1 seed, 1 file | 698 (661 to 744) | 1,003 (913 to 1,124) | 1,309 (1,152 to 1,415) | 841 (738 to 895) | 1,054 (863 to 1,161) |
| 4 seeds, 1 file | 713 (592 to 779) | 1,267 (1,067 to 1,503) | 1,658 (1,526 to 1,907) | 899 (794 to 966) | 1,174 (920 to 1,397) |
| 1 seed, 8 files | 710 (558 to 759) | 989 (903 to 1,175) | 1,338 (1,017 to 1,395) | 827 (692 to 946) | 938 (795 to 1,089) |
| 4 seeds, 8 files | 629 (555 to 760) | 1,127 (751 to 1,322) | 1,244 (684 to 1,746) | 743 (606 to 884) | 859 (529 to 1,169) |

With 4 lanes that is 1.6 to 1.8 times libtorrent with its default settings, and 1.2 to 1.5 times libtorrent with longer queues and 4 threads each for hashing and disk. The goal is 10 times.

**One peer and one file couldn't get there on that machine.** With nothing but one loop around the system calls, one peer gave 2,584 to 3,622 MB/s when the bytes were dropped, 1,403 to 1,485 when they were hashed too, and 764 to 870 when they were also written. Hashing gets faster with more threads. Writing one file does not: 2,450 MB/s with one writer and 1,878 with two.

These lanes ran without a session. The program that ran them is not included.

### A whole session on 16 processors

A 4 GiB v1 torrent with 1 MiB pieces to `/dev/shm`, through the goal benchmark's commands and seeds as of `2b47f4b` (`docs/harness.md`). 16 vCPUs of an AMD EPYC 9004 with Linux 6.18, December 23, 2026. GB/s, medians of 7 runs that took turns. "Before" is `0f780da` and "now" is `efae6e0`. The limit is `harness pull` with 16 tasks, which only receives, hashes and writes: medians of 5 runs, measured on its own.

| | libtorrent | before | now | limit |
|---|---|---|---|---|
| 1 file, 1 seed | 1.40 | 2.03 | 1.98 | 3.47 |
| 1 file, 4 seeds (the goal) | 1.71 | 2.83 | 3.11 | 3.56 |
| 1 file, 16 seeds | 1.58 | 2.62 | 3.32 | 3.62 |
| 1 file, 64 seeds | 1.42 | 2.79 | 3.21 | 3.64 |
| 64 files, 4 seeds | 1.85 | 5.32 | 7.71 | 17.6 |
| 64 files, 16 seeds | 1.66 | 7.54 | 10.80 | 17.4 |
| 64 files, 64 seeds | 1.46 | 7.14 | 9.30 | 17.5 |

Since free lanes also read, the same measurement gave, again in GB/s, with the private memory of each program at its highest:

| | libtorrent | btorrent | | memory, libtorrent and btorrent |
|---|---|---|---|---|
| 1 file, 1 seed | 1.37 | 2.61 | 1.9x | 13 and 16 MiB |
| 1 file, 4 seeds (the goal) | 1.47 to 1.52 | 2.86 to 3.54 | 1.9x to 2.3x | 115 and 61 MiB |
| 64 files, 4 seeds | 1.58 | 8.99 | 5.7x | 123 and 58 MiB |
| 64 files, 16 seeds | 1.52 | 12.00 | 7.9x | 187 and 18 MiB |

One file from 4 seeds runs at about 3.2 or about 3.7 GB/s for several runs in a row. Why isn't known.

**These numbers belong to that machine.** On a virtual machine with Linux 6.1 and two threads per core, `0f780da` was 1.13 times as fast as libtorrent with one file and 4 seeds, and on the 16 processors, with the same programs, 1.91 times (before the seeds and libtorrent's command were corrected). Everything that goes through the kernel took two to three times as long there: 1.88 µs instead of 0.94 to write 4 KiB to a new file. Hashing was only 12% slower. `pull` reached 1.8 GB/s there, so the file system stopped btorrent at 1.6, while libtorrent is slower than either limit. The programs that measure the limits are not included.

What caps each case:

- **One file: the file system.** One thread at a time can write to a file, and in ordinary memory it finds a page for every 4 KiB. The lock was held for 1.25 of the 1.34 s that a download took. With no network and no hashing, one thread wrote a new file at 4.6 GB/s. Preallocating didn't help, because it takes the time that the writes then save. Mapping the file gave 5.4 to 5.6 GB/s with 4 threads there, but 1.2 with 8 threads on ext4, where plain writes gave 5.3 to 7.4.
- **One file, huge pages:** on `tmpfs` mounted with `huge=always` or `huge=within_size`, 4 seeds gave 8.8 GB/s instead of 2.9, and 64 files were no faster. That is a choice for whoever mounts it. With Linux's default, `never`, a program can't get them, and with `advise` only for a file that it maps.
- **1 seed, and 64 files with 4 seeds: a connection.** The system lets one thread at a time read from it. A bare program with 4 connections that takes turns reading them, as free lanes do here, reached 11.9 GB/s with 64 files. The 17.6 in the table took 16 connections.
- **64 files, 16 seeds: processors.** All 16 lanes are busy, and SHA-1 is the largest part.

On ext4, medians of 3 runs with 4 seeds: one file 4.42 (2.35 before), 64 files 8.80 (5.67 before). `pull` varied from 2.5 to 6.1 with one file there, and reached 19.7 with 64.

The seeds above send from memory without copying. With whole clients as seeds, which share the processors with the download, medians of 3 runs:

| | btorrent seeds, before | now | libtorrent seeds, tuned, before | now |
|---|---|---|---|---|
| 1 file, 4 seeds | 2.93 | 3.22 | 2.64 | 2.86 |
| 1 file, 16 seeds | 2.68 | 3.04 | | |
| 64 files, 4 seeds | 5.58 | 5.92 | 4.38 | 4.62 |
| 64 files, 16 seeds | 7.43 | 9.32 | 5.17 | 5.28 |

With many files the seeds are then part of the limit.

## Copied limits that cost nothing

**`max_out_request_queue`, 500 as in libtorrent.** With a round trip of 50 ms and one seed, 125 gave 36 MB/s, and 500 and 2,000 both 79. What stops it there is the 4 MB that Linux lets the sender keep on its way (`tcp_wmem`). 4 seeds got 245 MB/s together. The setting only counts for peers that don't say how much they take. Asking those for more could get requests dropped, so it stays. 1 GiB in 64 files over loopback with `netem`, medians of 3 runs.

## Memory

1,000 torrents of which 10 download, private memory at its peak, medians of 3 runs. The session is in these numbers, with `Shape` sent only when the port changes.

| | 4 lanes | 16 lanes |
|---|---|---|
| Each lane keeps its own spare buffers | 62.2 MiB | 88.0 MiB |
| All lanes share 8 | 55.6 MiB | 66.7 MiB |
