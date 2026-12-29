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
    """The license is revoked, expired, suspended, or outside offline grace."""

    def __init__(self, reason='inactive', state=None):
        self.reason = reason
        self.state = state or reason
        super().__init__('License is not active: %s' % reason)


class FeatureDenied(LicenseError):
    """The current plan does not allow the requested feature."""

    def __init__(self, feature):
        self.feature = feature
        super().__init__('License plan does not allow feature: %s' % feature)


class LicenseApiError(LicenseError):
    """Structured error returned by the Odoo license API."""

    def __init__(self, message, code='API_ERROR', status=None, payload=None, state=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.payload = payload or {}
        self.state = state or (self.payload.get('state') if isinstance(self.payload, dict) else None)
