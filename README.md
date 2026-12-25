# btorrent

A BitTorrent library written in [Blood](https://github.com/anomalyco/blood). It builds on the design and the tests of [libtorrent](https://www.libtorrent.org), follows its version 2.1.2 closely and aims to do everything that version can. The library has no C or C++ in it.

It speaks TCP, uTP and WebRTC, v1, v2 and hybrid torrents, magnet links, the DHT, trackers, web seeds, encryption, SSL torrents, proxies and I2P. A C interface and a Python module answer like libtorrent's own.

**This is version 0.1.1, an early release. Blood itself is pre-alpha, so don't use this in production.** [What isn't proven](#what-isnt-proven) says what we haven't tried.

## Use it

You need Linux on x86-64, `clang` and `lld` 16 or newer (`sudo apt install clang lld`), and exactly version 0.0.19 of [Blood](https://github.com/anomalyco/blood). btorrent doesn't build with newer versions yet (0.0.21 and 0.0.22 were tried), and Blood's installer takes the newest by itself:

```sh
curl -fsSLO https://github.com/anomalyco/blood/raw/HEAD/tools/install/install.sh && sh install.sh --version 0.0.19
export PATH="$HOME/.blood/bin:$PATH"
```

Start a program with `blood new fetch`, and replace two of its files.

`package.blood`:

```blood
Package {
    name: "fetch"
    version: "0.1.0"
    entry: "fetch.main"
    deps: [Dep {
        name: "btorrent"
        source: .Git { url: "https://github.com/nexxeln/btorrent.git", branch: "main" }
        caps: [.Clock, .Fs, .Net, .Random, .Scheduler]
        allow_ffi: true
    }]
    // btorrent reads the certificates this machine trusts, through Blood's own TLS package.
    grants: [Grant { via: ["btorrent", "tls"], caps: [.Fs] }]
    // btorrent makes some system calls that Blood's standard library doesn't have.
    ffi: Ffi {}
}
```

`main.blood`:

```blood
/// Downloads a torrent file or magnet link into a folder, and says how far it is.
namespace fetch

pub fn main() -> u8 needs { std.sys.Host } {
    let args = std.os.args()
    if args.len() != 2 {
        std.sys.Stdio.eprintln("usage: fetch <torrent file or magnet link> <folder>")
        return 2
    }
    provide { std.tasks.PoolTasks, btorrent.device.System } {
        try { download(args[0], args[1])? } catch {
            btorrent.Error { message, .. } => { std.sys.Stdio.eprintln(message); return 1 },
            btorrent.Fault { message, .. } => { std.sys.Stdio.eprintln(message); return 1 },
        }
    }
    0
}

fn download(what: str, folder: str) needs { std.sys.Host, std.tasks.Tasks, btorrent.device.Device } fails { btorrent.Error, btorrent.Fault } {
    let params = if what.starts_with("magnet:") { btorrent.AddTorrent.from_magnet(what, folder)? } else {
        btorrent.load_torrent(what, folder, btorrent.TorrentLimits {})?
    }
    // One task owns the session. The lanes move the bytes in others.
    let (session, lanes) = btorrent.start(btorrent.Config {})?
    defer lanes.close()
    scope {
        let work = fork { lanes.run() }
        defer work.join_ok()
        defer session.stop()
        let torrent = session.add(move params)?.torrent
        loop {
            // Only errors come as alerts unless `Settings.alert_mask` asks for more, as in libtorrent.
            for a in session.wait_alerts(1_000_000_000)? { std.sys.Stdio.eprintln(a.message()) }
            let now = session.status(torrent)?
            std.sys.Stdio.eprintln("${now.progress_ppm / 10000}% from ${now.peers} peers, ${now.payload_download_rate / 1000} kB/s")
            if now.state is .Finished | .Seeding { return }
        }
    }
}
```

Then:

```sh
blood pkg lock
blood check fetch.main
blood build fetch.main -o fetch --release
./fetch <torrent file or magnet link> <folder>
```

- `blood pkg lock` writes the exact commit into `package.lock`. Later builds use that one until you run `blood pkg update`.
- Name your program when you check. A bare `blood check` also goes through btorrent's own test programs, which ask for more than the lines above allow.
- The first build takes about a minute on 4 processors.

[Coming from libtorrent](docs/from-libtorrent.md) says what each of its calls is here, and [what is different](docs/better.md) lists the differences and the settings that take them back.

### Try it without a torrent

In a clone of this repository, one program makes a torrent of a file, seeds it and downloads it over 127.0.0.1:

```sh
blood pkg fetch
blood build btorrent.examples.local.main -o .blood/local
.blood/local LICENSE /tmp/copy
```

## From Python or C

The Python module is called `libtorrent` and takes the calls of libtorrent 2.1.2:

```sh
git clone https://github.com/nexxeln/btorrent.git && cd btorrent
blood pkg fetch
python3 bindings/python/build.py
PYTHONPATH=bindings/python python3 your_program.py
```

[The Python module and the C interface](docs/bindings.md) has the differences, and how to build the C library.

## How fast it is

In our tests on one machine, btorrent handled data faster than libtorrent 2.1.2 and used about half the memory. That speed is the program's and not your download's, because the connection is usually the limit. [The harness](docs/harness.md) has the numbers of both, the conditions and the commands. You can't repeat the comparison yet, because our test program for libtorrent isn't included.

The numbers here were measured on 24 December 2026, on a virtual machine with 16 processors (AMD EPYC 9xx4) and Linux 6.18. They are from commit 49c044d, a few fixes before 0.1.0.

**Memory:** with 1,000 torrents of which 10 download, btorrent took 50 MiB of private memory at its highest (44 to 53), and libtorrent 2.1.2 took 93 MiB (49 to 202). Each torrent had 256 MiB in 1,024 pieces. The numbers are the middle ones of 22 runs of each, in turns. libtorrent's memory varies a lot from run to run, so take this as about half and not as an exact ratio.

**Speed,** btorrent's own numbers, each the middle one of 11 runs:

| | |
|---|---|
| One file of 4 GiB from 4 seeds on the same machine | 2.89 GB/s (2.79 to 3.26) |
| The same from 1 seed | 2.67 GB/s (2.52 to 2.95) |
| From a magnet link to the first 5 MiB, at 100 Mbit/s with 100 ms delay and 0.5% loss each way | 1.53 s (1.45 to 1.68) |
| The same with 30 ms delay and no loss | 0.71 s (0.70 to 0.74) |

- **Nothing else held it up in the first two rows.** The seeds were on the same machine and the files stayed in memory, so neither a line nor a disk was the limit.
- **The machine matters.** On an older one, with Linux 6.1, earlier versions were about as fast as libtorrent: 1.4 to 1.5 GB/s for such a file from 4 seeds.
- **All downloads ran over TCP.**

## What was tested

- **On the internet:** downloads of Debian and Ubuntu images, from torrent files and magnet links, over IPv4. All had the right checksums.
- **Beside libtorrent 2.1.2:** both libraries got the same calls, and their alerts, requests and downloads were compared. libtorrent's own tests were ported too.
- **What is covered:** `parity/` lists 7,350 names, settings, alerts and tests of libtorrent 2.1.2. 7,329 of them are proven by a test here. To count them again: `blood pkg fetch && blood build btorrent.parity.main -o .blood/parity && .blood/parity`. 110 more were left out, because libtorrent 2.1.2 doesn't have them, never uses them or skips them in its own tests. `parity/dropped.tsv` gives the reason for each.

## What isn't proven

- **Uploading to strangers.** Uploads were only tested between our own machines and programs.
- **Peers from the internet that connect to you,** through an open port or a router.
- **IPv6 on the internet.** It was only tested on local networks.
- **WebRTC between two networks.** It was only tested on one machine.
- **TLS.** HTTPS trackers, web seeds, SSL torrents and WebRTC use cryptography written in Blood, which Blood calls early and unaudited. Nobody has audited ours either.
- **Keeping to a VPN.** Don't rely on btorrent alone for your privacy. On Linux, btorrent opens its own connections only through the interface you name in `outgoing_interfaces`, and only from an address of that interface. But the system looks up host names over any interface unless you set `dns_servers`. When a late packet arrives for a connection that is already gone, the system itself may refuse it over another interface, which only a firewall can prevent. A VPN may set its route a moment after its address. Until btorrent has seen the route, the DHT, UDP trackers and uTP stay silent and only TCP works. It looks again by itself: about a second after the change on Linux and macOS, and every five seconds on Windows. With real traffic that late route was tried only on Linux. On Windows the check that nothing leaves by another interface passed too, but with two test adapters and not with a real VPN.
- **A disk that hangs.** Downloads over uTP and WebRTC went on in tests where writing stood still for 20 seconds. We haven't tried longer. When the disk hangs while btorrent reads from it for an upload, it can still lose peers over uTP and WebRTC, also those it downloads from.
- **Windows is new.** The tests that `blood test` runs were run by hand on Windows Server 2025 on 24 December 2026, once, with commit 91de5c7, some fixes before this version: 2,593 of 2,595 passed. [Linux, macOS and Windows](docs/platforms.md) names the two that failed. What follows is from runs with 0.1.0. 18 of the tests that passed count as passed though they, or a part of them, can't run on Windows, and each says why. The Python module passed 537 of 537 tests there with Python 3.12, with 24 left out. A C program that uses the library printed what it prints on libtorrent. The larger checks beside libtorrent ran only on Linux. Finding peers on the local network and opening a port were not tried there with a real router. No test runs on Windows by itself, and nobody has used btorrent there for long.
- **macOS.** Linux is what we test. On a Mac the tests were run by hand, and nearly all passed. [Linux, macOS and Windows](docs/platforms.md) has the details of both.

## How it is built

[The design](docs/design.md) has the shape of the whole and a table of its parts, each with a page of its own.

## Tests

`CI=1 ./check.sh` runs all of them, which takes about 10 minutes on 4 processors. It needs Linux, `clang`, `lld`, `python3` and `iproute2`, and a system that lets programs make their own network namespaces. Ubuntu 24.04 blocks those by default; `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` lets them until the next start. In Docker, start the container with `--privileged --shm-size=1g`.

Some tests measure real time, and one of them may fail when the machine is busy. Run it again by itself with `blood test -k` and a part of its name. The test of `num_blocks_hashed` also fails now and then, because that number can count a block twice.

## License

MIT, see [LICENSE](LICENSE). Parts follow libtorrent's code closely, and many tests are libtorrent's. Its license and those of the code it took over are in [THIRD-PARTY-NOTICES](THIRD-PARTY-NOTICES), with a list of the files that are libtorrent's.
