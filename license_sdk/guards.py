import time

from .crypto import claims_validity, verify_token
from .errors import FeatureDenied, LicenseError, LicenseInactive


def _normalize_feature(feature):
    name = str(feature or '').strip()
    if name.startswith('allow_'):
        name = name[len('allow_'):]
    aliases = {
        'allow_crm_push': 'crm_push',
        'allow_multi_source': 'multi_source',
        'allow_advanced_export': 'advanced_export',
    }
    return aliases.get(name, name)


_LOCK_CODE_STATES = {
    'LICENSE_REVOKED': 'revoked',
    'LICENSE_EXPIRED': 'expired',
    'LICENSE_SUSPENDED': 'suspended',
}


class FeatureGate:
    """Evaluate signed token claims and gate application features.

    The gate never trusts local unsigned plan/active flags. It only reads claims
    from a token that passed HMAC verification in `load_token`.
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

    # ------------------------------------------------------------------
    # Token lifecycle
    # ------------------------------------------------------------------
    def clear(self):
        self._claims = None
        self._locked_state = None
        self._locked_reason = None
        self._last_error = None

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
        different fingerprint. Returns True/False for state/grace validity.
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
        """Apply a server API response (heartbeat/activation/consume)."""
        if not isinstance(payload, dict):
            return False
        if payload.get('ok') and payload.get('token'):
            return self.load_token(payload['token'], now=now)
        state = payload.get('state')
        error = payload.get('error') if isinstance(payload.get('error'), dict) else {}
        if state in ('revoked', 'expired', 'suspended'):
            return self.lock(state, error.get('code') or state)
        code = error.get('code')
        if code in _LOCK_CODE_STATES:
            return self.lock(_LOCK_CODE_STATES[code], code)
        return False

    def update_quota(self, payload):
        if not self._claims or not isinstance(payload, dict):
            return
        if 'quota_remaining' in payload:
            self._claims['quota_remaining'] = payload['quota_remaining']
        quota = payload.get('quota')
        if isinstance(quota, dict):
            mapping = {
                'remaining': 'quota_remaining',
                'limit': 'quota_limit',
                'used': 'quota_used',
                'period': 'quota_period',
            }
            for source, target in mapping.items():
                if source in quota:
                    self._claims[target] = quota[source]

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
        if self._claims:
            return self._claims.get('state')
        return 'unlicensed'

    @property
    def locked_reason(self):
        return self._locked_reason

    @property
    def last_error(self):
        return self._last_error

    @property
    def writes_blocked(self):
        return not self.is_valid()

    @property
    def plan_code(self):
        return (self._claims or {}).get('plan_code')

    @property
    def quota_remaining(self):
        if not self._claims:
            return 0
        value = self._claims.get('quota_remaining')
        return -1 if value is None else value

    @property
    def quota_limit(self):
        if not self._claims:
            return 0
        return self._claims.get('quota_limit') or 0

    @property
    def quota_unlimited(self):
        return self.quota_remaining == -1 or (self.quota_remaining < 0)

    # ------------------------------------------------------------------
    # Feature gates
    # ------------------------------------------------------------------
    def _ensure_valid(self, now=None):
        if not self.is_valid(now):
            raise LicenseInactive(
                self._locked_reason or 'inactive', state=self.state,
            )

    def require(self, feature, now=None):
        self._ensure_valid(now)
        features = self._claims.get('features') or {}
        key = _normalize_feature(feature)
        if not features.get(key):
            raise FeatureDenied(feature)
        return True

    def has_feature(self, feature, now=None):
        try:
            return self.require(feature, now=now)
        except LicenseError:
            return False

    @property
    def allow_fb_scrape(self):
        return self.has_feature('fb_scrape')

    @property
    def allow_crm_push(self):
        return self.has_feature('crm_push')

    @property
    def allow_multi_source(self):
        return self.has_feature('multi_source')

    @property
    def allow_advanced_export(self):
        return self.has_feature('advanced_export')

    def can_consume(self, units=1, now=None):
        if isinstance(units, bool) or not isinstance(units, int) or units < 1:
            return False
        if not self.is_valid(now):
            return False
        if self.quota_unlimited:
            return True
        return self.quota_remaining >= units

    def require_write(self, now=None):
        self._ensure_valid(now)
        return True
