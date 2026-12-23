// Real libtorrent doing what main.blood does, for run.sh to compare with.
// c++ -std=c++17 reference.cpp $(pkg-config --cflags --libs libtorrent-rasterbar) -o reference
#include <libtorrent/alert_types.hpp>
#include <libtorrent/session.hpp>
#include <libtorrent/session_params.hpp>
#include <iostream>
#include <string>

int main(int, char** argv) {
  namespace lt = libtorrent;
  bool const upnp = std::string(argv[1]) == "upnp";
  lt::settings_pack p;
  p.set_str(lt::settings_pack::listen_interfaces, std::string(argv[2]) + ":6881");
  p.set_bool(lt::settings_pack::enable_upnp, upnp);
  p.set_bool(lt::settings_pack::enable_natpmp, !upnp);
  p.set_bool(lt::settings_pack::enable_lsd, false);
  p.set_bool(lt::settings_pack::enable_dht, false);
  p.set_int(lt::settings_pack::alert_mask, lt::alert_category::all);
  auto s = std::make_unique<lt::session>(p);
  int mapped = 0;
  for (int i = 0; i < 150 && mapped < 2; ++i) {
    s->wait_for_alert(std::chrono::milliseconds(100));
    std::vector<lt::alert*> alerts;
    s->pop_alerts(&alerts);
    for (auto* a : alerts) {
      if (lt::alert_cast<lt::portmap_alert>(a)) ++mapped;
      if (lt::alert_cast<lt::portmap_alert>(a) || lt::alert_cast<lt::portmap_error_alert>(a) || lt::alert_cast<lt::external_ip_alert>(a)) std::cout << a->message() << std::endl;
      else if (lt::alert_cast<lt::portmap_log_alert>(a)) std::cout << "  " << a->message() << std::endl;
    }
  }
  std::cout << "ready" << std::endl;
  std::string line;
  std::getline(std::cin, line);
}
