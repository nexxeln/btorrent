# Coming from libtorrent

What each call of `lt::session` and `lt::torrent_handle` is here. The parity list has the rest: a row in
`parity/rows/` for every public name of libtorrent 2.1.2, with a note where ours is called something else. What
btorrent does differently is in [better.md](better.md).

## What is different

- **One task owns the `Session`.** Its calls take `mut`, so the compiler keeps two tasks from using it at once. Other
  tasks send the owner what they want over a channel, and `Session.waker` ends its wait.
- **Nothing moves unless a task is inside `wait_alerts`.** libtorrent has a thread for that. Here the program's own loop
  does it, and `Lanes.run` moves the bytes in tasks beside it.
- **A torrent is a `TorrentId`,** a number that is never used again. There is no handle that can go stale: a call for a
  torrent that is gone fails with `UnknownTorrent`.
- **Calls never wait.** What takes time comes as an `Alert`. `status`, `peers` and the like answer at once.
- **A new torrent starts paused and managed by the queue,** as in libtorrent, and the queue starts it. Without the
  queue, set `flags.paused` and `flags.auto_managed` to false.
- **Settings are a plain struct** with libtorrent's names and defaults. btorrent is faster or stricter in a few places,
  and `Settings.like_libtorrent` has them go as in libtorrent.

## The session

| libtorrent | Here |
|---|---|
| `session(params)` | `btorrent.start(Config { settings, state })`, which gives the `Session` and its `Lanes` |
| `~session`, `abort` | `Session.stop` |
| `add_torrent`, `async_add_torrent` | `Session.add`, which gives the `TorrentId` and whether it was there already |
| `find_torrent`, `get_torrents` | `Session.find`, `Session.torrents` |
| `remove_torrent` | `Session.remove(id, delete_files)`; `delete_partfile` is `Session.remove_with_part_file` |
| `wait_for_alert`, `pop_alerts`, `set_alert_notify` | `Session.wait_alerts`; `Session.waker` ends the wait from another task |
| `apply_settings`, `get_settings` | `Session.apply`, `Session.settings` |
| `session_state`, `session_params` | `Session.save_state`; `SessionState.read` and `write` for the parts of it |
| `pause`, `resume`, `is_paused` | `Session.pause_session`, `resume_session`, `is_paused`; `Config.paused` |
| `post_session_stats`, `post_dht_stats`, `post_torrent_updates` | `Session.post_counters`, `post_dht_stats`, `post_updates` |
| `get_torrent_status`, `refresh_torrent_status` | `Session.torrents` and `Session.status` |
| `listen_port`, `ssl_listen_port`, `is_listening` | `Session.listen_port`, which is 0 while nothing listens; `Session.ssl_listen_port` |
| `reopen_network_sockets` | the same name |
| `add_port_mapping`, `delete_port_mapping` | the same names |
| `set_ip_filter`, `get_ip_filter`, `set_port_filter` | `Session.set_ip_filter`, `ip_filter`, `set_port_filter` |
| `create_peer_class`, `delete_peer_class`, `set_peer_class` | the same names; `get_peer_class` is `Session.peer_class` |
| `set_peer_class_filter`, `set_peer_class_type_filter` | the same names, and `Session.peer_class_filter`, `peer_class_type_filter` to read them |
| `is_dht_running`, `add_dht_node`, `dht_announce`, `dht_get_peers` | the same names |
| `dht_get_item`, `dht_put_item` | the same names; signed ones are `dht_get_signed_item`, `dht_put_signed_item` and `dht_put_presigned_item` |
| `dht_live_nodes`, `dht_sample_infohashes`, `dht_direct_request` | the same names |
| `set_dht_state` | `Config.state` |
| `set_dht_storage` | `Config.own_dht_store`, then `Session.serve_dht_store` after each `wait_alerts` |
| `disk_io_constructor` | the program's own `std.sys.Fs` around `btorrent.start` |
| `add_extension` | `Session.add_extension` for messages; the calls that start with `take_`, `answer_` and `hear_` for what else a plugin does |
| `get_context`, `native_handle` | nothing: there is no inside to hand out |

## A torrent

Every call takes the `TorrentId` first.

| libtorrent | Here |
|---|---|
| `add_torrent_params` | `AddTorrent`, from `AddTorrent.from_torrent`, `from_magnet`, `from_resume_data` or `btorrent.load_torrent` |
| `status`, `post_status` | `Session.status`, which always has every field; `Session.post_updates` |
| `flags`, `set_flags`, `unset_flags` | `TorrentStatus.flags`, `Session.set_flags` with all of them. `upload_mode` that a full disk turned on is `TorrentStatus.disk_full`, and turning it off is `Session.try_disk_again` |
| `pause`, `graceful_pause`, `resume` | `Session.pause`, `pause_gracefully`, `resume` |
| `force_recheck`, `clear_error`, `flush_cache` | `Session.recheck`, `clear_error`, `flush_cache` |
| `save_resume_data`, `need_save_resume_data` | `Session.save_resume_data(id, SaveIf, info)`, `TorrentStatus.needs_save`. `info: true` is `save_info_dict`: without it, the data loads like a magnet link |
| `get_peer_info`, `post_peer_info` | `Session.peers`, `post_peers` |
| `connect_peer`, `clear_peers` | the same names |
| `get_download_queue`, `post_download_queue` | `Session.downloading_pieces`, `post_downloading_pieces` |
| `file_progress`, `file_status`, `piece_availability` and their `post_` forms | the same names |
| `have_piece` | `TorrentStatus.pieces.has` |
| `read_piece`, `add_piece` | the same names |
| `set_piece_deadline`, `reset_piece_deadline`, `clear_piece_deadlines` | `Session.set_piece_deadline` in nanoseconds, `clear_piece_deadline`, `clear_piece_deadlines`. `alert_when_available` is `read: true` |
| nothing | `Session.want_range`: what a player needs of a file now, in one call |
| `set_sequential_range` | the same name, and `Session.set_sequential_from` |
| `piece_priority`, `prioritize_pieces`, `get_piece_priorities` | `Session.piece_priority`, `set_piece_priorities`, `piece_priorities` |
| `file_priority`, `prioritize_files`, `get_file_priorities` | `Session.set_file_priority`, `set_file_priorities`, `file_priorities` |
| `move_storage`, `rename_file` | the same names |
| `get_renamed_files` | `TorrentStatus.renamed_files` |
| `trackers`, `add_tracker`, `replace_trackers`, `post_trackers` | the same names |
| `force_reannounce`, `scrape_tracker`, `force_dht_announce`, `force_lsd_announce` | `Session.reannounce`, `scrape`, `announce_to_dht`, `announce_to_lsd` |
| `url_seeds`, `add_url_seed`, `remove_url_seed` | `Session.web_seeds`, `add_web_seed`, `remove_web_seed` |
| `set_upload_limit`, `set_download_limit` | `Session.set_limits` in bytes per second; 0 is no limit |
| `set_max_uploads`, `set_max_connections` | `Session.set_peer_limits` |
| `queue_position`, `queue_position_up`, `down`, `top`, `bottom`, `set` | `Session.queue_position`, `queue_up`, `queue_down`, `queue_top`, `queue_bottom`, `set_queue_position` |
| `torrent_file` | `Session.metainfo`, a torrent file's bytes once every v2 piece layer is here; `Session.layout` for the files, `info_dictionary` for the raw dictionary |
| `set_metadata`, `piece_layers` | the same names |
| `info_hashes` | `Session.info_hash` |
| `set_ssl_certificate`, `set_ssl_certificate_buffer` | the same names |
| `userdata` | the program's own map by `TorrentId` |
| `is_valid`, `in_session` | any call: it fails for a torrent that is gone |
