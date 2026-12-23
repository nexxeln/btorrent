# C and Python

`bindings/` makes btorrent usable from C, with libtorrent's own header, and from Python, with a module that is called `libtorrent` and answers as libtorrent 2.1.2's does.

## Using it from C

```sh
blood pkg fetch
blood build btorrent.c --emit cdylib -o libbtorrent.so
cc -I bindings/c/include program.c libbtorrent.so -o program
LD_LIBRARY_PATH=. ./program
```

`include/libtorrent.h` declares what libtorrent's header does. A program has to be compiled again with this header, because four functions are inline in it: `session_create`, `session_add_torrent`, `session_set_settings` and `torrent_set_settings` take a list of tags of any length, and Blood has no such functions. They hand over the tags one by one.

It behaves as libtorrent's library, except here:

- **Numbers in place of pointers.** Sessions, torrents and alerts are numbers that are checked at each call. One that is closed, removed or made up gives an error. libtorrent reads freed memory then.
- **Alerts that do not fit** into the array of `session_pop_alerts` come with the next call. libtorrent loses them.
- **The text of an alert** names its torrent by its hash, also when the torrent is gone. libtorrent has only dashes then.

`torrent_get_status` writes "Success" into `error` when there is none, as libtorrent does. libtorrent's example `simple_client.c` takes that for an error and stops after its first round, on both libraries.

## Using it from Python

```sh
blood pkg fetch
python3 bindings/python/build.py
PYTHONPATH=bindings/python python3 program.py
```

It needs Python 3 and nothing else: `ctypes` calls the library, so there is no C code to compile for each version of Python. `BTORRENT_LIBRARY` names a library that is somewhere else.

A call that btorrent cannot do yet raises `NotImplementedError`. Values that libtorrent's module fails to hand out are given, such as `write_torrent_file_buf` and `peer_info_alert.peer_info`. `peer_info.download_queue_time` is in whole seconds, where libtorrent loses a factor of 1000. `dht_put_mutable_item` sends nothing when the two keys do not belong together, where libtorrent sends what every node refuses. `tests/testdata/differ.txt` lists the names whose answers differ, with the reason.

Settings that only btorrent has can be given by name, such as `peer_transport_order`. `default_settings` and `get_settings` leave them out, so that they list what libtorrent's do.

**Paths that are not UTF-8** come and go as `os.fsdecode` and `os.fsencode` write them, or as bytes. Only `file_storage` fails for such a name, as a test of libtorrent's wants it. The C functions take a save path as its bytes.

One thing does not work and is not on that list:

- Many sessions in one process. Each keeps two threads of a pool of 254 that all share, so the 127th no longer works.

## How it is made

| File in `bindings/c` | What it does |
| --- | --- |
| `desk.blood` | Runs a session on a thread of its own. Callers leave letters at its desk and wait for the answers |
| `answer.blood` | The calls of a session, by name |
| `codec.blood` | The calls that need no session, such as reading a torrent file |
| `exports.blood` | The functions the Python module calls |
| `libtorrent.blood` | libtorrent's C functions |
| `wire.blood`, `tags.blood` | Generated, see below |

- **Requests and answers are bencoded.** A struct is the list of its fields. `tools/wire.py` writes both sides, `wire.blood` and `_wire.py`, from the types in `core/`. Run it after you change one of those types.
- **`tools/tags.py`** writes `tags.blood`, the setting that each tag of the C header stands for.
- **`python/tools/tables.py`** writes `_tables.py`, the constants and signatures of the module, from what `python/tools/describe.py` finds in libtorrent's real module.
- **Traps stay inside.** Blood ends the exported function that trapped, and the caller gets an error. Each turn of a session runs in an exported function of its own, `bt_turn`. When one traps, the session ends with an alert, its callers are told so, and other sessions go on.
- **Alerts of a call are there when it returns.** `pop_alerts` first asks the session for them if there was a call since it last looked.

To add a call of `Session`: an arm in `answer.blood`, a method in `python/libtorrent/_session.py`, and a question about it in `python/tests/probes.py`.

## How it is checked

| Test | What it compares |
| --- | --- |
| `c/tests/calls.c` | What a program prints that calls every function, with `calls.txt`, which it printed on libtorrent's library |
| `c/tests/simple_client.c` | libtorrent's example builds and runs, unchanged |
| `c/tests/stale.c` | Threads that call while a session closes, and numbers that stand for nothing, under the address sanitizer |
| `python/tests/*_test.py` | libtorrent's own tests. `passing.txt` has those that pass here, and all of them must |
| `python/tests/probes.py` | Thousands of questions, with the answers of libtorrent's real module in `testdata/answers.jsonl.gz` |

`blood test btorrent.c --tag bindings` runs them all. `check.sh` leaves them out when nothing in `bindings/`, `core/` or `session/` changed since `origin/main`, and CI always runs them.

When more works than before:

```sh
export BTORRENT_LIBRARY=/tmp/libbtorrent.so PYTHONPATH=bindings/python
python3 bindings/python/build.py $BTORRENT_LIBRARY
./offline.sh --any-name python3 bindings/python/tests/run.py --record
python3 bindings/tools/rows.py
```

`run.py --record` runs every test three times and keeps those that pass each time. `rows.py` sets the rows of `parity/rows/bindings.tsv`. To ask new questions, run `probes.py record` with libtorrent's real module on the path.

Three of libtorrent's test files were changed: `alert_test.py` finds its certificate in `testdata`, and `tdummy.py` and `torrent_handle_test.py` take `TypedDict` from Python itself.
