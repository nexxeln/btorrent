// seed <torrent> <folder> <port> [<peer's port>]: a libtorrent session that serves one torrent on
// 127.0.0.1 for ten minutes, and dials the peer if one is given. docs/tools.md says what for.
#include <libtorrent/session.hpp>
#include <libtorrent/load_torrent.hpp>
#include <libtorrent/alert_types.hpp>
#include <iostream>
#include <thread>
int main(int, char* argv[]) {
  lt::settings_pack p;
  for (auto s : {lt::settings_pack::enable_dht, lt::settings_pack::enable_lsd, lt::settings_pack::enable_upnp, lt::settings_pack::enable_natpmp}) p.set_bool(s, false);
  p.set_str(lt::settings_pack::listen_interfaces, std::string("127.0.0.1:") + argv[3]);
  p.set_bool(lt::settings_pack::allow_multiple_connections_per_ip, true);
  lt::session s(p);
  auto a = lt::load_torrent_file(argv[1]); a.save_path = argv[2];
  a.flags &= ~(lt::torrent_flags::paused | lt::torrent_flags::auto_managed);
  auto h = s.add_torrent(a);
  if (argv[4]) for (int i = 0; i < 100; ++i) { h.connect_peer({lt::make_address_v4("127.0.0.1"), std::uint16_t(std::stoi(argv[4]))}); std::this_thread::sleep_for(std::chrono::milliseconds(300)); }
  std::this_thread::sleep_for(std::chrono::seconds(600));
}
