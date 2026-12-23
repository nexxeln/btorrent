# wire

The peer protocol after decryption: BEPs 3, 5, 6, 9, 10, 11, 21, 52 and 55, dont-have and share mode. It does no IO. Bytes, the time in nanoseconds and random numbers go in; bytes to send go to the end of a buffer you own.

## One connection

`Peer` is one connection. `Swarm` is what all connections of a torrent share: the hash, the layout, the pieces we have, the settings and our extension handshake. `Desk` is one for each lane, and takes counters and blocks that will not come.

1. Outgoing: `greet`, send, then `shake` with what arrives. Incoming: `shake` first, and when it answers `Named(hash)` find the torrent and `greet`.
2. `shake` answers `Done`: call `begin`. It refuses a wrong torrent and a connection to ourselves. `yields` says which of two connections to the same peer to close.
3. For every buffer received, call `next` until it answers `None`, then read more. A block comes as `Block` and then one or more `Payload`, each a range of your buffer, so nothing is copied. `Peer.body` gives the body of the event that `next` just answered, until you call it again.
4. When `hunger` answers, get leases from the picker and give them with `lease`, then call `refill`.
5. `upload` answers the next block to send and writes its header. Send the bytes, then call `sent`.
6. Call `tick` about once a second, and `close` at the end.

Any call can fail with a `Fault`. The connection has to close then, and `close_reason` gives the number to send in an uTP close.

- When the metadata arrives, call `Swarm.set_layout` and then `learned` on every connection.
- After `got` on the swarm, call `have` on every connection.
- Every lease ends as a block that arrived or in `Desk.returned`. The exception is `close`, after which the picker's `peer_left` takes back the rest.
- `vitals` is what the session's peer list needs from here.

## For the whole torrent

These belong to the session, because they need every peer.

- `Metadata` fetches the info dictionary. `joined`, `left` and `received` tell it about peers; `ask` writes requests. Call `ask` once a second and after each of the others.
- `PexRound.tick` works out once a minute what changed. Each connection has a `Pex`: `due` gives the message to send, and `read` takes one in.
- `SuperSeeds` picks what a super seed shows each peer: one of the rarest pieces it lacks, and one that somebody is shown already only when nothing else is left. Give its answers to `Peer.super_seed`.
- `Holepunch.read` and `write` are the messages. `introduce` says how to answer a request for an introduction, and `may_connect` whether to follow one.

The session uses them in files of their own: `session/pex.blood`, `super_seeding.blood`, `holepunch.blood` and `share_mode.blood`.

## Our ids

Every connection has a peer id of its own, as in libtorrent (`PeerIds`), so that peers cannot tell that two of them are with the same client, nor match one with what a tracker says of us. An id is the fingerprint followed by a hash of a secret and the connection's number. The lane that shakes hands and the session both work it out, so neither has to tell the other. The session uses it for two things: a peer that shows one of our ids is ourselves, and of two connections to a peer with one id, the side with the larger id keeps the one it made. `allow_multiple_connections_per_pid` turns the second rule off.

## The log

`Tail` in `log.blood` reads along with the bytes of one direction and writes a line for each message, in libtorrent's words. The lane feeds it only while `alert_mask` has the `peer_log` category; otherwise it costs one check for each read and each send. The session posts the lines as `PeerLog` alerts, together with the start and end of each connection. Someone who begins to listen late hears a connection from its next whole message on.

A line says what its message says. libtorrent adds the download rate and the length of its queue to some; those are in the peer info. A hash message names its file by the root and not by its number. A message that breaks the protocol is told of as well, where libtorrent often closes without a word.

## What a program can decide

A libtorrent plugin runs inside the network thread and can stop a message before the session sees it. Here no code of the program runs in a lane. The program says which kinds of message it wants to see first, the lane stops reading from a peer that sent one, and goes on when the program has answered (`session/decide.blood`). All other peers go on, and so do a pause, a removal and the end of the session. Without such a wish it costs one check for each message.

| Hook of a plugin | Here |
|---|---|
| `on_choke` to `on_suggest`, `on_have_all`, `on_dont_have`, `on_unknown_message` and the others that return true to stop a message | `Session.ask_about`, `take_questions`, `answer` |
| `switch_send_crypto`, `switch_recv_crypto` | `Session.encrypt_outgoing`, `decrypt_incoming`, `take_streams`, `pass_on`: the bytes go to the program and come back. Not for a connection with TLS |
| `write_request` | the same, with the kind `Ask` |
| `can_disconnect` | `Session.keep_despite` for a torrent, `keep_peer_despite` for one peer, `may_disconnect` to ask |
| `add_handshake` | `Session.add_extension` for a name in `m`, `add_to_handshake` for other keys |
| `on_unknown_torrent` | `Session.hear_strangers`, `take_strangers`, `answer_stranger` |
| `on_piece_pass`, `on_piece_failed` | `Alert.BlockFinished` with `PieceFinished` or `HashFailed` |

- **No answer can make a piece count as good.** A block that the program lets through is hashed like any other.
- **Only eight faults can be kept from ending a connection,** those libtorrent asks a plugin about. A broken protocol, a ban and a removed torrent always end it.
- **At most 64 peers wait for an unknown torrent,** and none longer than for a handshake, since anybody can send unknown hashes. libtorrent turns the first peer away even when a plugin adds its torrent, because the torrent is not ready yet. Here it is served.

`session/hooks_tests.blood` plays the scenes of `session/testdata/hooks.txt`, which a plugin in libtorrent 2.1.2 recorded: every kind of message stopped and not, connections kept and not, the keys, the unknown torrent and pieces from two peers.

## The same as libtorrent

`libtorrent_tests.blood` replays 116 conversations recorded with libtorrent 2.1.2, in `testdata/peer.txt`. btorrent has to send the same bytes, fail with the same error, give the same peer info, log the same messages and count the same. Whole downloads, metadata, choking, timeouts and settings are among them. The test lists the four that differ on purpose; the reasons are in the table below. `testdata/errors.txt` has libtorrent's number, text and close reason for its 169 errors.

The replay doesn't show three things. It moves the clock until a keep-alive is due, so it doesn't prove the interval. When a connection ends in an error, one counter may be off by one. In two conversations with a second connection, only our own peer exchange counter is compared.

`session/scripted_tests.blood` plays one more peer to a whole session, for 10 seconds, and compares `Session.peers` with what `get_peer_info` said at nine moments: flags, addresses, pieces, speeds, times and what the connection waited for. The recording is `session/testdata/peer_info.txt`.

The recorder is not included.

## Different from libtorrent

[better.md](better.md) lists libtorrent's bugs that are fixed here, and what is faster. These are left:

| What | libtorrent | btorrent |
|---|---|---|
| A choked peer that asks for a block without saying that it is interested, or right after it, while no upload slot is free | disconnected at its first request, going by the code | its requests wait 2 s for a slot, then they are refused and it stays. With `unchoke_slots_limit` 0 a request right after the interest ends it as in libtorrent |
| A block message too short to be valid | waits for more of it | closes at once |
| A peer that has the metadata but did not say its size | can be asked for the first block twice at the same time | asked once |
| A peer's progress while we have no metadata | counted against the highest piece it has named: one that has only piece 3 is at 25% | 0 until the number of pieces is known |
| A very low rate limit | sends as little as 1 byte at a time | waits until 160 bytes or all that is left can go, since each packet costs 40 bytes of the limit |

`quick_requests` asks for more at first, for two metadata blocks at once, and has peers with nothing to do take over blocks that others are slow to send. [better.md](better.md) compares it with libtorrent, and `session/quick_tests.blood` holds both ways beside a recording.

The start gains nothing from it: from a magnet link to the first 5 MiB took 1.43 s with it and 1.42 s without on the harness's `goal` network with ten seeds, medians of 25 runs. Taking over does help when some peers freeze or are slow. Seconds for 48 MiB, medians of 7 to 9 runs in turns, on the network `near` (30 ms, 100 Mbit/s down, 20 Mbit/s from each seed):

| Seeds | without taking over | with it | libtorrent |
|---|---|---|---|
| 3, one freezes after 2 s | 18.4 | 9.7 | 16.7 |
| 10, one freezes after 2 s | 5.9 | 4.7 | 5.9 |
| 10, three with 1 Mbit/s | 5.5 | 4.8 | 5.0 |
| 10, all well | 4.7 | 4.6 | 4.9 |

libtorrent's times are from an earlier round of 7 runs. The price is blocks that come twice, since a peer may have sent one before our cancel reaches it: about 3 MB of these 50 with ten seeds, and 1.3 MB without taking over. That happens at the end of a download only, so it does not grow with the torrent.

libtorrent has eight errors that it never raises, and btorrent doesn't either: `invalid_blocks_per_piece`, `invalid_dont_have`, `invalid_hash_list`, `invalid_hash_piece`, `invalid_metadata_offset`, `invalid_metadata_request`, `invalid_metadata_size` and `invalid_slot_list`.

libtorrent gives each connection a receive buffer that grows and shrinks. Here a lane reads into one buffer for all of its connections, and a connection keeps only a message that is not all here. At most 1 KiB of memory stays after it.

## Hostile peers

A message may have 1 MiB, as in libtorrent, and its size and kind are checked before its body is waited for. Lists that a peer can make longer have limits. Four tests send random and broken messages. With `--release --guard`, three of them last ran 20,000 seeds and the fourth, which plays whole connections, 3,000.

## Speed

Measured on 4 virtual processors of an AMD EPYC, one thread. `blood bench -k wire.bench` gives btorrent's numbers. libtorrent's come from a program that is not included: a whole session with one peer on loopback that sends 20 million messages, by processor time.

| Message | libtorrent | btorrent |
|---|---|---|
| `have` of a piece already known | 187 ns | 1.7 ns |
| `cancel` | 181 ns | 35 to 43 ns |
| A 16 KiB block, from lease to last byte | not measured | 184 to 226 ns |

libtorrent's numbers include reading the socket, 2 and 6 ns by themselves, and everything its session does for a message. btorrent's are this part alone, without the lane, so they are no comparison of whole clients.

Whole clients were measured with libtorrent's own `connection_tester` at the other end, on loopback: 1 GB of a v1 torrent with pieces of 1 MiB in memory, `simple_client` of each, medians of 9 runs that took turns. The time runs until the client is idle again, so hashing counts.

| | libtorrent | btorrent |
|---|---|---|
| Sending, 1 connection | 1000 MB/s, 1.45 ms of processor time per MB | 1194 MB/s, 0.78 ms |
| Sending, 8 connections | 2128 MB/s, 0.92 ms | 2330 MB/s, 0.92 ms |
| Receiving, 1 connection | 977 MB/s, 2.13 ms | 1231 MB/s, 1.75 ms |
| Receiving, 8 connections | 1285 MB/s, 1.77 ms | 1677 MB/s, 1.50 ms |

With 8 connections btorrent received about 1% more than the torrent has, since blocks may come twice at the end. The speed counts them.

The script is not included. The tester shares the four processors with the client.

This part copies no payload. libtorrent copies each block from the receive buffer to a disk buffer.

An idle connection takes about 1,610 bytes, measured over 50,000 that each know half of 4,000 pieces. The socket and the lane's own record are not in that.
