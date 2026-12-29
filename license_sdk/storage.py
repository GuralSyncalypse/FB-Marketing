import base64
import hashlib
import hmac
import json
import os
import tempfile
from pathlib import Path

from .errors import StorageError


def _xor_stream(data, key, nonce):
    output = bytearray()
    counter = 0
    while len(output) < len(data):
        block = hmac.new(
            key, nonce + counter.to_bytes(8, 'big'), hashlib.sha256,
        ).digest()
        output.extend(block)
        counter += 1
    return bytes(a ^ b for a, b in zip(data, output))


class StateStore:
    """Store signed/encrypted license state.

    Prefers the OS keyring when available; otherwise falls back to a local file
    authenticated with HMAC and bound to the device fingerprint hash.
    """

    def __init__(self, fingerprint_hash, app_salt, service_name='sales-license-sdk',
                 account=None, file_path=None, use_keyring=True):
        if not fingerprint_hash:
            raise ValueError('fingerprint_hash is required.')
        if not app_salt:
            raise ValueError('app_salt is required.')
        self.fingerprint_hash = str(fingerprint_hash)
        self.app_salt = str(app_salt)
        self.service_name = service_name
        self.account = account or self.fingerprint_hash[:24]
        default_dir = Path.home() / '.sales_license_sdk'
        self.file_path = Path(file_path) if file_path else (
            default_dir / ('state_%s.dat' % self.fingerprint_hash[:16])
        )
        self.use_keyring = use_keyring
        self._enc_key = hashlib.sha256(
            ('enc:%s:%s' % (self.app_salt, self.fingerprint_hash)).encode('utf-8')
        ).digest()
        self._mac_key = hashlib.sha256(
            ('mac:%s:%s' % (self.app_salt, self.fingerprint_hash)).encode('utf-8')
        ).digest()

    # ------------------------------------------------------------------
    # Envelope helpers
    # ------------------------------------------------------------------
    def _pack(self, state):
        plaintext = json.dumps(
            state, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        ).encode('utf-8')
        nonce = os.urandom(16)
        cipher = _xor_stream(plaintext, self._enc_key, nonce)
        body = b'v1|' + nonce + b'|' + cipher
        mac = hmac.new(self._mac_key, body, hashlib.sha256).hexdigest()
        envelope = {
            'v': 1,
            'n': base64.b64encode(nonce).decode('ascii'),
            'd': base64.b64encode(cipher).decode('ascii'),
            'm': mac,
        }
        return json.dumps(envelope, separators=(',', ':'))

    def _unpack(self, text):
        try:
            envelope = json.loads(text)
        except (TypeError, ValueError):
            raise StorageError('Local license state is not valid JSON.')
        if not isinstance(envelope, dict) or envelope.get('v') != 1:
            raise StorageError('Unsupported local license state format.')
        try:
            nonce = base64.b64decode(envelope['n'], validate=True)
            cipher = base64.b64decode(envelope['d'], validate=True)
        except (KeyError, ValueError, TypeError):
            raise StorageError('Local license state is malformed.')
        body = b'v1|' + nonce + b'|' + cipher
        expected = hmac.new(self._mac_key, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(envelope.get('m') or '')):
            raise StorageError('Local license state failed integrity check.')
        try:
            plaintext = _xor_stream(cipher, self._enc_key, nonce).decode('utf-8')
            state = json.loads(plaintext)
        except (ValueError, UnicodeDecodeError):
            raise StorageError('Local license state could not be decoded.')
        if not isinstance(state, dict):
            raise StorageError('Local license state has an invalid shape.')
        return state

    # ------------------------------------------------------------------
    # Keyring helpers
    # ------------------------------------------------------------------
    def _keyring(self):
        if not self.use_keyring:
            return None
        try:
            import keyring
            return keyring
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def save(self, state):
        if not isinstance(state, dict):
            raise StorageError('License state must be a dictionary.')
        blob = self._pack(state)
        keyring = self._keyring()
        if keyring is not None:
            try:
                keyring.set_password(self.service_name, self.account, blob)
                return
            except Exception:
                # Fall back to the signed local file.
                pass
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix='.license-', suffix='.tmp', dir=str(self.file_path.parent),
            )
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                    handle.write(blob)
                os.replace(tmp_path, str(self.file_path))
                try:
                    os.chmod(str(self.file_path), 0o600)
                except OSError:
                    pass
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
        except OSError as exc:
            raise StorageError('Unable to persist license state: %s' % exc)

    def load(self):
        keyring = self._keyring()
        if keyring is not None:
            try:
                blob = keyring.get_password(self.service_name, self.account)
                if blob:
                    return self._unpack(blob)
            except StorageError:
                raise
            except Exception:
                pass
        if not self.file_path.exists():
            return None
        try:
            blob = self.file_path.read_text(encoding='utf-8')
        except OSError as exc:
            raise StorageError('Unable to read license state: %s' % exc)
        return self._unpack(blob)

    def clear(self):
        keyring = self._keyring()
        if keyring is not None:
            try:
                keyring.delete_password(self.service_name, self.account)
            except Exception:
                pass
        try:
            if self.file_path.exists():
                self.file_path.unlink()
        except OSError as exc:
            raise StorageError('Unable to remove license state: %s' % exc)
