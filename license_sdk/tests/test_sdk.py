import base64
import hashlib
import hmac
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from license_sdk import (
    FeatureDenied,
    FeatureGate,
    LicenseApiError,
    LicenseClient,
    LicenseConfigError,
    LicenseInactive,
    LicenseManager,
    OfflineReadOnly,
    StateStore,
    StorageError,
    TokenError,
    build_headers,
    compute_fingerprint_hash,
    license_key_prefix,
    parse_iso_epoch,
    sign_request,
    verify_token,
)
from license_sdk.errors import NetworkError

TOKEN_SECRET = 'unit-test-token-secret'
API_SECRET = 'unit-test-api-secret'
FP = 'a' * 64
RAW_KEY = 'SLS-STD-9F2A-AAAA-BBBB-CCCC-DDDD'
NOW = 1_700_000_000.0


def iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(
        timespec='seconds',
    ).replace('+00:00', 'Z')


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def make_token(secret, claims, header=None):
    header = header or {'alg': 'HS256', 'typ': 'SLT'}
    head = b64url(json.dumps(header, separators=(',', ':'), sort_keys=True).encode())
    payload = b64url(json.dumps(claims, separators=(',', ':'), sort_keys=True).encode())
    signing_input = '%s.%s' % (head, payload)
    sig = b64url(hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest())
    return '%s.%s' % (signing_input, sig)


def base_claims(**overrides):
    claims = {
        'sub': 'license-1',
        'device_id': 12,
        'plan_code': 'standard',
        'tier': 'standard',
        'features': ['fb_scrape', 'advanced_export'],
        'fingerprint_hash': FP,
        'iat': int(NOW),
        'exp': int(NOW + 86400),
    }
    claims.update(overrides)
    return claims


def make_client(base_url, **kwargs):
    defaults = {
        'base_url': base_url,
        'api_secret': API_SECRET,
        'fingerprint_hash': FP,
        'device_label': 'Test Device',
        'app_version': '1.2.3',
        'timeout': 2.0,
        'max_retries': 2,
        'backoff_base': 0.0,
        'sleep': lambda _seconds: None,
    }
    defaults.update(kwargs)
    return LicenseClient(**defaults)


class FakeTimer:
    def __init__(self, value=NOW):
        self.value = value

    def __call__(self):
        return self.value


class TokenAndCryptoTests(unittest.TestCase):
    def test_verify_token_and_failures(self):
        token = make_token(TOKEN_SECRET, base_claims())
        claims = verify_token(token, TOKEN_SECRET, expected_fingerprint=FP)
        self.assertEqual(claims['plan_code'], 'standard')
        self.assertEqual(claims['exp'], int(NOW + 86400))
        with self.assertRaises(TokenError):
            verify_token(token, 'wrong-secret')
        with self.assertRaises(TokenError):
            verify_token(token, TOKEN_SECRET, expected_fingerprint='b' * 64)
        with self.assertRaises(TokenError):
            verify_token('bad.token', TOKEN_SECRET)
        # Tampered payload fails the signature.
        head, payload, sig = token.split('.')
        tampered = json.loads(base64.urlsafe_b64decode(payload + '=='))
        tampered['features'].append('multi_source')
        bad_payload = b64url(json.dumps(tampered).encode())
        with self.assertRaises(TokenError):
            verify_token('%s.%s.%s' % (head, bad_payload, sig), TOKEN_SECRET)
        header = b64url(json.dumps({'alg': 'none', 'typ': 'SLT'}).encode())
        payload_b64 = token.split('.')[1]
        unsigned = '%s.%s.' % (header, payload_b64)
        with self.assertRaises(TokenError):
            verify_token(unsigned, TOKEN_SECRET)

    def test_key_prefix_and_iso_helpers(self):
        self.assertEqual(license_key_prefix(RAW_KEY), 'SLS-STD-9F2A')
        self.assertEqual(license_key_prefix('SLS-STD-9F2A'), 'SLS-STD-9F2A')
        self.assertEqual(parse_iso_epoch('1970-01-01T00:00:10Z'), 10.0)
        self.assertIsNone(parse_iso_epoch('not-a-date'))
        self.assertEqual(parse_iso_epoch(123), 123.0)

    def test_sign_request_matches_contract(self):
        body = b'{"hello":"world"}'
        headers = build_headers(
            API_SECRET, 'POST', '/api/v1/license/heartbeat', body, 'SLS-STD-9F2A',
            timestamp=1700000000, nonce='nonce-1',
        )
        expected_message = 'POST\n/api/v1/license/heartbeat\n1700000000\nnonce-1\n%s' % (
            hashlib.sha256(body).hexdigest(),
        )
        expected = hmac.new(
            API_SECRET.encode(), expected_message.encode(), hashlib.sha256,
        ).hexdigest()
        self.assertEqual(headers['X-Signature'], expected)
        self.assertEqual(headers['X-Timestamp'], '1700000000')
        self.assertEqual(headers['X-Nonce'], 'nonce-1')
        self.assertEqual(headers['X-Client-Key-Prefix'], 'SLS-STD-9F2A')
        self.assertEqual(
            sign_request(API_SECRET, 'POST', '/api/v1/license/heartbeat', 1700000000, 'nonce-1', body),
            expected,
        )


class FeatureGateTests(unittest.TestCase):
    def _gate(self, value=NOW):
        timer = FakeTimer(value)
        gate = FeatureGate(TOKEN_SECRET, FP, clock=timer)
        return gate, timer

    def test_active_token_features(self):
        gate, _timer = self._gate()
        self.assertTrue(gate.load_token(make_token(TOKEN_SECRET, base_claims())))
        self.assertTrue(gate.is_valid())
        self.assertEqual(gate.state, 'active')
        self.assertEqual(gate.plan_code, 'standard')
        self.assertEqual(gate.tier, 'standard')
        self.assertTrue(gate.allow_fb_scrape)
        self.assertFalse(gate.allow_multi_source)
        self.assertTrue(gate.allow_advanced_export)
        self.assertTrue(gate.require('fb_scrape'))
        self.assertTrue(gate.require('allow_advanced_export'))
        with self.assertRaises(FeatureDenied):
            gate.require('multi_source')
        self.assertFalse(gate.writes_blocked)
        self.assertTrue(gate.require_write())

    def test_features_dict_is_supported(self):
        gate, _timer = self._gate()
        token = make_token(TOKEN_SECRET, base_claims(features={
            'fb_scrape': True, 'multi_source': False, 'advanced_export': True,
        }))
        self.assertTrue(gate.load_token(token))
        self.assertTrue(gate.allow_fb_scrape)
        self.assertFalse(gate.allow_multi_source)
        with self.assertRaises(FeatureDenied):
            gate.require('multi_source')

    def test_expired_token_blocks_everything(self):
        gate, timer = self._gate()
        gate.load_token(make_token(TOKEN_SECRET, base_claims(exp=int(NOW + 60))))
        timer.value = NOW + 30
        self.assertTrue(gate.is_valid())
        timer.value = NOW + 61
        self.assertFalse(gate.is_valid())
        self.assertTrue(gate.writes_blocked)
        self.assertEqual(gate.state, 'expired')
        with self.assertRaises(LicenseInactive):
            gate.require('fb_scrape')
        with self.assertRaises(LicenseInactive):
            gate.require_write()
        self.assertFalse(gate.allow_fb_scrape)

    def test_missing_exp_is_invalid(self):
        gate, _timer = self._gate()
        claims = base_claims()
        claims.pop('exp')
        self.assertFalse(gate.load_token(make_token(TOKEN_SECRET, claims)))
        self.assertTrue(gate.writes_blocked)
        self.assertEqual(gate.state, 'no_exp')

    def test_update_from_payload_and_lock(self):
        gate, _timer = self._gate()
        gate.load_token(make_token(TOKEN_SECRET, base_claims()))
        # A fresh token from heartbeat replaces the claims.
        token2 = make_token(TOKEN_SECRET, base_claims(exp=int(NOW + 120)))
        self.assertTrue(gate.update_from_payload({'ok': True, 'token': token2}))
        self.assertEqual(gate.claims['exp'], int(NOW + 120))
        # A denied response with state locks immediately.
        self.assertFalse(gate.update_from_payload({
            'ok': False, 'state': 'revoked',
            'error': {'code': 'LICENSE_REVOKED', 'message': 'revoked'},
        }))
        self.assertEqual(gate.state, 'revoked')
        # License state nested under `license` also locks.
        gate.load_token(make_token(TOKEN_SECRET, base_claims()))
        self.assertFalse(gate.update_from_payload({
            'ok': False, 'license': {'state': 'suspended'},
            'error': {'code': 'LICENSE_SUSPENDED', 'message': 'suspended'},
        }))
        self.assertEqual(gate.state, 'suspended')
        # Error code without top-level state also locks.
        gate.load_token(make_token(TOKEN_SECRET, base_claims()))
        self.assertFalse(gate.update_from_payload({
            'ok': False, 'error': {'code': 'DEVICE_REVOKED', 'message': 'revoked'},
        }))
        self.assertEqual(gate.state, 'revoked')
        # Points exhausted locks as expired.
        gate.load_token(make_token(TOKEN_SECRET, base_claims()))
        self.assertFalse(gate.update_from_payload({
            'ok': False, 'error': {'code': 'POINTS_EXHAUSTED', 'message': 'no points'},
        }))
        self.assertEqual(gate.state, 'expired')
        # Invalid token raises TokenError.
        with self.assertRaises(TokenError):
            gate.load_token(make_token(TOKEN_SECRET, base_claims(fingerprint_hash='x' * 64)))
        gate.clear()
        self.assertEqual(gate.state, 'unlicensed')
        self.assertIsNone(gate.claims)
        self.assertFalse(hasattr(gate, 'quota_remaining'))
        self.assertFalse(hasattr(gate, 'can_consume'))


class StorageAndFingerprintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'state.dat'

    def _store(self, fingerprint=FP, salt='app-salt'):
        return StateStore(
            fingerprint, salt, file_path=self.path, use_keyring=False,
        )

    def test_save_load_encrypts_and_detects_tamper(self):
        store = self._store()
        state = {'token': 'header.payload.signature', 'license_key': RAW_KEY}
        store.save(state)
        self.assertTrue(self.path.exists())
        raw_text = self.path.read_text(encoding='utf-8')
        self.assertNotIn(RAW_KEY, raw_text)
        self.assertNotIn('header.payload.signature', raw_text)
        self.assertEqual(store.load(), state)
        # Another fingerprint or salt cannot decrypt/authenticate the file.
        self.assertRaises(StorageError, self._store(fingerprint='b' * 64).load)
        self.assertRaises(StorageError, self._store(salt='other-salt').load)
        # Tampering with the stored bytes is detected.
        envelope = json.loads(raw_text)
        envelope['d'] = envelope['d'][:-2] + ('AA' if envelope['d'][-2:] != 'AA' else 'BB')
        self.path.write_text(json.dumps(envelope), encoding='utf-8')
        self.assertRaises(StorageError, store.load)
        store.clear()
        self.assertFalse(self.path.exists())
        self.assertIsNone(store.load())

    def test_missing_state_returns_none(self):
        self.assertIsNone(self._store().load())

    def test_fingerprint_stable_and_salted(self):
        first = compute_fingerprint_hash('salt-1')
        second = compute_fingerprint_hash('salt-1')
        other = compute_fingerprint_hash('salt-2')
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertEqual(len(first), 64)
        int(first, 16)
        with self.assertRaises(ValueError):
            compute_fingerprint_hash('')


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length)
        headers = {
            'prefix': self.headers.get('X-Client-Key-Prefix'),
            'timestamp': self.headers.get('X-Timestamp'),
            'nonce': self.headers.get('X-Nonce'),
            'signature': self.headers.get('X-Signature'),
        }
        expected = sign_request(
            self.server.secret, 'POST', self.path, headers['timestamp'],
            headers['nonce'], body,
        )
        headers['signature_ok'] = hmac.compare_digest(
            expected, headers['signature'] or '',
        )
        headers['body'] = body.decode('utf-8')
        headers['json'] = json.loads(body.decode('utf-8'))
        self.server.requests.append(headers)
        if self.server.responses:
            status, payload = self.server.responses.pop(0)
        else:
            status, payload = 200, {'ok': True}
        data = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        self.server.secret = API_SECRET
        self.server.requests = []
        self.server.responses = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base_url = 'http://127.0.0.1:%s' % self.server.server_port

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def test_activate_signs_request_and_stores_prefix(self):
        self.server.responses.append((200, {
            'ok': True, 'token': 't', 'device_id': 12, 'device_secret': 'dev-secret-1',
            'server_time': iso(NOW + 60),
        }))
        client = make_client(self.base_url, clock=FakeTimer(NOW))
        data = client.activate(RAW_KEY)
        self.assertTrue(data['ok'])
        self.assertEqual(client.key_prefix, 'SLS-STD-9F2A')
        self.assertEqual(client.license_key, RAW_KEY)
        self.assertEqual(client.device_secret, 'dev-secret-1')
        self.assertEqual(client.device_id, 12)
        self.assertEqual(client.clock_offset, 60)
        request = self.server.requests[0]
        self.assertTrue(request['signature_ok'])
        self.assertEqual(request['prefix'], 'SLS-STD-9F2A')
        self.assertEqual(request['json']['license_key'], RAW_KEY)
        self.assertEqual(request['json']['fingerprint_hash'], FP)
        self.assertEqual(request['json']['device_label'], 'Test Device')
        self.assertEqual(request['json']['app_version'], '1.2.3')

    def test_heartbeat_signs_with_device_secret_and_clock_offset(self):
        client = make_client(
            self.base_url, license_key=RAW_KEY, clock=FakeTimer(NOW),
            device_secret='dev-secret-xyz',
        )
        # Server verifies with the device secret issued at activate.
        self.server.secret = 'dev-secret-xyz'
        self.server.responses = [
            (200, {
                'ok': True, 'token': 't1',
                'server_time': iso(NOW + 30),
                'billing': {'points_remaining': 9, 'next_billing_at': iso(NOW + 86400)},
            }),
        ]
        data = client.heartbeat()
        self.assertTrue(data['ok'])
        self.assertEqual(data['billing']['points_remaining'], 9)
        request = self.server.requests[0]
        self.assertTrue(request['signature_ok'])
        self.assertEqual(request['prefix'], 'SLS-STD-9F2A')
        self.assertEqual(request['json'], {
            'app_version': '1.2.3',
            'fingerprint_hash': FP,
        })
        # Lần đầu offset=0; sau response thì clock_offset = server_time - local.
        self.assertEqual(request['timestamp'], str(int(NOW)))
        self.assertEqual(client.clock_offset, 30)
        # Request kế tiếp dùng timestamp đã cộng offset.
        self.server.responses = [(200, {'ok': True, 'token': 't2'})]
        client.heartbeat()
        second = self.server.requests[1]
        self.assertTrue(second['signature_ok'])
        self.assertEqual(second['timestamp'], str(int(NOW + 30)))

    def test_consume_signs_with_device_secret_and_sends_idempotency_key(self):
        client = make_client(
            self.base_url, license_key=RAW_KEY, clock=FakeTimer(NOW),
            device_secret='dev-secret-xyz',
        )
        self.server.secret = 'dev-secret-xyz'
        self.server.responses = [(
            200, {
                'ok': True, 'token': 't1', 'server_time': iso(NOW),
                'billing': {'points_remaining': 7},
                'consumption': {
                    'action_code': 'fb_scan_uid', 'units': 2,
                    'points_deducted': 2, 'remaining_points': 7,
                    'replayed': False,
                },
            },
        )]
        data = client.consume(
            units=2, action_code='fb_scan_uid', idempotency_key='idem-1',
        )
        self.assertEqual(data['consumption']['remaining_points'], 7)
        request = self.server.requests[0]
        self.assertTrue(request['signature_ok'])
        self.assertEqual(request['json'], {
            'fingerprint_hash': FP,
            'action_code': 'fb_scan_uid',
            'units': 2,
            'idempotency_key': 'idem-1',
        })

    def test_consume_without_device_secret_fails_fast(self):
        client = make_client(self.base_url, license_key=RAW_KEY)
        with self.assertRaises(LicenseConfigError):
            client.consume(units=1, action_code='fb_scan_uid')
        self.assertEqual(len(self.server.requests), 0)

    def test_heartbeat_without_device_secret_fails_fast(self):
        client = make_client(self.base_url, license_key=RAW_KEY)
        with self.assertRaises(LicenseConfigError):
            client.heartbeat()
        self.assertEqual(len(self.server.requests), 0)

    def test_api_error_is_structured_and_not_retried(self):
        self.server.responses.append((403, {
            'ok': False,
            'error': {'code': 'LICENSE_REVOKED', 'message': 'License revoked.'},
            'state': 'revoked',
        }))
        client = make_client(self.base_url, license_key=RAW_KEY, device_secret=API_SECRET)
        with self.assertRaises(LicenseApiError) as ctx:
            client.heartbeat()
        error = ctx.exception
        self.assertEqual(error.code, 'LICENSE_REVOKED')
        self.assertEqual(error.status, 403)
        self.assertEqual(error.state, 'revoked')
        self.assertEqual(len(self.server.requests), 1)

    def test_points_exhausted_error_is_structured(self):
        self.server.responses.append((403, {
            'ok': False,
            'error': {'code': 'POINTS_EXHAUSTED', 'message': 'No points left.'},
        }))
        client = make_client(self.base_url)
        with self.assertRaises(LicenseApiError) as ctx:
            client.activate(RAW_KEY)
        self.assertEqual(ctx.exception.code, 'POINTS_EXHAUSTED')

    def test_retry_on_server_error_reuses_body_with_new_nonce(self):
        self.server.responses = [
            (500, {'ok': False, 'error': {'code': 'INTERNAL_ERROR', 'message': 'oops'}}),
            (200, {
                'ok': True, 'token': 't2',
                'billing': {'points_remaining': 8},
            }),
        ]
        client = make_client(
            self.base_url, license_key=RAW_KEY, device_secret=API_SECRET,
        )
        data = client.heartbeat()
        self.assertEqual(data['billing']['points_remaining'], 8)
        self.assertEqual(len(self.server.requests), 2)
        first, second = self.server.requests
        self.assertTrue(first['signature_ok'])
        self.assertTrue(second['signature_ok'])
        self.assertEqual(first['body'], second['body'])
        self.assertNotEqual(first['nonce'], second['nonce'])

    def test_network_error_retries_then_raises(self):
        calls = []

        def failing_opener(request_obj, timeout):
            calls.append(request_obj)
            raise urllib.error.URLError('connection refused')

        client = make_client(
            self.base_url, license_key=RAW_KEY, opener=failing_opener,
            max_retries=1, device_secret=API_SECRET,
        )
        with self.assertRaises(NetworkError):
            client.heartbeat()
        self.assertEqual(len(calls), 2)


class _FakeClient:
    def __init__(self):
        self.license_key = None
        self.key_prefix = None
        self.app_version = '1.0.0'
        self.device_secret = None
        self.device_id = None
        self.clock_offset = 0.0
        self.activate_result = None
        self.heartbeat_result = None
        self.heartbeat_error = None
        self.consume_result = None
        self.consume_error = None
        self.calls = []

    def set_license_key(self, license_key, key_prefix=None):
        self.license_key = license_key
        self.key_prefix = key_prefix or (license_key_prefix(license_key) if license_key else None)

    def set_device_state(self, device_secret=None, device_id=None, clock_offset=None):
        if device_secret:
            self.device_secret = str(device_secret)
        if device_id is not None:
            self.device_id = device_id
        if clock_offset:
            self.clock_offset = float(clock_offset)

    def clear_device_state(self):
        self.device_secret = None
        self.device_id = None
        self.clock_offset = 0.0

    def activate(self, license_key):
        self.calls.append(('activate', license_key))
        if isinstance(self.activate_result, dict):
            if self.activate_result.get('device_secret'):
                self.device_secret = self.activate_result['device_secret']
            if self.activate_result.get('device_id') is not None:
                self.device_id = self.activate_result['device_id']
        return self.activate_result

    def heartbeat(self):
        self.calls.append(('heartbeat',))
        if self.heartbeat_error is not None:
            raise self.heartbeat_error
        return self.heartbeat_result

    def consume(self, units=1, action_code='default', idempotency_key=None):
        self.calls.append(('consume', action_code, units, idempotency_key))
        if self.consume_error is not None:
            raise self.consume_error
        return self.consume_result


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'state.dat'
        self.timer = FakeTimer()
        self.store = StateStore(FP, 'app-salt', file_path=self.path, use_keyring=False)
        self.gate = FeatureGate(TOKEN_SECRET, FP, clock=self.timer)
        self.client = _FakeClient()
        self.manager = LicenseManager(
            self.client, self.gate, self.store, heartbeat_interval=60,
        )

    def _active_payload(self, claim_overrides=None, billing=None, license_data=None):
        claims = base_claims(**(claim_overrides or {}))
        response_billing = {
            'points_remaining': 9,
            'next_billing_at': iso(NOW + 86400),
            'last_billed_at': iso(NOW),
            'activated_at': iso(NOW),
            'billing_tz': 'Asia/Ho_Chi_Minh',
        }
        if billing:
            response_billing.update(billing)
        response_license = {
            'key_prefix': 'SLS-STD-9F2A',
            'state': 'active',
            'expires_at': iso(NOW + 30 * 86400),
        }
        if license_data:
            response_license.update(license_data)
        return {
            'ok': True,
            'token': make_token(TOKEN_SECRET, claims),
            'state': 'active',
            'device_id': 12,
            'device_secret': 'dev-secret-xyz',
            'server_time': iso(NOW),
            'plan': {
                'code': '30-standard',
                'name': '30 Days Standard',
                'tier': 'standard',
                'duration_days': 30,
                'max_devices': 2,
                'features': ['fb_scrape', 'advanced_export'],
            },
            'billing': response_billing,
            'license': response_license,
        }

    def test_activate_persists_encrypted_state_and_cached_reload(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        saved = self.store.load()
        self.assertEqual(saved['license_key'], RAW_KEY)
        self.assertIn('token', saved)
        # v2.1.0: state lưu device_secret/device_id để heartbeat ký bằng secret.
        self.assertEqual(saved['device_secret'], 'dev-secret-xyz')
        self.assertEqual(saved['device_id'], 12)
        self.assertEqual(self.client.device_secret, 'dev-secret-xyz')
        self.assertTrue(self.gate.is_valid())
        self.assertEqual(self.manager.last_plan['code'], '30-standard')
        self.assertEqual(self.manager.last_billing['points_remaining'], 9)
        self.assertEqual(self.manager.last_license['key_prefix'], 'SLS-STD-9F2A')
        self.assertEqual(self.manager.poll_status()['event'], 'active')

        # Fresh manager loads the cached token/metadata without network.
        store2 = StateStore(FP, 'app-salt', file_path=self.path, use_keyring=False)
        gate2 = FeatureGate(TOKEN_SECRET, FP, clock=self.timer)
        client2 = _FakeClient()
        manager2 = LicenseManager(client2, gate2, store2)
        self.assertTrue(manager2.load_cached())
        self.assertEqual(client2.license_key, RAW_KEY)
        self.assertEqual(client2.key_prefix, 'SLS-STD-9F2A')
        self.assertEqual(client2.device_secret, 'dev-secret-xyz')
        self.assertEqual(client2.device_id, 12)
        self.assertTrue(gate2.is_valid())
        self.assertEqual(gate2.operation_mode, 'online')
        self.assertEqual(manager2.last_plan['name'], '30 Days Standard')
        self.assertEqual(manager2.last_billing['points_remaining'], 9)
        self.assertEqual(manager2.poll_status()['event'], 'active')

    def test_offline_heartbeat_enters_offline_read_only_mode(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.assertEqual(self.manager.poll_status()['event'], 'active')
        self.client.heartbeat_error = NetworkError('offline')
        self.assertFalse(self.manager.heartbeat_once())
        self.assertTrue(self.manager.offline)
        # Token cache vẫn valid: đọc OK, ghi bị chặn.
        self.assertTrue(self.gate.is_valid())
        self.assertEqual(self.gate.operation_mode, 'offline_read_only')
        self.assertTrue(self.gate.writes_blocked)
        self.assertTrue(self.gate.allow_fb_scrape)
        self.assertTrue(self.gate.require_read('fb_scrape'))
        with self.assertRaises(OfflineReadOnly):
            self.gate.require('fb_scrape')
        with self.assertRaises(OfflineReadOnly):
            self.gate.require_write()
        self.assertEqual(self.manager.poll_status()['event'], 'offline')
        with self.assertRaises(OfflineReadOnly):
            self.manager.consume('fb_scan_uid', units=1, idempotency_key='idem-x')
        # Offline: consume không gọi mạng.
        self.assertEqual(self.client.calls[-1][0], 'heartbeat')

    def test_consume_updates_billing_and_emits_events(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.manager.poll_status()
        consumed = self._active_payload(billing={'points_remaining': 7})
        consumed['consumption'] = {
            'action_code': 'fb_scan_uid', 'units': 1,
            'points_deducted': 1, 'remaining_points': 7, 'replayed': False,
        }
        self.client.consume_result = consumed
        data = self.manager.consume('fb_scan_uid', units=1, idempotency_key='idem-1')
        self.assertEqual(data['consumption']['remaining_points'], 7)
        self.assertEqual(self.manager.last_billing['points_remaining'], 7)
        self.assertEqual(
            self.client.calls[-1], ('consume', 'fb_scan_uid', 1, 'idem-1'),
        )
        events = []
        while True:
            event = self.manager.poll_status()
            if event is None:
                break
            events.append(event['event'])
        self.assertIn('consume', events)
        self.assertIn('active', events)

    def test_consume_points_zero_locks_and_drops_token(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.manager.poll_status()
        self.client.consume_result = {
            'ok': True, 'state': 'expired',
            'billing': {'points_remaining': 0},
            'license': {'state': 'expired'},
            'error': {'code': 'POINTS_EXHAUSTED', 'message': 'no points'},
            'consumption': {
                'action_code': 'fb_scan_uid', 'units': 1,
                'points_deducted': 1, 'remaining_points': 0, 'replayed': False,
            },
        }
        self.manager.consume('fb_scan_uid', units=1, idempotency_key='idem-2')
        self.assertEqual(self.gate.state, 'expired')
        self.assertTrue(self.gate.writes_blocked)
        self.assertIsNone(self.store.load().get('token'))
        events = []
        while True:
            event = self.manager.poll_status()
            if event is None:
                break
            events.append(event['event'])
        self.assertIn('locked', events)

    def test_consume_api_error_propagates_and_locks_when_exhausted(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.manager.poll_status()
        self.client.consume_error = LicenseApiError(
            'not enough', code='INSUFFICIENT_POINTS', status=403,
            payload={'ok': False, 'state': 'expired',
                     'error': {'code': 'INSUFFICIENT_POINTS', 'message': 'not enough'}},
            state='expired',
        )
        with self.assertRaises(LicenseApiError) as ctx:
            self.manager.consume('fb_scan_uid', units=1, idempotency_key='idem-3')
        self.assertEqual(ctx.exception.code, 'INSUFFICIENT_POINTS')
        self.assertEqual(self.gate.state, 'expired')
        self.assertTrue(self.gate.writes_blocked)

    def test_heartbeat_revoked_locks_and_blocks_features(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.assertEqual(self.manager.poll_status()['event'], 'active')
        self.client.heartbeat_error = LicenseApiError(
            'revoked', code='LICENSE_REVOKED', status=403,
            payload={'ok': False, 'state': 'revoked',
                     'error': {'code': 'LICENSE_REVOKED', 'message': 'revoked'}},
            state='revoked',
        )
        self.assertFalse(self.manager.heartbeat_once())
        self.assertEqual(self.gate.state, 'revoked')
        self.assertTrue(self.gate.writes_blocked)
        self.assertEqual(self.manager.poll_status()['event'], 'locked')
        with self.assertRaises(LicenseInactive):
            self.gate.require('fb_scrape')
        # Token cache bị xóa khỏi state local; device credentials giữ lại.
        saved = self.store.load()
        self.assertIsNone(saved.get('token'))
        self.assertEqual(saved.get('device_secret'), 'dev-secret-xyz')

    def test_heartbeat_points_exhausted_locks_as_expired(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.manager.poll_status()
        self.client.heartbeat_error = LicenseApiError(
            'no points', code='POINTS_EXHAUSTED', status=403,
            payload={'ok': False, 'license': {'state': 'expired'},
                     'error': {'code': 'POINTS_EXHAUSTED', 'message': 'no points'}},
            state='expired',
        )
        self.assertFalse(self.manager.heartbeat_once())
        self.assertEqual(self.gate.state, 'expired')
        self.assertTrue(self.gate.writes_blocked)
        self.assertEqual(self.manager.poll_status()['event'], 'locked')

    def test_heartbeat_updates_billing_and_deactivate_clears(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.manager.poll_status()
        self.client.heartbeat_result = self._active_payload(
            billing={'points_remaining': 8},
        )
        self.assertTrue(self.manager.heartbeat_once())
        self.assertEqual(self.manager.last_billing['points_remaining'], 8)
        self.assertEqual(self.manager.poll_status()['event'], 'active')
        self.manager.deactivate()
        self.assertIsNone(self.store.load())
        self.assertEqual(self.gate.state, 'unlicensed')
        self.assertIsNone(self.client.license_key)
        self.assertIsNone(self.client.device_secret)
        self.assertIsNone(self.client.device_id)
        self.assertEqual(self.manager.last_plan, {})
        self.assertEqual(self.manager.last_billing, {})
        self.assertEqual(self.manager.last_license, {})
        self.assertEqual(self.manager.poll_status()['event'], 'deactivated')

    def test_background_heartbeat_start_stop(self):
        self.client.activate_result = self._active_payload()
        self.manager.activate(RAW_KEY)
        self.client.heartbeat_result = self._active_payload(
            billing={'points_remaining': 8},
        )
        self.manager.heartbeat_interval = 5
        thread = self.manager.start()
        self.assertTrue(thread.daemon)
        self.assertIs(self.manager.start(), thread)
        self.manager.stop(timeout=2)
        self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main()
