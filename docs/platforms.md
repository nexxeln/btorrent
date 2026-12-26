# Linux, macOS and Windows

btorrent is made for Linux on x86-64. This is what has been shown on the others:

| System | Compiled | Linked | Run |
|---|---|---|---|
| macOS (`aarch64-apple-darwin`) | yes | yes, on a Mac | with Apple silicon, by hand on 25 December 2026 |
| Windows (`x86_64-pc-windows-msvc`) | yes | yes, against MinGW's libraries | in Wine, and on Windows Server 2025 by hand on 25 December 2026 |

`session/check/platform.sh` keeps it so, and CI runs it on Linux. A Linux and a Windows program take the same steps and must come to the same results: make a torrent, download it over TCP and uTP, rename and move it, start again from what was saved, check it, and upload it. A C program must also print there what it prints on libtorrent.

**The runs by hand** used the same program, `session/check/platform.blood`. Every step worked on both systems over TCP and uTP, with both sides on one machine, and the files matched.

**The tests on a Mac:** `session/check/macos.sh` runs them. On 25 December 2026, 2,612 of 2,615 passed in one run with commit 9138d31, three repairs before 0.1.1. The 13 tests that came with those repairs were run there by themselves with 0.1.1, and all passed. The three that failed in the whole run:

- "libtorrent's own Python tests pass on the module" fails because of `test_no_error`.
- "libtorrent's C example builds and runs unchanged" ended with an I/O error, and passed 3 of 3 times by itself. It fails there now and then. Why isn't known.
- "a piece that waits to be hashed while a move has the files is counted ..." found a counter at 0 instead of 1, and passed 3 of 3 times by itself. Why isn't known.

In a run on the day before, with commit 91de5c7, "a lane that stops closes its peers because the session is closing" failed once. The test closes a connection right after it opens it. If the system hasn't finished the handshake by then, the other side never sees the connection. Dropping the first packet on Linux makes the test fail the same way, and the lane still closes its peers rightly. Whether that was the cause on the Mac isn't proven.

What can't work there says so in the script's last lines, with the reason: names that are not UTF-8, which the disk refuses, tests that build their own network on Linux, system calls that macOS lacks, and two tests of libtorrent that leave macOS out themselves. Nothing runs on real macOS or Windows by itself, so only a new run by hand would notice when that breaks.

**The tests on Windows:** on 25 December 2026, 2,626 of 2,628 passed on Windows Server 2025 in one run with 0.1.1. The two that failed do so every time there:

- "lanes have one task at rest, one each under load, and one again after" runs out of time, because its download takes longer there. With 100 s it passed 2 of 2 times.
- "lanes with uTP peers share a task again once a download is slow" ends with four tasks. They didn't come back within 100 s either, at about 4.4 MB/s. 0.1.0 does the same. Why isn't known.

**A port that Windows denies** makes way for another. With a fifth of the ports held by another program, 80 of 80 sessions had a TCP port with commit 9138d31. With 0.1.0 it was 66 of 80.

**A disk that really stood still** for 5, 10 or 20 seconds didn't stop a download over uTP on Windows either: with commit 91de5c7, some fixes before 0.1.1, 16 of 16 went on, with at most 1.0 s without data afterwards. The numbers in [lane](lane.md#a-disk-that-stands-still) are from Linux.

In the runs with 0.1.0, 18 of those that passed said that they, or a part of them, can't run on Windows, each with its reason. Six need a Unix shell for the C library and the Python module. The Python module's own tests were run by hand instead, and 537 of 537 passed, with 24 left out. The C program that `session/check/platform.sh` runs in Wine was run on Windows Server 2025 too, and printed the same as on libtorrent. Others test what Windows doesn't have, such as a filter that picks a socket for a uTP packet, a port shared between lanes, a limit on unsent bytes, and a mark for files that can be run.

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
