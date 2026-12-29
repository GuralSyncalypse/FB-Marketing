import hashlib
import json
import os
import platform
import uuid


def _machine_id():
    """Best-effort stable OS machine id. Returns '' if unavailable."""
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r'SOFTWARE\Microsoft\Cryptography',
            ) as key:
                value, _ = winreg.QueryValueEx(key, 'MachineGuid')
                return str(value)
        except Exception:
            pass
    for path in ('/etc/machine-id', '/var/lib/dbus/machine-id'):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                value = handle.read().strip()
            if value:
                return value
        except OSError:
            continue
    return ''


def collect_fingerprint_material():
    """Collect stable OS/hardware attributes (no hostname/user name)."""
    try:
        node = format(uuid.getnode(), '012x')
    except Exception:
        node = ''
    return {
        'system': platform.system(),
        'machine': platform.machine(),
        'processor': platform.processor() or '',
        'node': node,
        'machine_id': _machine_id(),
    }


def compute_fingerprint_hash(app_salt, extra=None):
    """Return a stable SHA-256 fingerprint bound to the application salt."""
    if not app_salt or not str(app_salt).strip():
        raise ValueError('app_salt is required for device fingerprinting.')
    material = collect_fingerprint_material()
    material['app_salt'] = str(app_salt)
    if extra:
        material['extra'] = str(extra)
    canonical = json.dumps(material, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()
