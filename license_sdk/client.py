import json
import secrets
import time
import urllib.error
import urllib.request
import uuid

from .crypto import build_headers, license_key_prefix
from .errors import LicenseApiError, LicenseConfigError, NetworkError


def _default_open(request_obj, timeout):
    return urllib.request.urlopen(request_obj, timeout=timeout)


class LicenseClient:
    """Blocking HTTP client for /api/v1/license/*.

    Call these methods from a worker thread, never directly on the tkinter main
    thread. `LicenseManager` does that for you.
    """

    def __init__(self, base_url, api_secret, fingerprint_hash, device_label='',
                 app_version='', license_key=None, key_prefix=None, timeout=10.0,
                 max_retries=2, backoff_base=0.5, sleep=time.sleep, opener=None,
                 clock=time.time):
        if not base_url:
            raise LicenseConfigError('base_url is required.')
        if not api_secret:
            raise LicenseConfigError('api_secret is required.')
        if not fingerprint_hash:
            raise LicenseConfigError('fingerprint_hash is required.')
        self.base_url = str(base_url).rstrip('/')
        self.api_secret = str(api_secret)
        self.fingerprint_hash = str(fingerprint_hash)
        self.device_label = str(device_label or '')
        self.app_version = str(app_version or '')
        self.timeout = float(timeout)
        self.max_retries = max(int(max_retries), 0)
        self.backoff_base = max(float(backoff_base), 0.0)
        self._sleep = sleep
        self._opener = opener or _default_open
        self._clock = clock
        self.license_key = None
        self.key_prefix = None
        self.set_license_key(license_key, key_prefix=key_prefix)

    def set_license_key(self, license_key, key_prefix=None):
        self.license_key = license_key.strip() if isinstance(license_key, str) and license_key.strip() else None
        self.key_prefix = key_prefix or (
            license_key_prefix(self.license_key) if self.license_key else None
        )

    def _make_error(self, data, status):
        if not isinstance(data, dict):
            data = {}
        error = data.get('error') if isinstance(data.get('error'), dict) else {}
        code = error.get('code') or ('HTTP_%s' % status)
        message = error.get('message') or 'License request failed with HTTP %s.' % status
        return LicenseApiError(
            message, code=code, status=status, payload=data,
            state=data.get('state') or error.get('state'),
        )

    def _post(self, path, payload, key_prefix=None):
        prefix = key_prefix or self.key_prefix
        if not prefix:
            raise LicenseConfigError('A license key or key prefix is required.')
        body = json.dumps(payload, separators=(',', ':'), sort_keys=True).encode('utf-8')
        retries = self.max_retries
        last_network_error = None
        for attempt in range(retries + 1):
            timestamp = int(self._clock())
            nonce = secrets.token_hex(16)
            headers = build_headers(
                self.api_secret, 'POST', path, body, prefix,
                timestamp=timestamp, nonce=nonce,
            )
            request_obj = urllib.request.Request(
                self.base_url + path, data=body, headers=headers, method='POST',
            )
            status = None
            raw = b''
            retryable = False
            try:
                response = self._opener(request_obj, self.timeout)
                status = getattr(response, 'status', None) or response.getcode()
                raw = response.read()
                close = getattr(response, 'close', None)
                if close:
                    close()
                retryable = status is not None and status >= 500
            except urllib.error.HTTPError as exc:
                status = exc.code
                try:
                    raw = exc.read()
                except Exception:
                    raw = b''
                close = getattr(exc, 'close', None)
                if close:
                    close()
                retryable = status >= 500
                if retryable and attempt < retries:
                    self._sleep(self.backoff_base * (2 ** attempt))
                    continue
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_network_error = exc
                if attempt < retries:
                    self._sleep(self.backoff_base * (2 ** attempt))
                    continue
                raise NetworkError('Unable to reach license server: %s' % exc)

            try:
                data = json.loads(raw.decode('utf-8')) if raw else {}
            except (UnicodeDecodeError, ValueError):
                if status is not None and status >= 500 and attempt < retries:
                    self._sleep(self.backoff_base * (2 ** attempt))
                    continue
                raise NetworkError('License server returned an invalid JSON response.')

            if status is not None and status >= 500 and attempt < retries:
                self._sleep(self.backoff_base * (2 ** attempt))
                continue
            if status is None:
                status = 200
            if status >= 400 or (isinstance(data, dict) and data.get('ok') is False):
                raise self._make_error(data, status)
            if not isinstance(data, dict):
                raise NetworkError('License server returned an unexpected response shape.')
            return data
        raise NetworkError('Unable to reach license server: %s' % (last_network_error or 'error'))

    def activate(self, license_key=None):
        raw_key = (license_key if license_key is not None else self.license_key) or ''
        raw_key = raw_key.strip()
        if not raw_key:
            raise LicenseConfigError('license_key is required for activation.')
        prefix = license_key_prefix(raw_key)
        data = self._post('/api/v1/license/activate', {
            'license_key': raw_key,
            'fingerprint_hash': self.fingerprint_hash,
            'device_label': self.device_label,
            'app_version': self.app_version,
        }, key_prefix=prefix)
        self.set_license_key(raw_key, key_prefix=prefix)
        return data

    def heartbeat(self, app_version=None):
        payload = {
            'fingerprint_hash': self.fingerprint_hash,
            'app_version': app_version if app_version is not None else self.app_version,
        }
        return self._post('/api/v1/license/heartbeat', payload)

    def consume(self, units=1, action_code='default', idempotency_key=None):
        if isinstance(units, bool) or not isinstance(units, int) or units < 1:
            raise ValueError('units must be a positive integer.')
        if not isinstance(action_code, str) or not action_code.strip():
            raise ValueError('action_code is required.')
        idem = idempotency_key or uuid.uuid4().hex
        payload = {
            'fingerprint_hash': self.fingerprint_hash,
            'units': units,
            'action_code': action_code.strip(),
            'idempotency_key': str(idem),
        }
        return self._post('/api/v1/license/consume', payload)
