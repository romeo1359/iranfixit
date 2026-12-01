"""Backward-compatible façade for repair view modules.

Implementations live in domain-focused modules; imports from repairs.views remain stable.
"""

from .view_support import *
from .imei_views import *
from .parts_views import *
from .people_views import *
from .repair_services import *
from .repair_flow_views import *
from .public_site_views import *
from .auction_views import *
from .online_repair_views import *
from .auth_views import *
from .notification_views import *
from .inventory_views import *
from .repair_entry_views import *
from .migration_views import *
from .financial_views import *
from .catalog_views import *

from . import imei_views as _imei_module

_imei_analyze_impl = imei_analyze
_IMEI_COMPAT_NAMES = (
    "Repair", "active_repair_payload", "ensure_identity_in_platform_catalog",
    "imei_l1_get", "imei_l2_get", "imei_report_payload", "lookup_local_imei_identity",
    "lookup_tac_external", "price_prediction",
)


def imei_analyze(*args, **kwargs):
    """Compatibility entrypoint for integrations that patch ``repairs.views``."""
    for name in _IMEI_COMPAT_NAMES:
        _imei_module.__dict__[name] = globals()[name]
    return _imei_analyze_impl(*args, **kwargs)


__all__ = [name for name in globals() if not name.startswith("__")]
