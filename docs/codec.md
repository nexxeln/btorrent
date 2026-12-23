# codec

Reads and writes everything a torrent client keeps in files and links: bencoding, torrent files, magnet links, resume data, session state, the hash trees of v2 torrents, and the names of other clients. It also makes new torrents.

`btorrent.codec` does no IO and needs no effects. Bytes go in and values come out, or a `Fault` with libtorrent's number and words. The few things here that touch files or run in a session are in `session/`: `load.blood`, `create.blood`, `state.blood`, `shared.blood` and `hashes.blood`.

| File | What is in it |
|---|---|
| `bencode.blood`, `write.blood`, `value.blood` | reading bencoding without copying it, writing it, and values that own their data |
| `torrent.blood`, `names.blood`, `path.blood` | torrent files, and file names that are safe and differ from each other |
| `magnet.blood`, `url.blood`, `text.blood` | magnet links, addresses, escapes, hex, base32 |
| `resume.blood` | resume data, in libtorrent's format |
| `tree.blood`, `merkle.blood` | the hash tree of one v2 file: proofs taken, proofs given |
| `create.blood` | new torrents in v1, v2 and hybrid form |
| `client.blood` | which client a peer id belongs to |

## The calls

- `btorrent.codec.Node`: one value of a bencoded message, a small copyable view. `Node.parse(bytes, limits) -> Doc fails { Fault }` borrows its input and allocates one table, which the `Doc` owns. `Node.parse_with(bytes, limits, mut table) -> Node` puts the table in a `codec.Table` you keep, and allocates nothing once that has grown. Both read the same way: `get(key)`, `get_int`, `get_text`, `get_list`, `get_dict`, `int()`, `text()`, `list(i)`, `raw() -> [u8]`, each an `Option` that is `None` for the wrong kind. Walk a list with `first()` and `after()`, a dictionary with `first_pair()` and `after()`.
- `btorrent.codec.Writer`: `begin_dict`, `begin_list`, `key`, `int`, `text`, `raw`, `end`, and `key_int`, `key_text`. It writes at the end of `w.out`. Write keys in the order of their bytes.
- `btorrent.Metainfo.parse(bytes) -> Metainfo fails { Fault }` and `btorrent.Metainfo.write(m) -> Vec<u8> fails { Fault }`. `Metainfo.from_info(info, hash)` reads an info dictionary that came from peers and refuses one that does not match the hash.
- `btorrent.AddTorrent.from_magnet(uri, save_path)`, `from_torrent(bytes, save_path)`, `from_resume_data(bytes)`, all failing with `Fault`, and `btorrent.AddTorrent.to_resume_data(p) -> Vec<u8>`. Data written by libtorrent 2.1.2 has to load. The layout keeps the names the torrent file gives; names that had to change are in `renamed_files`, and whoever opens files applies them.

## Anything can come in

Torrent files, links, metadata from peers and resume data come from strangers or from a damaged disk. So:

- `TorrentLimits` caps bytes, pieces, nesting, values, folders and renamed files before anything is built from them. The defaults are libtorrent's.
- Every parser has tests that feed it random and damaged input. The answer must be a value or a `Fault`, never a stop of the program. Each of these 12 tests ran with 5,000 seeds, and the one for hash trees with 20,000. That run found a tree that could take an unproven hash for a proven one, which no request of a session could bring about.
- No name can lead out of the save folder. `..`, separators, bad UTF-8 and names that clash are changed the way libtorrent changes them, because the files on disk have to match.
- Piece hashes of a v2 file count only when the file's root proves them.

## Hash trees

A v2 file has a tree of SHA-256 hashes over its blocks of 16 KiB. `Tree` keeps the hashes of pieces, and every level from the fourth above them up to the root, which costs a sixteenth more memory. The levels between are worked out when they are asked for, so a proof is a few steps.

Hashes under the pieces are not kept, since they would take 2 MiB for each GiB of files. When a peer asks for them, the disk reads the pieces again, checks them against the piece hash and answers. The session remembers the last 32,768. A peer may have 64 such requests waiting. One for more than 512 blocks over several pieces is refused.

A magnet link brings the roots of the files but not the hashes of their pieces. Peers give those. A hybrid torrent can be complete by its v1 hashes while they are still missing, and then there is no whole `.torrent` to save. If none has come for a minute, `Session.make_hashes` hashes the files, 64 MiB at a time. It takes the result only when it gives the file's root. When it doesn't, the torrent is checked again. That finds out whether the file has changed, and then the changed pieces are fetched again, or whether the torrent itself is wrong. In that case it stops with "v1 and v2 hashes do not describe the same data", and the status names the file.

## Resume data

The format is libtorrent's, so each can go on with what the other saved. What the caller changes in `AddTorrent` after reading resume data wins over what was saved. A path keeps its bytes even when they are not UTF-8, because Linux takes any bytes for a name. `path_text` in `text.blood` writes such a byte into text as a zero byte and the character of its number, and `path_bytes` gives it back.

`unfinished` names the blocks that are written of pieces that are not whole. They count again after a restart when their files are there and long enough, but only as bytes on the disk: the whole piece is read and hashed before anybody gets any of it. See `lane.md`.

## Files the program saved itself

Hashing the info dictionary is about half of what it takes to read a torrent file. A program that reads its own files back at every start knows their hashes, so it can leave that out:

- `AddTorrent.from_known_torrent(bytes, hash, save_path, limits)` and `Metainfo.read_known` take `hash` as given.
- `AddTorrent.from_known_resume_data(bytes, limits)` takes the hashes that stand in the resume data. Use it too when the resume data holds the info dictionary, or that one is hashed.

`Metainfo.hash_checked` is false afterwards, and the session makes up for it before anything uses the torrent (`session/proof.blood`):

- A disk job hashes the info dictionary when the torrent starts, before it opens a file or meets a peer. One that the queue manages is hashed right away, because the queue has to know its pieces.
- A paused torrent outside the queue is not hashed until it is resumed. Its files are not looked at either, so `Alert.TorrentChecked` comes only then. Its status shows what its resume data says.
- When the hash is wrong, the torrent stops with `MismatchingInfoHash`. None of its files is opened, moved or deleted, and `metainfo`, `info_dictionary` and resume data with the metadata fail with the same error.
- A call that can't wait, such as moving the files of a torrent that never ran, hashes on the spot. So does `Session.add` for an SSL torrent.

A hash of the wrong kind is refused while reading. If only one hash of a hybrid torrent is given, the other is worked out right away.

## The same as libtorrent

We compared with libtorrent 2.1.2 itself. One program calls libtorrent and one calls btorrent, and both print what they read. They are not in this repository.

| What | How much | Result |
|---|---|---|
| Torrent files | libtorrent's 108 test torrents, and 30,000 damaged ones | the same values, errors and error numbers, apart from the differences below |
| Resume data | 11,500 made by libtorrent, read by both, then written by us and read by both | the same, apart from the differences below |
| Damaged resume data | 32,000 | both refuse the same number |
| New torrents | 20,000 random lists of files, and 600 real folders | the same bytes, apart from the cases below |
| Client names | 200,000 peer ids | the same, but bytes that can't be printed are dots here |

`session/status_tests.blood` and `session/order_tests.blood` compare the status after loading resume data, and the order of states and alerts, with recordings of real sessions.

## Different from libtorrent

Torrent files and links:

| What | libtorrent | btorrent |
|---|---|---|
| A `meta version` beyond 32 bits | is cut to 32 bits | is refused as unknown |
| Bad UTF-8 | is kept in some fields | is kept in the paths of resume data, is percent-escaped in addresses, and becomes `_` in names, collections and certificates |
| DHT nodes with a port outside 1 to 65535 | are kept | are dropped |
| Piece hashes in the file | go to one file | also go to other files with the same root and size |

Resume data and session state:

| What | libtorrent | btorrent |
|---|---|---|
| Numbers beyond 32 bits | are cut | go to the nearest value that fits. Negative totals are 0 |
| Settings with a value that no enum has | are kept | get their default |
| A hybrid torrent saved with one of its hashes | has one | gets the other from the info dictionary |
| An interrupted check | is saved to the bit | is saved in whole bytes, so up to seven pieces are checked again |
| Two files with one name, when the resume data has no new name for the second | both keep the name | the second gets its new name again |
| Tracker addresses that are empty | are kept | are dropped |
| A torrent that runs while nothing moves | counts as changed every second, so `only_if_modified` always saves it | counts as changed only once there is something new. The seconds it has run are then saved with the next change |
| What the tracker counted | is saved and never read back | is known again after a restart, and the queue ranks a seed by it |
| A torrent that `stop_when_ready` stops while there is nothing to check | counts as saved | counts as changed, since it is paused now |
| The end of an unfinished piece whose last block is short | counts 16 KiB | counts its real size |

New torrents:

| What | libtorrent | btorrent |
|---|---|---|
| The order of files in a hybrid torrent | by text, so that names with a sign before `/` give a torrent it then refuses (error 213) | by the parts of the path, so that both lists agree. v1 torrents keep libtorrent's order and info hash |
| Unsafe names, several top folders, or padding alone | are written | are refused |
| Listing a folder | in the order of the file system | sorted, without sockets, devices, dead links and loops. A folder that can't be read is an error |

A session:

| What | libtorrent | btorrent |
|---|---|---|
| A torrent that is added twice | is told of by a second alert | is told of by the answer of `Session.add` too |
| `distributed_copies` of a seed | -1 | the number of copies, in thousandths |
| A check that meets a file it can't read | goes on with what it had begun | ends there |
| Block hashes for a peer | kept in memory for as long as the torrent is loaded | read again. A file that has changed gives none |
| Piece hashes that no peer gave | stay missing | are made from the files |
| A pause that a program takes over | is one a plugin takes over with `on_pause`. This includes the pause after an error | is left to the program after `Session.take_over_pauses`. An error always stops the torrent |
| A piece read in seed mode, before anybody checked it | is handed over as it is | is hashed first. A wrong one gives `FailedHashCheck` and no bytes |

## Speed

Times are in milliseconds, on a cloud machine with 4 processors (AMD EPYC, SHA instructions, 15 GB). libtorrent is 2.1.2 as a release build.

`bench 5 FILE...` reads a torrent file five times, and `benchresume 5 FILE...` reads and writes resume data five times. Both programs were run this way in turn:

| File | Read torrent: libtorrent, btorrent | Read resume data | Write resume data |
|---|---|---|---|
| v1, 100,000 files | 147.7 · 31.0 | 127.8 · 31.4 | 3.8 · 0.64 |
| v1, one file of 200,000 pieces | 1.97 · 2.04 | 6.1 · 2.0 | 1.6 · 0.09 |
| v1, 2,000 files | 1.39 · 0.66 | 1.39 · 0.68 | 0.12 · 0.012 |
| v2, 100 files of 2,000 pieces | 20.8 · 15.0 | 0.91 · 0.69 | 12.7 · 1.02 |
| v2, 100,000 files | 99.3 · 46.8 | 82.1 · 68.4 | 13.3 · 4.9 |

**Reading resume data of v2 torrents is no safe win.** A later run on the same machine was two to three times slower for both programs, though little of our processor time was taken away, so the memory was probably slower. Then 100 files of 2,000 pieces took libtorrent 2.0 to 3.0 ms and btorrent 2.1 to 3.6, and 100,000 files 153 to 163 and 166 to 193. A build from before the last change to the hash trees was just as slow. The other cases kept their order, and one file of 200,000 pieces stayed even.

Bringing 1,000 v1 torrents with 79 MB of info dictionaries into a session, whose files are not on the disk. The first number is the time the session's own task spends, the second when every torrent is ready, and the third the processor time of the whole program. Medians of 9 runs:

| Torrents | Hashed while reading | With known hashes |
|---|---|---|
| Torrent files, all paused | 208 · 1,090 · 2,207 | 164 · 169 · 164 |
| Resume data, all paused | 215 · 716 · 1,410 | 169 · 173 · 170 |
| Torrent files, all running | 202 · 1,080 · 2,253 | 163 · 1,124 · 2,426 |
| Resume data, all running | 214 · 697 · 1,402 | 173 · 684 · 1,440 |

So the session's task is free about a fifth sooner. Running torrents are not ready sooner, since looking for their files takes most of the time. Paused ones win much more, because nothing looks for their files.

New torrents with pieces of 1 MiB, from files that were in memory already (`make`). The output is the same byte for byte:

| What | libtorrent | btorrent |
|---|---|---|
| Hybrid, one file of 2 GiB, 4 threads | 630 to 646 | 619 to 625 |
| Hybrid, the same with 1 thread | 2,374 to 2,559 | 2,373 to 2,448 |
| Hybrid, 20,000 small files, 4 threads | 3,612 to 3,896 | 3,667 to 3,758 |
| **v2, 20,000 small files, 4 threads** | 312 to 324 | **384 to 434, slower** |

Hashing takes nearly all of the time for large files, and both use the same processor instructions. For many small v2 files btorrent is slower because it opens the folder of each file by itself, so that no link can lead out of the torrent. The two rows of small files are from the later, slower run. Finding the 20,000 files took libtorrent 87 to 101 ms, after a first time of 109, and btorrent 138 to 158, because it sorts them.
