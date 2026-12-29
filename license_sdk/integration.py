import platform
from pathlib import Path

from .client import LicenseClient
from .fingerprint import compute_fingerprint_hash
from .guards import FeatureGate
from .manager import LicenseManager
from .storage import StateStore


def create_license_manager(
    base_url, api_secret, token_secret, app_salt, app_version='',
    device_label=None, storage_dir=None, heartbeat_interval=300,
    use_keyring=True, timeout=10.0, max_retries=2, fingerprint_hash=None,
):
    """Build the SDK objects without performing any network call."""
    fingerprint = fingerprint_hash or compute_fingerprint_hash(app_salt)
    file_path = None
    if storage_dir:
        file_path = str(Path(storage_dir) / ('state_%s.dat' % fingerprint[:16]))
    store = StateStore(
        fingerprint, app_salt, file_path=file_path, use_keyring=use_keyring,
    )
    client = LicenseClient(
        base_url=base_url,
        api_secret=api_secret,
        fingerprint_hash=fingerprint,
        device_label=device_label or platform.node(),
        app_version=app_version,
        timeout=timeout,
        max_retries=max_retries,
    )
    gate = FeatureGate(token_secret=token_secret, expected_fingerprint=fingerprint)
    manager = LicenseManager(
        client=client,
        gate=gate,
        store=store,
        heartbeat_interval=heartbeat_interval,
        app_version=app_version,
    )
    return manager


def bootstrap_license(**kwargs):
    """Startup hook: load cached token, start heartbeat daemon, return (manager, valid)."""
    manager = create_license_manager(**kwargs)
    valid = manager.load_cached()
    manager.start()
    return manager, valid
