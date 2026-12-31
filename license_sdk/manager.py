import queue
import threading
import time

from .crypto import license_key_prefix
from .errors import (
    LicenseApiError,
    LicenseConfigError,
    LicenseInactive,
    NetworkError,
    OfflineReadOnly,
    TokenError,
)


class LicenseManager:
    """Coordinates client, gate, encrypted storage and background heartbeat.

    v2.2 contract: `/activate`, `/heartbeat` and `/consume`. Points are billed
    server-side on a 24h cycle; billable actions deduct points via `/consume`
    with an idempotency key and are blocked while offline (OfflineReadOnly).
    All network calls are blocking by design; call `activate`, `heartbeat_once`
    or `consume` from a worker thread (the UI dialog does that for activate and
    heartbeat). The background heartbeat daemon pushes status events into
    `status_queue`.
    """

    def __init__(self, client, gate, store, heartbeat_interval=300,
                 app_version=None, status_queue=None):
        self.client = client
        self.gate = gate
        self.store = store
        self.heartbeat_interval = max(int(heartbeat_interval), 5)
        if app_version is not None:
            self.client.app_version = str(app_version)
        self.status_queue = status_queue if status_queue is not None else queue.Queue()
        self._thread = None
        self._stop_event = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._last_status = {'event': 'uninitialized'}
        self.offline = False
        self.last_plan = {}
        self.last_billing = {}
        self.last_license = {}

    # ------------------------------------------------------------------
    # Server response metadata (display snapshot; server is authoritative)
    # ------------------------------------------------------------------
    def _apply_metadata(self, data):
        if not isinstance(data, dict):
            return
        plan = data.get('plan')
        if isinstance(plan, dict):
            self.last_plan = dict(plan)
        billing = data.get('billing')
        if isinstance(billing, dict):
            self.last_billing = dict(billing)
        license_data = data.get('license')
        if isinstance(license_data, dict):
            self.last_license = dict(license_data)

    # ------------------------------------------------------------------
    # Status helpers
    # ------------------------------------------------------------------
    def _emit(self, event, **data):
        message = {'event': event, 'timestamp': time.time()}
        message.update(data)
        self._last_status = message
        self.status_queue.put(message)
        return message

    @property
    def last_status(self):
        return dict(self._last_status)

    def poll_status(self, timeout=0):
        try:
            if timeout:
                return self.status_queue.get(timeout=timeout)
            return self.status_queue.get_nowait()
        except queue.Empty:
            return None

    # ------------------------------------------------------------------
    # Cached state / startup
    # ------------------------------------------------------------------
    def load_cached(self):
        try:
            state = self.store.load()
        except Exception as exc:
            self._emit('error', code='STORAGE_ERROR', message=str(exc))
            return False
        if not state or not state.get('token'):
            self._emit('unlicensed')
            return False
        if isinstance(state.get('plan'), dict):
            self.last_plan = dict(state['plan'])
        if isinstance(state.get('billing'), dict):
            self.last_billing = dict(state['billing'])
        if isinstance(state.get('license'), dict):
            self.last_license = dict(state['license'])
        if state.get('license_key'):
            self.client.set_license_key(
                state['license_key'], key_prefix=state.get('key_prefix'),
            )
        elif state.get('key_prefix') and not self.client.key_prefix:
            self.client.key_prefix = state['key_prefix']
        # v2.1.0: khôi phục device_secret/device_id/clock_offset để heartbeat ký
        # bằng secret thiết bị.
        if hasattr(self.client, 'set_device_state'):
            self.client.set_device_state(
                device_secret=state.get('device_secret'),
                device_id=state.get('device_id'),
                clock_offset=state.get('clock_offset'),
            )
        try:
            valid = self.gate.load_token(state['token'])
        except TokenError as exc:
            self._emit('error', code='INVALID_CACHED_TOKEN', message=str(exc))
            return False
        if valid:
            self.gate.set_operation_mode('online')
            self._emit('active', claims=self.gate.claims)
        else:
            self._emit(
                'inactive', state=self.gate.state, reason=self.gate.locked_reason,
            )
        return valid

    def _store_auth_payload(self, data, license_key=None):
        token = data.get('token') if isinstance(data, dict) else None
        if not token:
            return False
        valid = self.gate.load_token(token)
        state = {
            'token': token,
            'license_key': license_key or self.client.license_key,
            'key_prefix': self.client.key_prefix,
            'saved_at': int(time.time()),
            'device_secret': getattr(self.client, 'device_secret', None),
            'device_id': getattr(self.client, 'device_id', None),
            'clock_offset': getattr(self.client, 'clock_offset', 0.0),
            'plan': dict(self.last_plan),
            'billing': dict(self.last_billing),
            'license': dict(self.last_license),
        }
        self.store.save(state)
        if not valid:
            self._emit(
                'inactive', state=self.gate.state, reason=self.gate.locked_reason,
            )
        return valid

    def _drop_cached_token(self):
        """Remove the cached token from local state (keep device credentials).

        v2.1.0: khi server báo revoked/expired/suspended, token cũ không được
        dùng lại; device_secret/device_id vẫn giữ để heartbeat có thể mở lại
        sau khi admin Resume, hoặc app yêu cầu activate lại.
        """
        try:
            saved = self.store.load()
            if isinstance(saved, dict) and saved.get('token'):
                saved['token'] = None
                self.store.save(saved)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Operations (blocking; call from worker thread in GUI apps)
    # ------------------------------------------------------------------
    def activate(self, license_key):
        data = self.client.activate(license_key)
        if not self.client.license_key:
            self.client.set_license_key(license_key)
        if not self.client.key_prefix:
            self.client.key_prefix = license_key_prefix(license_key)
        self.offline = False
        self.gate.set_operation_mode('online')
        self._apply_metadata(data)
        self._store_auth_payload(data, license_key=self.client.license_key or license_key)
        self._emit('active', response=data, claims=self.gate.claims)
        return data

    def heartbeat_once(self):
        try:
            data = self.client.heartbeat()
        except LicenseConfigError as exc:
            # Thiếu device_secret (state cũ / chưa activate) → không retry mạng.
            self._emit('error', code='DEVICE_SECRET_MISSING', message=str(exc))
            return False
        except NetworkError as exc:
            # v2.1.0: OfflineReadOnly — chặn ghi, vẫn cho đọc cache local.
            self.offline = True
            self.gate.set_operation_mode('offline_read_only')
            self._emit('offline', message=str(exc))
            return False
        except LicenseApiError as exc:
            self.offline = False
            payload = exc.payload if isinstance(exc.payload, dict) else {}
            if exc.state and not payload.get('state'):
                payload = dict(payload, state=exc.state)
            self._apply_metadata(payload)
            self.gate.update_from_payload(payload)
            state = self.gate.state
            if state in ('revoked', 'expired', 'suspended', 'inactive'):
                # Server khóa license → xóa token cache khỏi state local.
                self._drop_cached_token()
                self._emit('locked', state=state, code=exc.code, message=exc.message)
            else:
                self._emit('error', code=exc.code, message=exc.message, state=state)
            return False
        except Exception as exc:
            self._emit('error', code='HEARTBEAT_ERROR', message=str(exc))
            return False
        self.offline = False
        self.gate.set_operation_mode('online')
        self._apply_metadata(data)
        try:
            valid = self._store_auth_payload(data)
        except Exception as exc:
            self._emit('error', code='STORAGE_ERROR', message=str(exc))
            return False
        if valid:
            self._emit('active', response=data, claims=self.gate.claims)
        return valid

    def consume(self, action_code='default', units=1, idempotency_key=None):
        """Deduct points for a billable action (blocking; worker thread only).

        Raises OfflineReadOnly when offline, LicenseInactive when the license is
        not usable, LicenseApiError (e.g. INSUFFICIENT_POINTS,
        FEATURE_NOT_ALLOWED) on server rejection. When points reach zero the
        server returns state=expired without a token: the gate is locked and the
        cached token is dropped before returning the response.
        """
        if not isinstance(action_code, str) or not action_code.strip():
            raise ValueError('action_code is required.')
        if self.offline or self.gate.offline_read_only:
            raise OfflineReadOnly('offline_read_only', state=self.gate.state)
        if not self.gate.is_valid():
            raise LicenseInactive(
                self.gate.locked_reason or 'inactive', state=self.gate.state,
            )
        try:
            data = self.client.consume(
                units=units, action_code=action_code.strip(),
                idempotency_key=idempotency_key,
            )
        except NetworkError as exc:
            self.offline = True
            self.gate.set_operation_mode('offline_read_only')
            self._emit('offline', message=str(exc))
            raise OfflineReadOnly('offline_read_only', state=self.gate.state)
        except LicenseApiError as exc:
            payload = exc.payload if isinstance(exc.payload, dict) else {}
            if exc.state and not payload.get('state'):
                payload = dict(payload, state=exc.state)
            self._apply_metadata(payload)
            self.gate.update_from_payload(payload)
            state = self.gate.state
            if state in ('revoked', 'expired', 'suspended', 'inactive'):
                self._drop_cached_token()
                self._emit(
                    'locked', state=state, code=exc.code, message=exc.message,
                )
            raise
        self._apply_metadata(data)
        license_data = data.get('license') if isinstance(data.get('license'), dict) else {}
        state = data.get('state') or license_data.get('state')
        token = data.get('token')
        if token:
            self._store_auth_payload(data)
            self._emit('consume', response=data)
            self._emit('active', response=data, claims=self.gate.claims)
            return data
        self.gate.update_from_payload(data)
        self._emit('consume', response=data)
        if state in ('revoked', 'expired', 'suspended', 'inactive'):
            self._drop_cached_token()
            self._emit(
                'locked', state=state,
                code=(data.get('error') or {}).get('code') if isinstance(data.get('error'), dict) else None,
                message=(data.get('error') or {}).get('message') if isinstance(data.get('error'), dict) else None,
            )
        return data

    def deactivate(self):
        self.store.clear()
        self.gate.clear()
        self.client.set_license_key(None, key_prefix=None)
        if hasattr(self.client, 'clear_device_state'):
            self.client.clear_device_state()
        self.last_plan = {}
        self.last_billing = {}
        self.last_license = {}
        self.offline = False
        self._emit('deactivated')

    # ------------------------------------------------------------------
    # Background heartbeat daemon
    # ------------------------------------------------------------------
    def _run(self):
        while not self._stop_event.is_set():
            self.heartbeat_once()
            if self._stop_event.wait(self.heartbeat_interval):
                break

    def start(self):
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                return self._thread
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run, name='license-heartbeat', daemon=True,
            )
            self._thread.start()
            return self._thread

    def stop(self, timeout=2.0):
        with self._lifecycle_lock:
            self._stop_event.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout)
        return True
