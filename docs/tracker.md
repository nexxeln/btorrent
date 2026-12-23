# Trackers

`tracker/` decides when each tracker is asked and speaks to it over HTTP and UDP. This page is for people who call it from the session.

Nothing here opens a socket or reads a clock. Every call takes the time in nanoseconds and adds to a list of things to do. Carry them out in order.

- An `Announcer` belongs to one torrent. It holds the tracker list and decides whom to ask and when.
- A `Manager` belongs to the session. It carries requests out for every torrent, and shares UDP connections between them.

## In the session

`session/trackers.blood` joins the two for `Session`. It holds an `Announcer` for each torrent, the `Manager`, and the `b.http.Fetches` that carries HTTP requests.

- Calls such as `add_tracker` only note what has to be done. `Trackers.run`, `ready` and `found` do it, on each turn of the session's loop.
- A torrent announces while the lanes have it, which is after its files were checked, or while it has no metadata. `run` compares every torrent with what it last told its trackers, so no other code has to say when one starts, completes or stops.
- UDP packets go out through lane 0, from the port that uTP uses. A listen socket counts once the lanes have said whether both its TCP and its UDP port opened.
- Up to four tasks beside the lanes look host names up, and only while names wait. An idle session with 4 lanes has 8 threads with the program's own, where it had 9 to 12 while those four stayed. The system cannot be interrupted at it, so when its name server does not answer, `Lanes.run` ends only after the system gives up.
- While the session may contact nobody, `silence` closes every connection, drops every request and sends no goodbye. The same goes for one torrent with `hush`, when it is only for I2P.
- `Session.stop` waits for the goodbyes, for at most `stop_tracker_timeout` seconds. As in libtorrent, a tracker that is just being asked something is not told that we stop.
- HTTPS trackers of an SSL torrent are checked against the torrent's own certificate and nothing else; [tls](tls.md) has the rules. They are told the SSL port. WebSocket trackers are asked by lane 0; see [rtc](rtc.md).
- The IP filter is `Trackers.filter`. Nothing sets it yet.

## One announce, start to end

1. `Announcer.start(urgent, moment, mut events)` gives an `Event.Ask` for each request. `Moment` holds the time, the torrent's `Progress`, the listen sockets and `Rules.of(settings)`.
2. Give each request to `Manager.ask`. It gives back `Action`s.
3. The manager ends each request with one `Answered`, `Scraped` or `Failed`. Give it to the `Announcer` of `request.torrent`, through `answered`, `scraped` or `failed`. These can ask for more.

`Warned` comes before the answer it belongs to, and goes to `warned`.

Call `Announcer.due` and `Manager.tick` when their `next_deadline` passes. Ask for it again after every call, because any call can change it.

| Event | Do this |
| --- | --- |
| `Ask` | `Manager.ask` |
| `Post` | post the alert if the mask lets it through |
| `Answer` | post the alert whatever the mask says, because the caller asked for it |
| `Peers`, `I2pPeers`, `I2pNamed` | add the peers |
| `Named` | look the host up, then add what it resolves to |
| `External` | count it as a vote for our own address |
| `Counts` | keep it for the torrent's status and resume data |

| Action | Do this | Then call |
| --- | --- | --- |
| `Resolve` | look the host up. `cached_only` means not to wait for a name server | `resolved` or `resolve_failed` |
| `Fetch` | run it with `b.http.Fetches`, or with a `b.http.Client` of your own | `fetched` or `fetch_failed` |
| `Cancel` | stop that fetch | nothing |
| `Send` | send the packet from the socket with this id | `send_failed` if it fails |
| `SendNamed` | send it through the SOCKS5 proxy, which looks the host up | `send_failed` if it fails |
| `Signal` | give it to the WebSocket trackers in `rtc/`. Their answers go straight to the `Announcer` | nothing |

`Manager.packet` takes what arrives on a UDP socket. It answers false when the packet is not from a tracker, so that the DHT or uTP can have it.

**The IP filter is yours to apply.** `resolved` and `screen` take it as `allowed`. For a `Fetch`, pass `screen` what each host resolves to, and also the address of every `Connect`. A host written as a number is never looked up, and a server can redirect to one. The `screen` of `b.http.Fetches` gets all of these.

## The rest of a torrent's life

- `completed` when the last piece arrives. `set_complete_sent` instead when the torrent was complete from the start.
- `stop` when it pauses or leaves. Keep carrying out the actions for up to `stop_tracker_timeout` seconds.
- `sockets_changed` when a listen socket comes or goes, and `set_traits` when the metadata arrives.
- `allow(false)` keeps a torrent silent while the queue has no room for it.
- To pause the whole session, call `Manager.abort`, then `stop` for each torrent.
- `add`, `replace`, `reannounce`, `scrape`, `status`, `trackers` and `current_tracker` are what `Session` offers under the same names.

## Automatic scrapes

Paused torrents that the queue manages are scraped in turn, so that it knows which to start next. Keep one `ScrapeTurns` for the session and call `tick` once a second. It answers with the place of the torrent to scrape in your list of them. The first scrape comes after 180 seconds, as in libtorrent.

## Trackers from peers

`Exchange` lets the peers of a public torrent tell each other of trackers (BEP 28, `lt_tex`). libtorrent removed this in 2016, although its list of features still names it. The peer protocol does not carry it yet. Leave it off by default: it lets strangers choose addresses for us to contact.

- Keep one `Exchange` for each torrent, and an `ExchangePeer` for each peer that names `lt_tex` in its extension handshake.
- `refresh` picks up new trackers. `hash` goes into our handshake as `tr`.
- `message` gives what to send a peer when its `next_deadline` passes. `received` takes what a peer sent.
- A torrent takes at most 50 trackers from its peers. They come after all others and are not asked again once they fail.
- Private torrents take no part, nor do torrents without metadata. Trackers with a login are not passed on. Addresses of local networks are refused, but a name can still lead to one.

## Asking more trackers when the first stay silent

libtorrent waits for one tracker to fail before it asks the next. A silent tracker takes 10 seconds over UDP and 30 over HTTP to fail, so a few of them hold up the first peers for a minute or more.

btorrent starts the same way. When no tracker has answered after `tracker_race_delay` (500 ms), it asks the next one too. It doubles the number it is waiting for every 250 ms, up to 32, until one answers.

- Private torrents never do this. Their trackers are asked strictly in order.
- No tracker is asked before the time it set.
- When the torrent stops, every tracker that heard it start is told.
- 0 turns it off, and leaves libtorrent's order.

The setting is btorrent's own. It comes after all of libtorrent's in `Settings.names()`.

### Time to the first peers

The dead trackers come first, each in a tier of its own, and one working tracker comes last. Times are in milliseconds, lowest and highest of three runs. libtorrent behind 30 silent trackers ran once.

| Dead trackers | btorrent | libtorrent | btorrent, asking all | libtorrent, asking all |
| --- | --- | --- | --- | --- |
| none | 1.4 to 2.4 | 1.7 to 5.2 | | |
| 1 silent, HTTP | 502 to 503 | 30,002 to 30,003 | | |
| 3 silent, HTTP | 752 to 754 | 90,004 to 90,010 | 1.5 to 2.9 | 2.0 to 2.3 |
| 30 silent, HTTP | 1,509 to 1,526 | 900,022 | 8.9 to 15.4 | 8.2 to 17.0 |
| 1 silent, UDP | 502 to 504 | 10,001 to 10,002 | | |
| 3 silent, UDP | 752 to 754 | 30,002 to 30,005 | | |
| 3 that refuse connections | 1.5 to 5.7 | 1.7 to 3.4 | | |
| 3 whose names do not exist | 3.5 to 11.0 | 5.9 to 9.2 | | |

"Asking all" means `announce_to_all_tiers` and `announce_to_all_trackers`, which are off by default in both. They are faster than waiting half a second, and every tracker then gets every announce.

Measured on 23 December 2026 with libtorrent 2.1.2, built for release, on 4 virtual processors (AMD EPYC). Both ran as programs with real sockets against the same trackers on the same machine, so these times leave out the network. libtorrent's runs of 10 seconds and more ran side by side. btorrent's program drives `Announcer` and `Manager` directly, because the session did not announce yet. The programs are not in this repository. The command was `run.sh <btorrent|libtorrent> <dead trackers> <http|udp|dns|refuse> <seconds> <port>`.

## When a packet to a UDP tracker gets lost

libtorrent sends a connect or an announce once. If it or the answer gets lost, the request fails after 10 seconds, the tracker is left alone for 30 more, and a download from a magnet stands still for all of them. BEP 15 has clients wait 15 seconds before they send again.

btorrent sends the same packet again after 1 second and after 3, with the same transaction number, so a tracker can tell that it is the same request. The 10 and 30 seconds stay. `udp_tracker_resend_delay` sets the first of the two in milliseconds, and the second is three times as long. 0 brings back libtorrent's timing.

- A tracker that let a request run out gets every packet once, until it answers again.
- Scrapes and `stopped` are sent once.
- `completed` is sent once as well, though the connect before it may go again. When only the answer gets lost, a tracker that does not compare requests could count two downloads. Any other announce only tells the tracker again that the same peer is there.
- The first answer counts. A later one belongs to no request any more, and is ignored.
- A tracker that needs more than a second to answer gets each packet two or three times.

On a line with a round trip of 100 ms and 0.5% loss each way, 13 of 270 starts from a magnet stood still like this. The 12 with a capture had all lost a tracker's packet or its answer.

## Where it differs from libtorrent

- A tracker's `retry in` (BEP 31) is followed, including `never`.
- An HTTP answer longer than `tracker_maximum_response_length` is refused, as one over `max_http_recv_buffer_size` is. libtorrent 2.1.2 has the first setting and never reads it.
- A lost packet to a UDP tracker is sent again after 1 and 3 seconds, as described above.
- When a UDP tracker has several addresses, the next is tried after `tracker_address_delay` (250 ms) instead of after a timeout. 0 brings back libtorrent's way.
- A tracker's own words in a UDP error reach the alert.
- Through SOCKS5, UDP connections are kept for each host name. libtorrent keeps one for all of them.
- An address that cannot be read fails at once. libtorrent puts it in the queue first.

A torrent has at most 2,048 trackers.
