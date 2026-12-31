class LicenseError(Exception):
    """Base exception for all SDK failures."""


class LicenseConfigError(LicenseError):
    """Invalid or incomplete SDK configuration."""


class TokenError(LicenseError):
    """Signed license token is malformed, forged, or bound to another device."""


class StorageError(LicenseError):
    """Local license state is corrupted, tampered, or unreadable."""


class NetworkError(LicenseError):
    """License server could not be reached after retries."""


class LicenseInactive(LicenseError):
    """The license is inactive, revoked, expired, suspended or out of points."""

    def __init__(self, reason='inactive', state=None):
        self.reason = reason
        self.state = state or reason
        super().__init__('License is not active: %s' % reason)


class FeatureDenied(LicenseError):
    """The current plan does not allow the requested feature."""

    def __init__(self, feature):
        self.feature = feature
        super().__init__('License plan does not allow feature: %s' % feature)


class OfflineReadOnly(LicenseError):
    """The license server is unreachable: reads are allowed, writes are not.

    v2.1.0 has no offline grace for writes. Cached tokens may still be read
    via `gate.require_read(...)` / `gate.has_feature(...)`, but `require(...)`
    and `require_write()` raise this error while `manager.offline` is True.
    """

    def __init__(self, reason='offline_read_only', state=None):
        self.reason = reason
        self.state = state or reason
        super().__init__(
            'License is offline (read-only): writes are blocked until reconnected.',
        )


class LicenseApiError(LicenseError):
    """Structured error returned by the Odoo license API."""

    def __init__(self, message, code='API_ERROR', status=None, payload=None, state=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.payload = payload or {}
        self.state = state or (self.payload.get('state') if isinstance(self.payload, dict) else None)
