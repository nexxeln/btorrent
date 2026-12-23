"""libtorrent's Python module, on btorrent."""

from . import _session
from . import _tables
from . import _values
from ._session import dht_settings
from ._session import dht_state
from ._session import make_magnet_uri
from ._session import open_file_state
from ._session import peer_class_type_filter
from ._session import peer_info
from ._session import read_session_params
from ._session import session
from ._session import session_params
from ._session import torrent_handle
from ._session import torrent_status
from ._session import write_session_params
from ._session import write_session_params_buf
from ._values import *

__version__ = "2.1.2.0"
__version_info__ = (2, 1, 2, 0)
api_version = 2
create_smart_ban_plugin = "smart_ban"
create_ut_metadata_plugin = "ut_metadata"
create_ut_pex_plugin = "ut_pex"


def _fill():
    here = globals()
    for name, cls in _values.ENUMS.items():
        if "." not in name:
            here[name] = cls
    for name, values in _tables.FLAGS.items():
        if "." in name:
            continue
        if name not in here:
            here[name] = type(name, (), {"__module__": "libtorrent"})
        for k, v in values.items():
            if k not in vars(here[name]):
                setattr(here[name], k, _values.outdated(name, k, v))
    here.update(_session.ALERTS)
    for extra in [k for k in here if k not in _KEEP and not k.startswith("_")]:
        del here[extra]


_KEEP = set(_tables.NAMES)
_fill()
_stats_alert = globals().pop("stats_alert")


def __getattr__(name):
    if name == "stats_alert":
        _values.deprecated("stats_alert is deprecated")
        return _stats_alert
    raise AttributeError("module 'libtorrent' has no attribute %r" % name)


def __dir__():
    return sorted([*globals(), "stats_alert"])
