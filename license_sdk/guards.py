import time

from .crypto import claims_validity, verify_token
from .errors import FeatureDenied, LicenseError, LicenseInactive, OfflineReadOnly


def _normalize_feature(feature):
    name = str(feature or '').strip()
    if name.startswith('allow_'):
        name = name[len('allow_'):]
    aliases = {
        'allow_multi_source': 'multi_source',
        'allow_advanced_export': 'advanced_export',
    }
    return aliases.get(name, name)


_LOCK_CODE_STATES = {
    'LICENSE_REVOKED': 'revoked',
    'LICENSE_EXPIRED': 'expired',
    'LICENSE_SUSPENDED': 'suspended',
    'DEVICE_REVOKED': 'revoked',
    'LICENSE_NOT_ACTIVE': 'inactive',
    'POINTS_EXHAUSTED': 'expired',
}

_LOCK_STATES = ('revoked', 'expired', 'suspended', 'inactive')


def _feature_enabled(features, key):
    """Token `features` may be a dict (code -> bool) or a list of codes."""
    if isinstance(features, dict):
        return bool(features.get(key))
    if isinstance(features, (list, tuple, set)):
        return key in features
    return False


class FeatureGate:
    """Evaluate signed token claims and gate application features.

    v2 tokens only carry sub, plan_code, tier, features, fingerprint_hash,
    iat, exp. License state (revoked/suspended/expired) comes from server
    responses via `update_from_payload`; billing points live server-side.
    """

    def __init__(self, token_secret, expected_fingerprint, clock=time.time):
        if not token_secret:
            raise ValueError('token_secret is required.')
        if not expected_fingerprint:
            raise ValueError('expected_fingerprint is required.')
        self.token_secret = str(token_secret)
        self.expected_fingerprint = str(expected_fingerprint)
        self._clock = clock
        self._claims = None
        self._locked_state = None
        self._locked_reason = None
        self._last_error = None
        self.operation_mode = 'online'

    # ------------------------------------------------------------------
    # Operation mode (v2.1.0 OfflineReadOnly)
    # ------------------------------------------------------------------
    def set_operation_mode(self, mode):
        """`'online'` or `'offline_read_only'` (set by LicenseManager)."""
        self.operation_mode = 'offline_read_only' if mode == 'offline_read_only' else 'online'
        return self.operation_mode

    @property
    def offline_read_only(self):
        return self.operation_mode == 'offline_read_only'

    # ------------------------------------------------------------------
    # Token lifecycle
    # ------------------------------------------------------------------
    def clear(self):
        self._claims = None
        self._locked_state = None
        self._locked_reason = None
        self._last_error = None
        self.operation_mode = 'online'

    def lock(self, state, reason=None):
        self._locked_state = state or 'inactive'
        self._locked_reason = reason or self._locked_state
        return False

    def _apply_invalid(self, reason):
        if reason.startswith('state:'):
            state = reason.split(':', 1)[1] or 'inactive'
        else:
            state = reason or 'inactive'
        self._locked_state = state
        self._locked_reason = reason
        if reason != 'no_token':
            self._last_error = reason
        return False

    def load_token(self, token, now=None):
        """Verify a signed token, bind it to this device and evaluate validity.

        Raises TokenError when the token is malformed, forged or bound to a
        different fingerprint. Returns True/False for state/expiry validity.
        """
        claims = verify_token(
            token, self.token_secret, expected_fingerprint=self.expected_fingerprint,
        )
        self._claims = claims
        self._locked_state = None
        self._locked_reason = None
        self._last_error = None
        valid, reason = claims_validity(self._claims, now if now is not None else self._clock())
        if not valid:
            self._apply_invalid(reason)
        return valid

    def is_valid(self, now=None):
        if self._locked_state:
            return False
        if not self._claims:
            return False
        valid, reason = claims_validity(
            self._claims, now if now is not None else self._clock(),
        )
        if valid:
            self._locked_state = None
            self._locked_reason = None
            return True
        return self._apply_invalid(reason)

    def update_from_payload(self, payload, now=None):
        """Apply a server API response (heartbeat/activation/error)."""
        if not isinstance(payload, dict):
            return False
        if payload.get('ok') and payload.get('token'):
            return self.load_token(payload['token'], now=now)
        license_data = payload.get('license') if isinstance(payload.get('license'), dict) else {}
        state = payload.get('state') or license_data.get('state')
        error = payload.get('error') if isinstance(payload.get('error'), dict) else {}
        if state in _LOCK_STATES:
            return self.lock(state, error.get('code') or state)
        code = error.get('code')
        if code in _LOCK_CODE_STATES:
            return self.lock(_LOCK_CODE_STATES[code], code)
        return False

    # ------------------------------------------------------------------
    # Views of claims
    # ------------------------------------------------------------------
    @property
    def claims(self):
        return dict(self._claims) if self._claims else None

    @property
    def state(self):
        if self._locked_state:
            return self._locked_state
        if not self._claims:
            return 'unlicensed'
        valid, reason = claims_validity(self._claims, self._clock())
        if valid:
            return 'active'
        return 'expired' if reason == 'expired' else (reason or 'inactive')

    @property
    def locked_reason(self):
        return self._locked_reason

    @property
    def last_error(self):
        return self._last_error

    @property
    def writes_blocked(self):
        return not self.is_valid() or self.offline_read_only

    @property
    def plan_code(self):
        return (self._claims or {}).get('plan_code')

    @property
    def tier(self):
        return (self._claims or {}).get('tier')

    # ------------------------------------------------------------------
    # Feature gates
    # ------------------------------------------------------------------
    def _ensure_valid(self, now=None, write=True):
        if not self.is_valid(now):
            raise LicenseInactive(
                self._locked_reason or 'inactive', state=self.state,
            )
        if write and self.offline_read_only:
            raise OfflineReadOnly(
                'offline_read_only', state=self.state,
            )

    def require(self, feature, now=None, write=True):
        """Gate a feature. `write=True` (default) also blocks when offline.

        In OfflineReadOnly mode `require` raises `OfflineReadOnly`; use
        `require_read(...)` for operations that only read the local cache.
        """
        self._ensure_valid(now, write=write)
        features = self._claims.get('features') or {}
        key = _normalize_feature(feature)
        if not _feature_enabled(features, key):
            raise FeatureDenied(feature)
        return True

    def require_read(self, feature, now=None):
        """Allow reading cached data while the token is valid, even offline."""
        return self.require(feature, now=now, write=False)

    def has_feature(self, feature, now=None):
        try:
            return self.require(feature, now=now, write=False)
        except LicenseError:
            return False

    @property
    def allow_fb_scrape(self):
        return self.has_feature('fb_scrape')

    @property
    def allow_multi_source(self):
        return self.has_feature('multi_source')

    @property
    def allow_advanced_export(self):
        return self.has_feature('advanced_export')

    def require_write(self, now=None):
        self._ensure_valid(now, write=True)
        return True
