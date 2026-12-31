"""Client SDK for the Odoo sales_license_control API.

The package is framework-independent. `ui_dialog` and `integration` are the only
modules that touch tkinter / application wiring, and they are imported lazily.
"""

from .client import LicenseClient
from .crypto import (
    build_headers,
    license_key_prefix,
    parse_iso_epoch,
    sign_request,
    verify_token,
)
from .errors import (
    FeatureDenied,
    LicenseApiError,
    LicenseConfigError,
    LicenseError,
    LicenseInactive,
    NetworkError,
    OfflineReadOnly,
    StorageError,
    TokenError,
)
from .fingerprint import compute_fingerprint_hash, collect_fingerprint_material
from .guards import FeatureGate
from .integration import bootstrap_license, create_license_manager
from .manager import LicenseManager
from .storage import StateStore

__all__ = [
    'FeatureDenied',
    'FeatureGate',
    'LicenseApiError',
    'LicenseClient',
    'LicenseConfigError',
    'LicenseError',
    'LicenseInactive',
    'LicenseManager',
    'NetworkError',
    'OfflineReadOnly',
    'StateStore',
    'StorageError',
    'TokenError',
    'bootstrap_license',
    'build_headers',
    'collect_fingerprint_material',
    'compute_fingerprint_hash',
    'create_license_manager',
    'license_key_prefix',
    'parse_iso_epoch',
    'sign_request',
    'verify_token',
]
