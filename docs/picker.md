# picker

Decides which blocks to ask which peer for, which hashes to ask for in a v2 torrent, and who sent a bad block. `btorrent.picker` does no IO and needs no effects: what peers have and send goes in, leases come out.

## How it chooses

`Picker.lease` answers one peer's request for work. In this order:

1. Pieces with a deadline, from the peers that would deliver them soonest.
2. Started pieces, when `prioritize_partial_pieces` is set or too many pieces are started.
3. Pieces the peer suggested.
4. The sequential range, or the rarest pieces first. The first few pieces are random ones.
5. With `quick_requests`, blocks that all who were asked for them stopped sending, or would send much later. All peers with nothing to do share one list of these, made again after 100 ms, or later when peers owe more than 10,000 blocks. Otherwise the end of a download with many peers would keep a processor busy.
6. Near the end, a block that another peer was already asked for.

`Picker.bring_back` counts blocks as here that no peer sent in this run: those of unfinished pieces, from resume data or from before a pause. They are asked for no more, and nobody is blamed when their piece fails.

A peer on parole gets pieces to itself until one of them passes. A block that a peer took too long for goes to others, and the same peer is not asked for it again for 60 seconds, because it may still send it.

When a piece fails and several peers sent it, the session keeps the piece back, has the disk read it, and remembers a digest of each block and its sender. Once the piece passes, the peers whose blocks changed are banned (`session/blame.blood`). Blocks that another peer might still overwrite are left out, so that nobody is blamed for someone else's bytes.

## The same as libtorrent

- `picker/testdata/picks.trace` holds random calls to libtorrent's `piece_picker` and its answers. Every choice we make has to be one it could make, for the same reason and with the same counters.
- `picker/testdata/settings.trace` holds eleven downloads by a whole libtorrent session, each with other settings.
- `session/habits_tests.blood` and `session/calls_tests.blood` meet scripted peers that refuse, choke, stall, repeat, spoil or leave. The counters, bans and answers have to be those of a real session that met the same peers.

The programs that made these are not included. `picks.trace` has 60 rounds of 250 steps.

Some of what libtorrent does is easy to take for a mistake here:

- The counter of sequential loops never moves, and neither does the one for picks for snubbed peers.
- A block nobody asked for counts as cancelled.
- With `piece_extent_affinity`, one call can hand out the same block twice.
- A refusal after a choke usually counts as a pick, depending on timing.
- One suggestion more than `max_suggest_pieces` is kept before the oldest are dropped.

## Different from libtorrent

| What | libtorrent | btorrent |
|---|---|---|
| A block with a deadline | goes to peers by their download queue | goes to the peer that would deliver it soonest, and to a second one when it is late |
| An urgent block at a slow peer | stays there until the piece is late | also goes to a peer with nothing urgent left that would send it in less than half the time and at least 100 ms sooner, going by how fast both are now. One that sent nothing for 250 ms counts as slower by that time. A third peer gets it only when both are slow. The first copy counts, and the others are cancelled |
| What one peer owes while urgent pieces are missing | the usual queue, which grows by one for each block that comes | 16 blocks at first, then two for each that came in its last round trip, and 2 more. The rest stays free for whoever is faster. A peer alone has no such limit |
| Other pieces while urgent ones are missing | fill the usual queue | fill only what the round trip needs, so that a fast peer is free to help |
| The first four pieces | always random | not random when deadlines are set |
| A peer that suggests a piece twice | is remembered twice | once, moved to the front |
| Block hashes of a failed v2 piece | asked for, and then not used: all blocks are fetched again | the same |
| A deadline that is set while others are there | waits for everything the peers were asked for before | takes back the blocks without a deadline that it would wait for, once for each piece. While a film plays, each peer keeps what it has probably sent already: a round trip and 250 ms at its speed. A peer that is alone also keeps what it sends after the piece, and what holds up any but the first piece for less than 200 ms. When a slow peer has a late piece to itself, the others give up later pieces and help, once a second as long as it is late. What several peers give up in this way is limited: every 10 blocks that come allow one more, up to 1,024 can be saved up, and a round begins only when at least 64 are left. A round that has begun goes through all peers and may take back more than that. Without a limit this could go on for a whole film, because many slow peers have most of what is taken back in their buffers already and send it all the same. Only the first piece after a jump is free of that limit. A piece with time left takes nothing back |
| The next piece waits for a slow peer while other pieces are due as well | peers with nothing due left may help | once every block of the next two pieces has been asked for, or of the next one if it has 4 MiB or more, a quicker peer first takes over the late ones, and then begins later pieces |
| Pieces announced before they are complete | `predictive_piece_announce`, off by default | the same setting, off by default too. [wire](wire.md) says how the two differ |

`deadline_race` = false turns the rules for deadlines back into libtorrent's.

To see what libtorrent does with a failed v2 piece, `v2fail <dir> 1` downloads from a good seed and one that spoils a block in each piece. In six runs 9 pieces failed, and all 16 blocks of each were asked for again, also when the block hashes had come. Fetching only the bad block would be an improvement on libtorrent, for later. It needs the lane to keep the piece's blocks and their hashes until the true ones are here. `HashPicker.want_blocks` and `Picker.failed_blocks` are ready for it.

These build choices have no counterpart. `streaming` leaves deadlines out to save space, and here they cost nothing until one is set. `picker-debugging` adds checks of the picker's bookkeeping, which the tests always run through `Picker.check`. `predictive-pieces` is always there, and its setting turns it on.

Four old names have nothing left behind them. libtorrent removed BEP 30, so `merkle_tree` and `set_merkle_tree` only keep a list that nothing reads. `partial_piece_info.piece_state` is always `none`.

## Jumping in a film from ordinary peers

A script that is not included jumps at a random moment between 1.5 and 3.5 s into a download from one peer, and waits for 8 pieces of 64 KiB. Means of 16 runs in seconds, for the first piece and for all of them:

| Line | btorrent | Without the new rule | libtorrent beside them |
|---|---|---|---|
| 16 Mbit/s, round trip 30 ms | 0.43, 0.70 | 0.55, 1.94 | 0.44, 0.78 and 0.57, 0.69 |
| 50 Mbit/s, round trip 100 ms | 0.18, 0.22 | 0.22, 0.40 | 0.20, 0.34 and 0.32, 0.47 |

libtorrent's own means differ that much from one round to the next. With a libtorrent seed that limits its upload to 2 MB/s the result depends on the moment of the jump: such a seed sends every half second, and what it holds ready by then goes first. There btorrent took 0.60 s in 70 runs and libtorrent 0.49 s in 94.

## Watching a film from slow peers

The player reads 5 MB/s from peers that send 8 MB/s together. It has 8 MiB with deadlines ahead of it, starts at the beginning and jumps twice. Eight runs of each, how long the film stood still in all and how much of what came was there already:

| Peers | Before | Now |
|---|---|---|
| five, equally fast | 1.85 s, 21% | 1.76 s, 8% |
| five, from 0.4 to 3 MB/s | 2.38 s, 18% | 2.11 s, 7% |
| six, one stops sending | 1.98 s, 18% | 1.42 s, 7% |

Before, a peer's own speed was the best of the last second and its average, and the others' was their average only. So each found the others slow and asked for their blocks too. Without any second requests the film stood still for 3.2 to 3.8 s. Taking a block back where it was asked for first, instead of having it come from both, was worse: 28% came twice, because a libtorrent seed has put its next 500 KB into the socket's buffer before it hears of that.

The start of a download is about as fast as before. Medians before and now: 261 and 261 ms at 2 ms and 200 Mbit/s, 670 and 676 ms at 30 ms and 100 Mbit/s. At 100 ms with 0.5% lost, two rounds gave 1,440 and 1,491 ms (21 runs each) and 1,475 and 1,483 ms (30 runs each).

## Jumping in a film from a web server

A web server sends everything it was asked for, in order. So `picker/pair.blood` lets the session open a second connection to it, only for pieces with a deadline:

- It opens when such a piece would wait more than 250 ms on the first connection, if `max_web_seed_connections` and the other limits leave room.
- Each piece goes to the connection that would finish it sooner. Neither is asked for a block that the other owes, so nothing comes twice.
- The first connection gets no pieces without a deadline while the second still owes some.
- The second is asked for what takes 150 ms and two round trips to send, so that the next jump doesn't wait for it either.
- Some servers take a second connection and answer it only when the first is gone. It closes once the first could take the pieces instead. Then the server gets no other for a minute, and loses no time against having one connection.
- A server that hangs up after each answer never gets a second one.

A piece that the first connection was asked for before it got its deadline still comes from there.

## The start of a stream

The time from a magnet to the first 5 MiB, with ten seeds, a round trip of 100 ms and 0.5% loss each way: the network called `goal` in `harness.md`. The builds ran in turn on one network, 40 runs each, in seconds.

| Build | Median | 90% within | Slowest |
|---|---|---|---|
| Races only slow peers, at most two copies, and sends tracker packets once | 1.80 | 2.32 | 42.01 |
| The same with a fairer estimate, and lost tracker packets sent again | 1.67 | 1.99 | 2.60 |
| With a third copy, as now | 1.56 | 1.75 | 2.02 |

Captures of 20 more runs show how much is left. After 1.32 s in the median, the connections had brought 320 blocks of any kind, which is as many as 5 MiB has. No choice of blocks could have been faster with the same connections. The urgent ones were complete after 1.52 s. A median of 52 blocks per run came twice.

### Not asking for too much at once

Those captures also show where the last blocks were: at slow peers, behind 20 to 27 others. On a line with a round trip of 2 ms, 320 blocks of any kind were here after 0.25 s, and the last urgent one after 0.41 s. A peer now owes no more than its line needs, so blocks stay free until somebody can bring them soon. Medians in seconds, with ten seeds and the builds in turn on one network:

| Network | Runs | Before | Now | libtorrent 2.1.2, TCP only |
|---|---|---|---|---|
| `home` | 40 | 0.46 | 0.28 | 0.36 |
| `near` | 12 | 0.77 | 0.68 | 0.73 |
| `far` | 12 | 1.30 | 1.23 | 1.44 |
| `goal` | 25 | 1.53 | 1.47 | not in this run |

Longer ranges lose nothing by it: 150 MiB on `home` took 6.67 s against 7.13 s, and 40 MiB on `goal` 11.0 s against 11.9 s, medians of 4 and 8 runs.

Tried and left out: limits of one and a half and of three times what came, and limits that fall once all peers together get no faster. None was better on `goal`.

The scripts that run and read this are not included.

### What was tried and left out

**Asking for blocks before the metadata is here.** A peer says what it has, and may unchoke us, about 0.1 s before the metadata from a magnet is here on `goal`. Block 0 of a piece could be asked for then, the only block whose place is known without the piece length. A start that has the metadata from the beginning can ask for any block that early, so it shows the most this could gain. It gained nothing. Medians until the first 5 MiB:

| Network | Runs | From a magnet | With the metadata at hand | libtorrent 2.1.2 from a magnet, TCP only |
|---|---|---|---|---|
| `goal` | 40 | 1,513 ms | 1,556 ms | 2,055 ms |
| `home` | 25 | 290 ms | 283 ms | 357 ms |

**Shortening TCP's slow start.** In captures on `goal`, all ten connections open together as soon as the tracker answers. The senders then double their speed each round trip and fill the 100 Mbit/s line about 0.95 s after the start. In the connection looked at closely, our receive window never held the sender back, and it always had enough requests. How fast a sender grows is up to the sender.

## Speed

Calls per second on 4 vCPUs of an AMD EPYC, one thread, with 200 peers, 100,000 pieces of 64 blocks and 16 blocks a call. Medians of nine runs, ours and libtorrent's in turn, with the lowest and highest. The machine was not idle.

| Load | btorrent | libtorrent 2.1.2 | Median ratio |
|---|---|---|---|
| Rarest first | 1,114,840 (1,015,111 to 1,352,847) | 384,790 (354,947 to 450,627) | 2.9 |
| 8 MiB of whole pieces | 312,632 (293,709 to 453,862) | 36,415 (32,854 to 44,825) | 8.6 |
| Peers with 1% of the pieces | 576,621 (364,949 to 789,615) | 268,986 (253,720 to 329,555) | 2.1 |
| Sequential | 1,187,256 (1,034,033 to 1,649,251) | 332,611 (302,050 to 423,060) | 3.6 |

Ours times the whole `lease` call and keeping track of what each peer was asked for. libtorrent's times only `piece_picker`. `blood bench -k bench_picker` runs the same loads.

## The calls

- `btorrent.picker.Picker.new(total, piece_length, seed) -> Picker`. `seed` must be random, or every client fetches pieces in the same order. `set_done(mut p, done)` marks the pieces on disk.
- `Rules.of(settings, sequential) -> Rules`, stored in `p.rules`. `Rules.queue(view)` is how many blocks a peer should have to send at any time, so `want` is that minus `asked(p, peer)`.
- `peer_joined(mut p, peer, have)`, `peer_has(mut p, peer, piece)`, `peer_left(mut p, peer)`, `peer_allows(mut p, peer, piece)`, `peer_suggests(mut p, peer, piece)`, `is_interesting(p, peer)`
- `lease(mut p, peer, view: PeerView, want, now, mut out: Vec<lane.Lease>) -> Why`, for `Request`. It can give more than `want`, to make whole pieces. `PeerView` holds rate, round trip, choked, snubbed, parole and `contiguous` for web seeds.
- `rush(mut p, now, mut out: Vec<(lane.Peer, lane.Lease)>)`, for `RequestNow`. Call it after `set_deadline`, when a peer joins or unchokes, and at `next_deadline(p)`. It uses the view each peer had at its last `lease`, and counts how many blocks of that `want` are still open.
- `arrived(mut p, peer, lease)`, `returned(mut p, peer, lease)`, `passed(mut p, piece, now)`, `failed(mut p, piece, from)`, and `failed_blocks(mut p, piece, blocks, from)` when it is known which blocks are bad
- `timed_out(mut p, peer, lease, now)`, before `returned`, for blocks the peer may still send. It is not asked for them again for a while.
- `hold(mut p, piece) -> Vec<(block, peer)>` keeps a failed piece from being asked for until `failed`, and tells who sent it.
- `take_cancels(mut p, mut out)`, for `Cancel`. Call it after `arrived` and `rush`.
- `set_priority(mut p, piece, priority)`, `set_deadline(mut p, piece, at)`, `clear_deadline`, `clear_deadlines`, and `p.pieces` for counts, availability and the state of each block
- `downloading(p, addresses)`, `availability(p)`, `in_end_game(p, peer)`, `is_well_seeded(connected, seeds)` and `Why.text()`, for status and alerts
- `btorrent.picker.HashPicker.new(layout, trees)` chooses which v2 hashes to ask for. `pick`, `add_hashes`, `rejected`, `is_valid`, `has_pieces`
- `btorrent.picker.SmartBan.new()` finds who sent a bad block. `failed(piece, sent)` and `passed(piece, digests)` answer whom to ban, and `wants(piece)` which blocks need a digest.

Every block handed out has to end in one of `arrived`, `returned`, `peer_left` or a cancel. Until then nobody else is asked for it, except near the end or when it is late for a deadline.
