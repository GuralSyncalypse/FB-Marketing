import queue
import threading
import time

from .crypto import license_key_prefix
from .errors import (
    LicenseApiError,
    LicenseInactive,
    NetworkError,
    TokenError,
)


class LicenseManager:
    """Coordinates client, gate, encrypted storage and background heartbeat.

    All network calls are blocking by design; call `activate`, `heartbeat_once`
    or `consume` from a worker thread (the UI dialog does this automatically).
    The background heartbeat daemon pushes status events into `status_queue`.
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
        if state.get('license_key'):
            self.client.set_license_key(
                state['license_key'], key_prefix=state.get('key_prefix'),
            )
        elif state.get('key_prefix') and not self.client.key_prefix:
            self.client.key_prefix = state['key_prefix']
        try:
            valid = self.gate.load_token(state['token'])
        except TokenError as exc:
            self._emit('error', code='INVALID_CACHED_TOKEN', message=str(exc))
            return False
        if valid:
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
        }
        self.store.save(state)
        if not valid:
            self._emit(
                'inactive', state=self.gate.state, reason=self.gate.locked_reason,
            )
        return valid

    # ------------------------------------------------------------------
    # Operations (blocking; call from worker thread in GUI apps)
    # ------------------------------------------------------------------
    def activate(self, license_key):
        data = self.client.activate(license_key)
        if not self.client.license_key:
            self.client.set_license_key(license_key)
        if not self.client.key_prefix:
            self.client.key_prefix = license_key_prefix(license_key)
        self._store_auth_payload(data, license_key=self.client.license_key or license_key)
        self._emit('active', response=data, claims=self.gate.claims)
        return data

    def heartbeat_once(self):
        try:
            data = self.client.heartbeat()
        except NetworkError as exc:
            if self.gate.is_valid():
                self._emit(
                    'offline', grace_until=(self.gate.claims or {}).get('grace_until'),
                    message=str(exc),
                )
            else:
                self._emit(
                    'offline_expired', state=self.gate.state,
                    reason=self.gate.locked_reason, message=str(exc),
                )
            return False
        except LicenseApiError as exc:
            payload = exc.payload if isinstance(exc.payload, dict) else {}
            if exc.state and not payload.get('state'):
                payload = dict(payload, state=exc.state)
            self.gate.update_from_payload(payload)
            state = self.gate.state
            if state in ('revoked', 'expired', 'suspended'):
                self._emit('locked', state=state, code=exc.code, message=exc.message)
            else:
                self._emit('error', code=exc.code, message=exc.message, state=state)
            return False
        except Exception as exc:
            self._emit('error', code='HEARTBEAT_ERROR', message=str(exc))
            return False
        try:
            valid = self._store_auth_payload(data)
        except Exception as exc:
            self._emit('error', code='STORAGE_ERROR', message=str(exc))
            return False
        if valid:
            self._emit('active', response=data, claims=self.gate.claims)
        return valid

    def consume(self, units=1, action_code='default', idempotency_key=None):
        if not self.gate.is_valid():
            raise LicenseInactive(
                self.gate.locked_reason or 'inactive', state=self.gate.state,
            )
        try:
            data = self.client.consume(
                units=units, action_code=action_code, idempotency_key=idempotency_key,
            )
        except LicenseApiError as exc:
            payload = exc.payload if isinstance(exc.payload, dict) else {}
            if exc.state and not payload.get('state'):
                payload = dict(payload, state=exc.state)
            self.gate.update_from_payload(payload)
            if self.gate.state in ('revoked', 'expired', 'suspended'):
                self._emit(
                    'locked', state=self.gate.state, code=exc.code, message=exc.message,
                )
            elif exc.code == 'LICENSE_REVOKED':
                self._emit('locked', state='revoked', code=exc.code, message=exc.message)
            raise
        self.gate.update_quota(data)
        self._emit('consume', response=data)
        return data

    def deactivate(self):
        self.store.clear()
        self.gate.clear()
        self.client.set_license_key(None, key_prefix=None)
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
