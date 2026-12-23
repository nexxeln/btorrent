# btorrent

A BitTorrent library in Blood: a complete rewrite of libtorrent 2.1.2. It has no C or C++ in it, and a program that uses
it can be one static file.

It speaks TCP, uTP and WebRTC, v1, v2 and hybrid torrents, magnet links, the DHT, trackers, web seeds, encryption, SSL
torrents, proxies and I2P.

**This is an early version, kept because torrential 0.9.0 is built with it.** The newest one is on the branch `main`, with
more pages about how it works. Comments that name other pages of `docs/` mean those. Blood itself is pre-alpha, and nobody
has audited its TLS.

**It isn't finished.** `parity/` lists every public name, setting, alert and test of libtorrent 2.1.2, and says which
of them btorrent has and what proves it:

```
blood build btorrent.parity.main -o .blood/parity && .blood/parity
```

## Use it

`tools/download.blood` is a whole program that downloads a torrent file or magnet link. This is its main part:

```blood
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

`btorrent.device.System` stands for the system calls that Blood's standard library doesn't have. All of them are in
`device/`.

## Read more

- [Coming from libtorrent](docs/from-libtorrent.md): what each of its calls is here
- [The Python module and the C interface](docs/bindings.md), which programs for libtorrent can use as they are

`./check.sh` runs every test.

## License

MIT. Parts follow libtorrent's code closely, so its BSD license is in `THIRD-PARTY-NOTICES`.
