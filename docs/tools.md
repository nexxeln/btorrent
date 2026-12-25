# The programs in `tools/`

libtorrent comes with programs in its `tools/` and `examples/` folders. Each has a counterpart here with the same name, options, output and exit codes. They use the public API only.

```
blood build btorrent.tools.dump_torrent.main -o dump_torrent
./dump_torrent film.torrent
```

## How they are compared

`tools/testdata/<program>.tsv` lists runs of libtorrent's own program. A line has the exit code, the SHA-1 of standard output, of standard error and of the files the run left, and then the arguments. `tools/tools_tests.blood` runs our program with the same arguments and compares.

- `*` in place of a hash means the text changes from run to run. `~` means it depends on the machine, and only `beside compare` checks it.
- `@` in an argument stands for the run's own folder. If there is a folder `tools/testdata/<program>`, its files are copied there first and the program runs in it.
- `tools/testdata/<program>.links` lists symbolic links to make in that folder, because Blood reads no package that has some.
- The creation date in a torrent counts as 0.

To record a new run, add a line with `-` in the first four columns and the arguments. Then, with libtorrent 2.1.2's programs in a folder:

```
blood build btorrent.tools.beside.main -o beside
./beside record <libtorrent's programs> dump_torrent
./beside compare <libtorrent's programs> <ours> dump_torrent
```

`record` runs libtorrent's program and fills in the line. `compare` runs both and shows where they part.

## Python programs

Some of libtorrent's Python programs stop with an error under Python 3. `tools/testdata/python3.patch` has the smallest fix for each, and the recorded runs come from the fixed copy. Apply it to a copy of libtorrent's folder with `patch -p1`.

- Where libtorrent's program ends in a Python error, ours ends with the same exit code and a line saying what was wrong. The traceback is not compared.
- The programs that draw write the same gnuplot scripts and data, then run `gnuplot`. The pictures are not compared, and the tests do not run `gnuplot`. gnuplot 6 refuses `pattern 2` in the script of parse_dht_rtt, in libtorrent's as in ours.

- compare_latency, disk_latency, parse_piece_downloads and vmstat draw with matplotlib in libtorrent. Ours draw the same data with gnuplot, so the pictures look a little different. A picture can be `eps`, `jpeg`, `jpg`, `pdf`, `png`, `ps` or `svg`, and libtorrent's can also be `pgf`, `raw`, `rgba`, `svgz`, `tif`, `tiff` or `webp`. Without gnuplot they do what libtorrent's do without matplotlib.
- vmstat and plot_layout are modules that others use, and do nothing when run. `tools/testdata/vmstat.py` makes the table that our test compares, with libtorrent's own functions.

- perf_call_tree runs `perf script`. The files in `tools/testdata/perf_call_tree` are made-up output of it, and a stand-in prints them: a layer in our tests, and for `beside` a script named `perf` on the `PATH` that does `exec cat "$3"`.

- `tools/testdata/dht_flood.py` prints the hash of the messages libtorrent's dht_flood sends, with their random keys as zeros. Our test expects that hash.

## Programs that run a session

`tools/swarm_tests.blood` runs these beside a seed of our own on this machine, and compares the files they leave with those libtorrent's programs left. To run libtorrent's and ours against a real libtorrent seed, build `tools/testdata/seed.cpp` with libtorrent 2.1.2 and work in a network that has only loopback:

```
sudo unshare -n bash
ip link set lo up
./seed film.torrent <folder with film> 7001 &
./bt-get "$(./torrent2magnet film.torrent)&x.pe=127.0.0.1:7001"
```

simple_client gets no address of a peer, so the seed dials it: `./seed film.torrent <folder> 7001 6881`.

Text that a tracker, a peer or a torrent chose has `_` for every control character in what the programs that run a session print, except the example `download`, so that it can't give the terminal orders.

client_test draws a screen. `tools/testdata/client_screen.txt` has the lines libtorrent's draws that do not depend on time, from one run with the same keys, and ours must draw each of them. Both take keys from a pipe, one for each refresh, and draw 190 by 100 characters when there is no terminal.

The DHT programs run in `tools/dht_tests.blood` beside two nodes of our own. To compare them with libtorrent's, run both in a network with a dozen libtorrent sessions that each have an address of their own, and give them a `.dht` file that knows one.

upnp_test needs a router. `tools/testdata/router.py` stands in for one: it maps ports with UPnP and NAT-PMP and prints what it was asked. `tools/check/upnp_test.sh` runs both together, in network namespaces of its own, and compares with what libtorrent's printed and asked for.

The benchmark and file system scripts start other programs, so they are compared among programs that only pretend: `tools/testdata/stand_in.py` ran libtorrent's scripts like that, for each line of `scripts.tsv`, and kept what they printed, which programs they started and which files they left. The tests run ours by the same rules.

A program's `run` takes a `Reach`. The programs reach everyone, and the tests only this machine.

bencher needs no session. `tools/testdata/bencher.txt` is what libtorrent's prints, with `N` for each time.

connection_tester is compared with libtorrent's in two ways. Its files and messages are recorded like the others. For its connections, run both programs against `seed` from above, once with the data (`download`, `hash-stress`) and once with an empty folder (`upload`, `dual`). `tools/swarm_tests.blood` runs it against a session of btorrent.

## Known differences

- **make_torrent:** libtorrent follows a folder link that leads back to itself about 40 levels deep and lists the same files each time. btorrent stops at the link.
- **gen_torture_torrent:** with more than 16 trackers, libtorrent mixes up their order inside a tier, because it sorts them with C++'s `std::sort`, which may. btorrent keeps the order they were added in. The recorded runs have at most 16.
- **gen_torture_torrent, not a difference:** `--num-symlinks` gives empty files with an empty `attr` in both, because libtorrent's program never asks for links to be kept.
- **rename_torrents:** libtorrent's visits files in the order the file system gives them, and ours by name. That shows when two torrents have the same hash, or when one cannot be read, for both stop there.
- **parse_dht_stats:** libtorrent's never ends when no line names the columns. Ours says so and stops.
- **parse_peer_log:** libtorrent's takes the logs in the order the file system gives them, and ours by name.
- **parse_lookup_log:** a node that several others named has a line for each of them. Python writes those in an order that changes with every run, and ours in the order they came. The recorded log has one for each node.
- **compare_latency:** Python also reads `NaN` and `Infinity` in JSON. Ours refuses them, because JSON has no such numbers.
- **vmstat:** libtorrent's can also sample on macOS and Windows, with Python's `psutil`. Ours samples on Linux only.
- **gen_corpus:** libtorrent's writes to `fuzzers/corpus` beside the folder its script is in, and ours to `fuzzers/corpus` in the current folder. The files are the same. Ours keeps them as text, where libtorrent's has code that builds each one.
- **bencher:** the operations have the same names and sizes, on btorrent's own parts, so the times are only roughly comparable. btorrent's picker knows each peer, and has no call for a peer that loses a piece: "break one seed" lets a seed come and go, and then one without the first piece. "Pick pieces" also gives the blocks back. "Create proof" makes the answer to a peer's hash request.
- **checking_benchmark:** libtorrent measures two kinds of disk access, `mmap` and `posix`. btorrent has one, so it measures that twice, under both names.
- **disk_io_stress_test:** btorrent has one way to the disk, so `mmap`, `posix`, `pread` and `default` test the same code. `disabled` is a disk that keeps nothing: ours does all the jobs there and compares no bytes, where libtorrent's compares them and always fails. An option without its value ends libtorrent's in a crash, and ours in a message.
- **custom_storage:** libtorrent's has a disk class of its own. Ours gives the session `std.sys.MemFs` in place of the system's files, which is how any program swaps the disk.
- **connection_tester:** `gen-test-torrents -t ./x` makes a torrent whose name is `.`, which btorrent refuses to write. Ours leaves the `.` out. With `-U` and more than 16 trackers, the order differs as it does for gen_torture_torrent. Both programs can wait forever for a client that leaves a connection open and quiet.
- **bt-get, bt-get2, bt-get3 and magnet2torrent:** alerts of the session itself, such as the ports it listens on, can come before or after those of the torrent. The torrent's own come in libtorrent's order. bt-get2 and bt-get3 print the progress only when it changes, and libtorrent's print the same line again.
- **DHT programs:** libtorrent's waits until the names of the bootstrap nodes are looked up, and prints an error for each it does not find. Ours starts with the nodes it knows, so it may be done before that. Messages of `--log-dht` are worded differently. A `.dht` file from either program works with the other. Ours leaves out the copy of the DHT's settings for older versions, and libtorrent's reads them from the newer place.
- **session_log_alerts:** btorrent logs its start, version and lanes, and in libtorrent's words the interfaces it is to listen on, each address it listens on and when the DHT starts or stops. libtorrent also logs its choice of slots and the steps of opening each socket.
- **upnp_test:** when a router removes a UPnP mapping, libtorrent prints "unknown UPnP error (-1)" though nothing went wrong. Ours prints nothing: see [better](better.md).
- **benchmark_checking, run_benchmark, run_benchmarks, test_filesystems:** they build btorrent's programs with `blood build`, where libtorrent's build theirs with `b2`. test_filesystems runs `test_filesystem`, a program of ours that makes, writes, reads, checks, renames, moves and deletes a torrent, where libtorrent's runs a C++ test of its files. `run_benchmarks` raises the limit of open files by itself.
- **client_test, disk:** with `-0` and `-i disabled` nothing that comes is kept. libtorrent then has no hashes to check, so every piece fails unless `disable_hash_checks` is set. Ours checks each piece as it comes and finishes. `-i` with another value changes nothing.
- **client_test, `--list-settings`:** the lists differ by ten names. Five are libtorrent's alone, and five are btorrent's own.
- **client_test, screen:** names are never cut inside a character. Peers show `0` for the receive buffer's mark and for bytes waiting for the disk.
- **client_test, input:** when the input is closed, ours ends. libtorrent's ends too, but reads a file of keys that has no `q` for ever.
- **client_test, `-r`:** ours connects every torrent to the peer, and libtorrent's only the first.
