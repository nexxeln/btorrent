"""A session that was closed, and one that never was."""
import libtorrent as lt
from libtorrent import _native

s = lt.session({"listen_interfaces": "127.0.0.1:0", "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False})
closed = s._core.handle
s._core.close()
for handle in (closed, 12345):
    try:
        _native.session_call(handle, "is_paused")
    except RuntimeError as e:
        # What libtorrent throws for errors::invalid_session_handle.
        assert e.fault == ("libtorrent", 115), e.fault
        assert str(e) == "%s [libtorrent:115]" % lt.error_code(115, lt.libtorrent_category()).message(), e
    else:
        raise SystemExit("session %d answered" % handle)
