# Build choices

libtorrent has switches for its build. btorrent has none of its own: a program depends on it and calls what it
wants, and only what is reached gets compiled. This says what became of each switch that has no test in the
parity list.

| libtorrent | Here |
| --- | --- |
| `alert-msg` | An alert's text is made when `Posted.message` is called, and left out of a program that never does. |
| `asio-debugging`, `debug-iterators` | There is no asio and there are no iterators to go wrong: Blood checks every index and every borrow, in each build. |
| `asserts`, `invariant-checks`, `export-extra` | Checks of our own code are in the tests, which reach private functions without exporting them. |
| `boost-link`, `msvc-version-macro`, `windows-version` | They pick Boost's library and Microsoft's headers, which nothing here uses. |
| `deprecated-functions` | Old calls are not there. The parity list names the call that took the place of each. |
| `exceptions` | Blood has none. A call that can fail says so in its type. |
| `fpic` | Blood does it by itself for a shared library. |
| `profile-calls` | libtorrent counts blocking calls with it. No call here blocks on the session. |
| `python-egg-info`, `python-install-system-dir` | They are for installing with Boost's build. The module is a plain package, see `bindings/python`. |
| `simulate-slow`, `simulator` | Tests that need a clock of their own drive the parts directly: a part takes the time as an argument. |
| `static_runtime` | `--target x86_64-unknown-linux-musl` makes a program without any shared library. |
| `test-coverage` | Blood 0.0.19 measures none. |
| `debug-disk-pool`, `debug-disk-thread` | They check libtorrent's own buffer pool and disk threads while a program runs. Here buffers are the language's lists, and the disk work runs as tasks, so there is neither to check. |
| `disk-latency-stats` | The counters of how long reads take are always on. |
| `mmap-disk-io` | There is one way to the disk, which reads and writes at a place in the file. A program that wants another gives its own `std.sys.Fs`. |
| `picker-debugging` | It checks the piece picker while a program runs. The tests do that here, with random peers and pieces. |
| `predictive-pieces`, `share-mode`, `streaming` | They leave a feature out to save space. All three are always there, and cost nothing until a program uses them. |
| `utp-log` | The counters and `status` say how a connection is doing, and a trace shows every packet: see [utp](utp.md). |
