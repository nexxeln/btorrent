# nat and device

## device: the system calls std lacks

`btorrent.device.Device` is a service with two layers. `Device.None` moves datagrams one at a time through `std.sys.Net` and refuses everything else with `ENOTSUP`. `Device.Live` makes the real calls; provide the bundle `btorrent.device.System` to use it. It works on Linux. On other systems binding, lists and most options answer `ENOTSUP`, and datagrams go one at a time.

No address crosses the service: it takes borrowed descriptors, byte slices and plain values. No call waits.

### Binding to an interface

Call `Device.bind_to(fd, "tun0")` right after `std.sys.Net.socket`, before `bind` and `connect_fd`. **When it fails, close the socket.** Without the binding, the routing table may send packets another way.

What the kernel does with a bound socket, for UDP and TCP over IPv4 and IPv6 (`device/check/run.sh` measures it with a second interface that could carry the traffic, and an independent packet capture on both):

| The interface | Sending |
|---|---|
| is up | leaves through it |
| is up, without a route | IPv4 leaves through it anyway, IPv6 fails with `ENETUNREACH` |
| is down | fails with `ENETUNREACH` |
| is gone | IPv4 fails with `ENODEV`, IPv6 with `ENETUNREACH`; new sockets fail to bind |
| is replaced by one of the same name | old sockets keep failing; new ones work |

In no case did a packet leave through the other interface. The last line means that a session has to open its sockets again when an interface comes back.

**Binding to an interface is not full VPN protection without `dns_servers`.** It covers the sockets this library opens, and the system's resolver isn't one of them: it asks over whatever route the system picks. So the names of trackers and web seeds can still leave outside the VPN, as with libtorrent. With `dns_servers` set to the VPN's DNS server, btorrent asks that one itself, over `outgoing_interfaces`, and never the system. See [http](http.md).

### Many datagrams in one call

- `send_segments` and `receive_segments` move up to 64 datagrams of one peer in one call, with the kernel's UDP segmentation. Turn on `coalesce` to receive them joined.
- `send_batch` and `receive_batch` move up to 64 datagrams of any peers.

### One UDP port, several sockets

`steer_utp(fd, n)` goes with `reuse_port`: `n` sockets share one port, and the kernel gives each uTP packet to socket `id % n`, in the order they were bound. A SYN counts as its id plus one, because that is the id the connection will have on our side. Everything else, DHT and tracker answers included, goes to the first socket. So a lane that picks ids with `id % n == lane` gets all packets of its connections, and none has to be passed on. When a socket of the group closes, the last one takes its place: open the whole group again then.

### The C functions, and why

| Function | For |
|---|---|
| `setsockopt`, `getsockopt` | binding to an interface and reading it back, multicast, the filter that steers uTP, the other options |
| `getpeername` | who connected to us: `std` has it only for IPv4 and without the port |
| `getsockname` | our own address on a connection: `std` has only the port |
| `sendmsg`, `recvmsg` | segments: the segment size travels in a control message |
| `sendmmsg`, `recvmmsg` | batches |
| `listen` | a listener bound to an interface: `std.sys.Net.listen` binds the address before anyone can reach the socket |
| `socket`, `bind`, `send`, `recv` | the kernel's interface and route lists, and its notices, over netlink |
| `memset` | called over no bytes, it answers the pointer it was given; that puts an address in a message header without `std.Unsafe` |

## nat

`btorrent.nat` opens no socket and reads no clock. Each part takes packets and the time, and puts what should happen into a list its caller owns. Call `tick` at `next_deadline`.

### Which addresses to listen on

`Session.listen` does all of this, and again when an address comes or goes. `session/check/vpn.sh` takes an interface down, removes it and puts a new one in its place under a running session, and watches both ways out.

1. `parse_listen_interfaces(text, mut bad)` reads the `listen_interfaces` setting.
2. `listen_endpoints(wanted, interfaces, routes)` turns it into one `ListenEndpoint` for each address, from `Device.interfaces` and `Device.routes`. `0.0.0.0` and `[::]` stand for all addresses of their family. With a proxy for peer connections, use `proxy_endpoint` instead.
3. `partition(mut wanted, open)` says which open sockets stay, and leaves in `wanted` what has to be opened. Close the others first.

- **`must_bind`** is set when the setting names an interface. If `Device.bind_to` fails for such an address, close the socket and don't use the address. Without `must_bind` we found the interface ourselves, and a failed binding is no reason to stop.
- An interface that isn't there gives no address at all. It does not fall back to another one.
- **`local`** means no internet route leads there. Such an address gets no port mapping, and trackers and the DHT don't hear of it.

Do all of this again when `Device.addresses_changed` says so, and when an interface comes back. **A route counts as a change too:** a VPN sets the address first and the route after it, and only the route makes the address one for the internet. After a new route the session looks one second later, so that a route that is replaced closes nothing. **An address may not be ready:** the session tries one that can't be bound yet again every second, five times, and says once that it failed.

### In a session

`session/gates.blood` holds the sockets and `session/mapping.blood` does what they say. Each open listener has a gate, with one `Natpmp`, one `Upnp` and one `Lsd`. A gate opens once a lane has the listener's ports, so nobody is told of a port that isn't ours.

- **Nothing leaves by a forbidden way.** The gate's sockets are bound like the listener's own, and there is no gate while the session is offline or for an address that `outgoing_interfaces` leaves out. `session/check/vpn.sh` watches this too, also with a proxy set.
- **A mapped port is the one others hear of.** `Session.listen_port` and trackers get the router's port, NAT-PMP's before UPnP's. The router's word on our address counts as a vote.
- **A listener that goes** has its mappings removed. The session waits for that when it stops, as long as for trackers.
- **Not on loopback.** There is no router there. libtorrent does announce torrents there; here two sessions on one machine need another address to find each other.
- `Session.add_port_mapping` and `delete_port_mapping` are for ports of the program's own, `announce_to_lsd` announces a torrent at once, and `reopen_network_sockets` looks at the listen addresses again.

`session/check/nat.sh` has a session map its ports on miniupnpd with PCP and with UPnP, connects through them, and has two sessions on one network find each other.

### Mapping ports

`Natpmp` speaks PCP, and NAT-PMP when the router knows no PCP. `Upnp` speaks both versions of UPnP. Make one of each for a listen address, except when the address is `local`, goes through a proxy, or is IPv6 and private. UPnP is for IPv4 only.

- **NAT-PMP and PCP.** The router is the `natpmp_gateway` setting when it is there, else `nat.gateway`. One mapping is asked for at a time. A request goes out nine times, first after 250 ms and then ever later, and again after two hours. The socket is bound to our own address.
- **UPnP.** Needs two sockets: one bound to our address, and one in the group `SSDP_GROUP` on `SSDP_PORT`. `.Search` goes out from both. `.Http` steps are for the connection to that router, which leaves from our own address and never through a proxy.
- Both renew at three quarters of the lease.
- After `close`, carry on until `.Closed`. The routers are dropping the ports then.
- An address in `.Mapped` is a vote of kind `VOTE_ROUTER`.

A router's answers are not trusted. At most 50 routers and 50 mappings are kept, a description is at most 2 MB, and a router can't send us to this machine, to a link-local address or to a group.

### Local discovery

One `Lsd` goes with each listen address that isn't a proxy's. Its socket is bound to `LSD_PORT` with `reuse_address` and has joined `Lsd.group`. It hears only its own network. `LsdTurns` says which torrent is announced next: each once in `local_service_announce_interval`, new ones first. Never announce a private torrent, and don't add local peers to one.

### Our address on the internet

`AddressVote` keeps one opinion for each listen address. Peers, trackers, DHT nodes and routers cast votes; `cast` answers true when the address changed.

### Against libtorrent

`nat/check/run.sh` maps ports on miniupnpd, a real router, in network namespaces, and connects through them. With `LIBTORRENT` set it has libtorrent do the same. `nat/check/lsd.sh` has libtorrent and `Lsd` find each other. `nat/recorded_tests.blood` replays what libtorrent sent to routers: ours sends the same NAT-PMP and PCP packets and the same UPnP requests, though it may ask a NAT-PMP router for its address at another moment.

Left out on purpose:

| libtorrent | here |
|---|---|
| One malformed NAT-PMP packet stops all further mapping | It is ignored |
| A NAT-PMP mapping deleted while its request is unanswered stays open on the router | It is removed once the answer comes |
| A NAT-PMP mapping the router refused is dropped | It is asked for again after two hours |
| A UPnP mapping deleted before a router was found is still made later | It is dropped |
| UPnP deletions are lost when a mapping's answer arrives during close | They are sent |
| A UPnP deletion that worked is reported as "unknown UPnP error (-1)" | It is reported as `.Unmapped` |

Kept: libtorrent means to let each voter bring up only one new address, but never records who did, so the limit does nothing. The same is true here. Making it work could shut out a real new address.
