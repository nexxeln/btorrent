// Real libtorrent doing what main.blood and lsd.blood do, for run.sh and lsd.sh.
// c++ -std=c++17 reference.cpp $(pkg-config --cflags --libs libtorrent-rasterbar) -o reference
#include <libtorrent/add_torrent_params.hpp>
#include <libtorrent/alert_types.hpp>
#include <libtorrent/magnet_uri.hpp>
#include <libtorrent/session.hpp>
#include <libtorrent/session_params.hpp>
#include <iostream>
#include <string>

int main(int, char** argv) {
  namespace lt = libtorrent;
  std::string const mode = argv[1];
  lt::settings_pack p;
  p.set_str(lt::settings_pack::listen_interfaces, std::string(argv[2]) + ":6881");
  p.set_bool(lt::settings_pack::enable_upnp, mode == "upnp");
  p.set_bool(lt::settings_pack::enable_natpmp, mode == "natpmp");
  p.set_bool(lt::settings_pack::enable_lsd, mode == "lsd");
  p.set_bool(lt::settings_pack::enable_dht, false);
  p.set_int(lt::settings_pack::alert_mask, lt::alert_category::all);
  auto s = std::make_unique<lt::session>(p);
  if (mode == "lsd") {
    auto t = lt::parse_magnet_uri(std::string("magnet:?xt=urn:btih:") + argv[3]);
    t.save_path = "/tmp";
    s->add_torrent(t);
  }
  int mapped = 0;
  for (int i = 0; i < (mode == "lsd" ? 75 : 150) && mapped < 2; ++i) {
    s->wait_for_alert(std::chrono::milliseconds(100));
    std::vector<lt::alert*> alerts;
    s->pop_alerts(&alerts);
    for (auto* a : alerts) {
      if (lt::alert_cast<lt::portmap_alert>(a)) ++mapped;
      if (auto* p = lt::alert_cast<lt::lsd_peer_alert>(a)) std::cout << "peer " << p->message() << std::endl;
      if (mode == "lsd" && lt::alert_cast<lt::log_alert>(a) && a->message().find("LSD") != std::string::npos) std::cout << "  " << a->message() << std::endl;
      if (lt::alert_cast<lt::portmap_alert>(a) || lt::alert_cast<lt::portmap_error_alert>(a) || lt::alert_cast<lt::external_ip_alert>(a)) std::cout << a->message() << std::endl;
      else if (lt::alert_cast<lt::portmap_log_alert>(a)) std::cout << "  " << a->message() << std::endl;
    }
  }
  std::cout << "ready" << std::endl;
  std::string line;
  std::getline(std::cin, line);
}
