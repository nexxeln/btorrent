# How btorrent is built

btorrent is libtorrent 2.1.2 written again in safe Blood. It has to do everything libtorrent does, faster and in less memory. This page is for people changing the library.

## The shape

```
caller's task
   |  Session calls, wait_alerts
session task ---- decides: torrents, peers, pieces, choking, DHT, trackers
   |  batches of lane.Command down, lane.Event up
lane tasks (one for each processor)
      own the peer sockets: read, decrypt, parse, hash, write to disk, send
```

- **One task owns the `Session`.** Its calls are synchronous and return at once. `Session.wait_alerts` runs the session until something happens. Other tasks reach it through a channel to the owner task, and `Session.waker` ends a wait early.
- **Lanes move the bytes.** libtorrent runs all its network code on one thread. Here each connection belongs to one lane, and payload never passes through the session task. The session hands out leases: whole pieces to fast peers, runs of blocks to slow ones.
- **Hash while data arrives.** A lane hashes a piece as its blocks come in and writes each block once. Only blocks that arrive early wait in memory. When two lanes hold parts of one piece, the later blocks move to the lane that is hashing it.
- **Nothing unchecked leaves.** A piece is served, reported as had, or counted by `want_range` only after its hash passed and it was written.

## The parts

| Folder | What it does | Page |
|---|---|---|
| `core/`, `session/` | the types that all share, and the `Session` that joins the parts | [from-libtorrent](from-libtorrent.md) |
| `codec/` | bencoding, torrent files, magnets, resume data, hash trees | [codec](codec.md) |
| `picker/` | which blocks to ask whom for | [picker](picker.md) |
| `disk/` | files: opening, writing, reading, checking, moving | [disk](disk.md) |
| `wire/` | the peer protocol after decryption | [wire](wire.md) |
| `lane/` | the tasks that own the connections | [lane](lane.md) |
| `carrier/` | encryption, proxies and I2P, between a socket and the peer protocol | [carrier](carrier.md) |
| `utp/` | uTP, which carries a stream over UDP | [utp](utp.md) |
| `dht/` | the DHT | [dht](dht.md) |
| `tracker/`, `http/` | trackers; HTTP and web seeds | [tracker](tracker.md), [http](http.md) |
| `nat/`, `device/` | port mapping, local discovery, our own address; system calls that std lacks | [nat](nat.md) |
| `policy/` | known peers, connecting, unchoking, limits, filters and the queue | [policy](policy.md) |
| `tls/`, `rtc/` | TLS, and WebTorrent over WebRTC | [tls](tls.md), [rtc](rtc.md) |
| `harness/` | whole swarms, a network with delay and loss, and the benchmarks | [harness](harness.md) |
| `tools/`, `bindings/` | libtorrent's tools and examples; C and Python | [tools](tools.md), [bindings](bindings.md) |

## Modules are state machines

Everything except lanes, the session and the harness does no IO. A module takes bytes, the time and random numbers, and gives back bytes to send and events. It declares no `needs`. So every module can be tested without a network, run in a simulation, and fuzzed.

- Time is `now: u64`, nanoseconds from `std.sys.Clock.now`. A module that needs a timer has `next_deadline(x) -> Option<u64>` and `tick(mut x, now)`.
- Random bytes come in as an argument.
- Output goes at the end of a buffer the caller owns (`mut out: std.bytes.Bytes` or `mut out: Vec<Event>`), so a busy module allocates nothing for each packet.
- A parser takes `[u8]` and never traps on any input. It answers `None` or fails with a `Fault`.

## Rules

**Folders.** Each part has one folder and one namespace: `dht/` holds `namespace btorrent.dht`. Its rows are in `parity/rows/<part>.tsv` and its page is `docs/<part>.md`. Blood lets a name be declared once in a namespace, private or not, which is why every part has its own.

**Types.** Use the types in `core/`: `Sha1Hash`, `InfoHash`, `TorrentId`, `PeerId`, `Bitfield`, `FileLayout`, `Request`, `Fault`, `Settings`. Pieces, files and blocks are plain `u32`. Sizes and offsets are `u64`.

**Errors.** `Fault.of(code)` gives libtorrent's number and text, and `Fault.system(e)` gives the system's. Error text reaches users, so it has to match libtorrent's. A public call fails with `Error`. A module fails with `Fault`.

**Untrusted input.** Maps keyed by anything from the network are `std.SecureMap`. Every count, length and depth from the network has a limit, taken from libtorrent where it has one.

**Logs.** There is no logger. Parts report through events, and the session turns them into the log alerts.

**Safe Blood only.** No `std.Unsafe` and no C. A call to the system that std lacks goes in `device/`, behind the service `btorrent.device.Device`, which the library can run without. Every `extern` of the library is in that folder, and the `ffi` list in `package.blood` names only the C functions it uses. `device/` is a folder and not a package of its own because Blood refuses a sibling package next to a repository's root package when another project fetches it from Git.

**Tests.** Put them beside the code, in the same file or in `<name>_tests.blood`. Name a test for what is true when it passes. Port libtorrent's own tests, keep their input and expected values, and name the original in the row, not in the code.

**Commits.** Small conventional commits straight to `main`. Before each push: `git pull --rebase`, then `./check.sh`. When `main` moved during the check, rebase, run `blood check` and the tests of what you changed, and push. After a conflict, run the tests of every part involved. Red CI on `main` comes before other work.

**Checks.** Nothing runs on GitHub by itself. `./checks.sh COMMIT RESULTS` runs every job of `.github/workflows/check.yml` on a clean clone. A script that a job names is run there too, so a new one needs no more than its line in the workflow.

**No way around.** A session whose settings ask for a proxy, I2P or an interface contacts nobody until everything goes that way. Whatever opens a socket or looks up a name does it through `carrier.Exits` or `carrier.Post`, stays off while the way is missing, and never falls back to going out directly.

## The parity list

`parity/rows/<part>.tsv` has a row for each thing libtorrent has. `parity/main.blood` counts them; `./check.sh` runs it. Columns: `id`, `state`, `source`, `how`, `proof`, `what`.

- `missing`: not here. `built`: written, without the proof the row asks for. `verified`: the test in `proof` passes.
- `proof` is `path/file.blood: the test's name`. The count fails when no such test exists. What needs other machines or a real router is proved by a script in network namespaces, named by its path; CI has to run it.
- `verified` means something other than the author's word agrees: libtorrent's own test ported with its values, a published test vector, or a run against real libtorrent.
- Rows about C++ itself, such as a container or an allocator with no meaning here, still need a proof: a test of whatever does that job, or a note in `what` saying why nothing does. Never delete a row. The maintainer decides what leaves the list.
- `parity/dropped.tsv` has the 110 rows that the maintainer agreed to leave out, with the reason and the proof for each: names that are not in libtorrent 2.1.2, what it has and never uses, and its own tests that it skips. The count prints them, and fails when there is one more or less.
- Deprecated rows are verified when `what` names the current call and that call's row is verified.

**Parity is about what a program can do, not about copying.** btorrent does everything libtorrent 2.1.2 does, and leaves out what libtorrent itself has given up: calls that do nothing, fields that are always 0, flags nobody reads. The C and Python bindings keep such a name only where a program for libtorrent 2.1.2 would otherwise not build or start. Each weak spot of libtorrent stands in `docs/better.md`: fixed, with a test and a number, or open.

## Speed

The goals are measured against libtorrent 2.1.2 release builds with tuned settings: 10 times its download speed, a tenth of its time from a magnet to the first 5 MB, a quarter of its memory. Each part's page has its own measure. Write down the machine, the command and the number, including results that got worse.

Never skip or delay a hash check past the moment data is used, open more connections or send more requests than libtorrent's limits allow without a setting, or announce more often than a tracker asked.

What the hardware allows, measured on 4 virtual processors (2 cores, AMD EPYC):

| | |
|---|---|
| SHA-1, SHA-256 on one processor | 1.9, 1.8 GB/s |
| SHA-1, SHA-256 on all four | about 7 GB/s |
| Writing new file pages in memory | 2.5 GB/s, with any number of writers |
| Receive, SHA-1 and write, in Blood, 1 / 2 / 4 / 8 lanes | 1.0 / 1.8 / 2.1 / 2.3 GB/s |
| libtorrent's download, seeds on the same machine | about 0.6 GB/s |

## Using it from another package

```blood
deps: [Dep { name: "btorrent", source: .Git { url: "https://github.com/nexxeln/btorrent.git", branch: "main" }, caps: [.Clock, .Fs, .Net, .Random, .Scheduler], allow_ffi: true }]
```

`allow_ffi` approves the C functions `device/` calls. A program that wants them, to bind to an interface for example, provides `btorrent.device.System`; every other program provides `btorrent.device.Device.None`. The package of the first kind also needs `ffi: Ffi {}`.

The app also has to approve what btorrent's own dependencies use:

```blood
grants: [Grant { via: ["btorrent", "tls"], caps: [.Fs] }]
```
