# Linux, macOS and Windows

btorrent is made for Linux on x86-64. This is what has been shown on the others:

| System | Compiled | Linked | Run |
|---|---|---|---|
| macOS (`aarch64-apple-darwin`) | yes | yes, on a Mac | on macOS 26.6.2 with Apple silicon, by hand on 23 December 2026 |
| Windows (`x86_64-pc-windows-msvc`) | yes | yes, against MinGW's libraries | in Wine, and on Windows Server 2025 by hand on 24 December 2026 |

`session/check/platform.sh` keeps it so, and CI runs it on Linux. A Linux and a Windows program take the same steps and must come to the same results: make a torrent, download it over TCP and uTP, rename and move it, start again from what was saved, check it, and upload it. A C program must also print there what it prints on libtorrent.

**The runs by hand** used the same program, `session/check/platform.blood`. Every step worked on both systems over TCP and uTP, with both sides on one machine, and the files matched.

**The tests on a Mac:** `session/check/macos.sh` runs them. On 24 December 2026 they ran twice on macOS 26.6.2 with 0.1.0: 2,575 and 2,576 of 2,580 passed. These failed in one of the runs or in both:

- Three tests that look at how uTP behaves in real time, such as "over a wide way uTP sends every packet once". They pass by themselves.
- "a reader who jumps twice waits no longer for a web server than with libtorrent" waited too long. An earlier version failed it in 4 of 15 runs.
- "libtorrent's own Python tests pass on the module": `test_no_error` expects Linux's words for "no error", and in one run another test took longer than its 120 seconds.
- "num_blocks_hashed counts every block that was hashed ..." counted wrongly, as on Windows.
- "libtorrent's C example builds and runs unchanged" ended with an I/O error in one run, probably because its time ran out.

What can't work there says so in the script's last lines, with the reason: names that are not UTF-8, which the disk refuses, tests that build their own network on Linux, system calls that macOS lacks, and two tests of libtorrent that leave macOS out themselves. Nothing runs on real macOS or Windows by itself, so only a new run by hand would notice when that breaks.

**The tests on Windows** ran twice on Windows Server 2025 on 24 December 2026 with 0.1.0, as an administrator: 2,578 and 2,576 of 2,580 passed. Two failed both times, and two more in the second run:

- "lanes have one task at rest, one each under load, and one again after" gives its download 20 seconds, and there it took longer. With more time the lanes did what they should.
- "num_blocks_hashed counts every block that was hashed ..." finds 65 blocks of a hybrid torrent where 42 are expected. 23 of them were read back from the disk and hashed again.
- "a session lives through settings that change all the time" and "every kind of torrent downloads when half of it is on the disk" ran out of time in the second run. Both wait for ever when Windows denies the session its TCP port, so that is probably what happened. Such a session takes no TCP connections, but still downloads.

18 of those that passed say that they, or a part of them, can't run on Windows, each with its reason. Six need a Unix shell for the C library and the Python module. The Python module's own tests were run by hand instead, and 537 of 537 passed, with 24 left out. The C program that `session/check/platform.sh` runs in Wine was run on Windows Server 2025 too, and printed the same as on libtorrent. Others test what Windows doesn't have, such as a filter that picks a socket for a uTP packet, a port shared between lanes, a limit on unsent bytes, and a mark for files that can be run.

Compiling alone is not enough for Windows. Blood accepts a call to a C function that Windows does not have, and only linking finds it.

## What is different outside Linux

- **On Windows an interface is named as libtorrent names it,** `{GUID}`. `Device.interfaces` gives that name with the one people see, `friendly_name`. A session tied to an interface sets `IP_UNICAST_IF` or `IPV6_UNICAST_IF` and also binds each socket to an address there. `session/check/vpn_windows.ps1` is the check that nothing leaves by another one, and it passed on Windows Server 2025 on 23 December 2026. Wine can't show it, because Linux sends from an address through any interface.
- **On Windows the session looks for new addresses and routes** every five seconds, because nothing tells it of them.
- **On Windows several connections can leave from the one port in `outgoing_port`,** as on Linux and macOS. For that the port is shared, so another program can use it too. Ports the session listens on stay its own.
- **Joined sends and receives** are Linux only.
- **Peers that connect in are all on one lane.** Windows gives an address to one socket, so only the first lane listens for TCP. macOS lets all lanes listen, but gives every connection to the one that listened last.
- **All lanes share one UDP socket on macOS and Windows.** The first lane reads it and hands the others what is theirs.
- **The rest of the shared task saves processor time on Windows over TCP, not over uTP** ([lanes](lane.md)). A download at 3 MB/s took 3.1% of a processor with it and 5.0% without over TCP, and about 5.9% and 5.8% over uTP.
- **On Windows a lane without work wakes once a second,** because Blood can lose a wake-up there ([better](better.md), "Open").
- **Checking a file changes its access time on macOS,** which has no way to leave it alone.
- **Paths that are not UTF-8** work on Linux only.
- **Folders are found by their path,** not by an open handle. Links are refused as on Linux, but a program that swaps a folder for a link at the right moment is not noticed.
- **Names are changed on Windows as libtorrent changes them:** the characters Windows bars become `_`, and dots and spaces at the end go away. A torrent made on Linux can therefore have other file names there. With `ascii_names`, a name that would end in a dot ends in `_`.
- **`NUL`, `COM1.txt` and the like are files on Windows too,** never devices.
- **Windows writes the traffic class** of `peer_dscp` into IPv4 packets only where an administrator lets programs set it, and into IPv6 packets never.
- **`send_not_sent_low_watermark` does nothing on Windows,** which has no such limit. libtorrent sets none there either.
- **A refused connection is known after two seconds on Windows.** It tries again by itself before it says so.
- **`no_atime_storage` works on Linux only,** as in libtorrent.
- **Links that a torrent contains are made on Windows where Windows allows it:** for administrators, and for everyone while the developer mode is on. Elsewhere they are left out, as libtorrent always does there. Both ways were tried on Windows Server 2025, as an administrator and as a normal user, but not the developer mode.
- **macOS may keep a program out of the local network.** On one Mac, sending to a multicast group failed with "No route to host" for a normal user and worked as root. It looks like the system's permission for the local network, which an app has to ask its user for. Without it, local discovery and UPnP find nobody.
