import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timezone

KEY_PREFIX_PARTS = 3


def b64url_encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64url_decode(value):
    padding = '=' * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def body_sha256(body):
    if isinstance(body, str):
        body = body.encode('utf-8')
    return hashlib.sha256(body or b'').hexdigest()


def sign_request(secret, method, path, timestamp, nonce, body):
    """Return HMAC-SHA256 hex signature expected by the Odoo controller."""
    message = '%s\n%s\n%s\n%s\n%s' % (
        (method or '').upper(),
        path or '',
        timestamp,
        nonce,
        body_sha256(body),
    )
    return hmac.new(
        (secret or '').encode('utf-8'), message.encode('utf-8'), hashlib.sha256,
    ).hexdigest()


def build_headers(secret, method, path, body, key_prefix,
                  timestamp=None, nonce=None):
    if timestamp is None:
        timestamp = int(time.time())
    if nonce is None:
        nonce = secrets.token_hex(16)
    signature = sign_request(secret, method, path, timestamp, nonce, body)
    return {
        'Content-Type': 'application/json',
        'X-Client-Key-Prefix': key_prefix or '',
        'X-Timestamp': str(int(timestamp)),
        'X-Nonce': str(nonce),
        'X-Signature': signature,
    }


def license_key_prefix(raw_key):
    """Derive the display prefix from a key such as SLS-STD-9F2A-..."""
    key = (raw_key or '').strip()
    parts = key.split('-')
    if len(parts) <= KEY_PREFIX_PARTS:
        return key
    return '-'.join(parts[:KEY_PREFIX_PARTS])


def parse_iso_epoch(value):
    """Parse an ISO-8601 string (or number) into a Unix epoch float."""
    if value is None or value == '':
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def verify_token(token, secret, expected_fingerprint=None):
    """Verify signature/type and optional device binding.

    Returns the claims dict. Raises TokenError on any failure.
    """
    from .errors import TokenError

    if not secret:
        raise TokenError('Token verification secret is missing.')
    if not isinstance(token, str):
        raise TokenError('License token is missing.')
    parts = token.split('.')
    if len(parts) != 3:
        raise TokenError('Malformed license token.')
    header_b64, payload_b64, signature_b64 = parts
    signing_input = '%s.%s' % (header_b64, payload_b64)
    expected = b64url_encode(hmac.new(
        secret.encode('utf-8'), signing_input.encode('ascii'), hashlib.sha256,
    ).digest())
    if not hmac.compare_digest(expected, signature_b64):
        raise TokenError('Invalid license token signature.')
    try:
        header = json.loads(b64url_decode(header_b64))
        claims = json.loads(b64url_decode(payload_b64))
    except (ValueError, TypeError):
        raise TokenError('Malformed license token payload.')
    if not isinstance(header, dict) or header.get('alg') != 'HS256' or header.get('typ') != 'SLT':
        raise TokenError('Unsupported license token type.')
    if not isinstance(claims, dict):
        raise TokenError('Malformed license token claims.')
    if expected_fingerprint is not None:
        if not hmac.compare_digest(
            str(claims.get('fingerprint_hash') or ''), str(expected_fingerprint),
        ):
            raise TokenError('License token is bound to another device.')
    return claims


def claims_validity(claims, now=None):
    """Return (is_valid, reason). Offline grace and state are enforced here."""
    if not isinstance(claims, dict) or not claims:
        return False, 'no_token'
    state = claims.get('state')
    if state in ('revoked', 'expired', 'suspended'):
        return False, 'state:%s' % state
    if state != 'active':
        return False, 'state:%s' % (state or 'unknown')
    if now is None:
        now = time.time()
    grace_until = parse_iso_epoch(claims.get('grace_until'))
    if grace_until is None or now > grace_until:
        return False, 'grace_expired'
    expires_at = parse_iso_epoch(claims.get('expires_at'))
    if expires_at is not None and now > expires_at:
        return False, 'expired'
    return True, None
