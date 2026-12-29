"""Tích hợp license_sdk vào app (lớp wrapper mỏng, không đụng logic bot).

Cấu hình đọc từ biến môi trường / file `.env` ở thư mục gốc app:
  LICENSE_BASE_URL, LICENSE_API_SECRET, LICENSE_TOKEN_SECRET,
  LICENSE_APP_SALT, LICENSE_APP_VERSION, LICENSE_HEARTBEAT_INTERVAL,
  LICENSE_USE_KEYRING, LICENSE_STORAGE_DIR
Xem Docs/LICENSE_SETUP.md để biết cách lấy secret từ Odoo.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover - dotenv là dependency tùy chọn
    def load_dotenv(*_args, **_kwargs):
        return False

from bot.paths import APP_DIR

from license_sdk import (
    FeatureDenied,
    LicenseApiError,
    LicenseInactive,
    NetworkError,
    bootstrap_license,
)
from license_sdk.ui_dialog import show_license_dialog

PENDING_FILE = Path(APP_DIR) / "storage" / "runtime" / "license_pending.json"

# action của app -> feature trong token license
ACTION_FEATURES = {
    "scan_uid": "fb_scrape",
    "scan_post": "fb_scrape",
    "scan_comment": "fb_scrape",
    "scan_reaction": "fb_scrape",
    "scan_groups": "fb_scrape",
    "post": "fb_scrape",
    "share": "fb_scrape",
    "sms": "crm_push",
    "export": "advanced_export",
}

# action_code gửi lên /consume (dùng chung idempotency_key khi retry cùng batch)
ACTION_CODES = {
    "scan_uid": "scan_uid",
    "scan_post": "scan_post",
    "scan_comment": "scan_comment",
    "scan_reaction": "scan_reaction",
    "scan_groups": "scan_groups",
    "post": "post",
    "share": "share",
    "sms": "sms",
    "export": "export",
}

DEFAULT_CONFIG = {
    "base_url": "",
    "api_secret": "",
    "token_secret": "",
    "app_salt": "h2-tool-fb-marketing-v1",
    "app_version": "2.0.0",
    "heartbeat_interval": 300,
    "use_keyring": True,
    "storage_dir": None,
}

_PLACEHOLDER_VALUES = {"", "REPLACE_ME", "CHANGE_ME", "TODO"}


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() not in ("0", "false", "no", "off")


def load_license_config() -> dict:
    load_dotenv(Path(APP_DIR) / ".env")
    config = dict(DEFAULT_CONFIG)
    config["base_url"] = _env("LICENSE_BASE_URL", config["base_url"])
    config["api_secret"] = _env("LICENSE_API_SECRET", config["api_secret"])
    config["token_secret"] = _env("LICENSE_TOKEN_SECRET", config["token_secret"])
    config["app_salt"] = _env("LICENSE_APP_SALT", config["app_salt"]) or config["app_salt"]
    config["app_version"] = _env("LICENSE_APP_VERSION", config["app_version"]) or config["app_version"]
    try:
        config["heartbeat_interval"] = max(
            5, int(_env("LICENSE_HEARTBEAT_INTERVAL", str(config["heartbeat_interval"])) or 300)
        )
    except ValueError:
        config["heartbeat_interval"] = 300
    config["use_keyring"] = _env_bool("LICENSE_USE_KEYRING", config["use_keyring"])
    storage_dir = _env("LICENSE_STORAGE_DIR", "")
    config["storage_dir"] = storage_dir or None
    return config


class LicenseService:
    """Bọc `bootstrap_license` / `FeatureGate` / `LicenseManager` cho app CTk.

    - Network call luôn chạy trong worker thread (không block main thread).
    - `start_task()` kiểm tra feature (đã làm trên main thread bằng `require`)
      rồi trừ quota trước khi chạy worker thật.
    - Mất mạng trong grace: ghi pending idempotency key để retry sau.
    """

    def __init__(self, config: dict | None = None):
        self.config = config or load_license_config()
        self.manager = None
        self.valid = False
        self.error = ""
        self._root = None
        self._dialog = None
        self._pending_lock = threading.Lock()
        self._retry_lock = threading.Lock()
        self._last_event = None

    # ------------------------------------------------------------------
    # Khởi động / trạng thái
    # ------------------------------------------------------------------
    def is_configured(self) -> bool:
        cfg = self.config
        required = ("base_url", "api_secret", "token_secret")
        if any(str(cfg.get(key) or "").strip() in _PLACEHOLDER_VALUES for key in required):
            return False
        return str(cfg.get("base_url") or "").startswith(("http://", "https://"))

    def _sdk_kwargs(self) -> dict:
        kwargs = {
            "base_url": self.config["base_url"],
            "api_secret": self.config["api_secret"],
            "token_secret": self.config["token_secret"],
            "app_salt": self.config["app_salt"],
            "app_version": self.config.get("app_version", ""),
            "heartbeat_interval": self.config.get("heartbeat_interval", 300),
            "use_keyring": self.config.get("use_keyring", True),
        }
        if self.config.get("storage_dir"):
            kwargs["storage_dir"] = self.config["storage_dir"]
        return kwargs

    def startup(self, root=None) -> bool:
        self._root = root
        if not self.is_configured():
            self.error = (
                "Chưa cấu hình license server. Tạo file .env ở thư mục app với "
                "LICENSE_BASE_URL / LICENSE_API_SECRET / LICENSE_TOKEN_SECRET "
                "(xem Docs/LICENSE_SETUP.md)."
            )
            print(f"[License] {self.error}")
            return False
        try:
            manager, valid = bootstrap_license(**self._sdk_kwargs())
        except Exception as exc:  # không để lỗi cấu hình làm sập app
            self.error = f"Không khởi tạo được license: {exc}"
            print(f"[License] {self.error}")
            return False
        self.manager = manager
        self.valid = bool(valid)
        self.error = ""
        self._retry_pending_async()
        return self.valid

    def shutdown(self):
        if self.manager is not None:
            try:
                self.manager.stop()
            except Exception as exc:
                print(f"[License] Lỗi khi dừng heartbeat: {exc}")

    def status_text(self) -> str:
        if not self.is_configured():
            return "License: chưa cấu hình"
        if self.manager is None:
            return "License: lỗi khởi tạo"
        gate = self.manager.gate
        claims = gate.claims or {}
        if not gate.is_valid():
            state = gate.state or "inactive"
            return f"License: {state}"
        plan = claims.get("plan_name") or claims.get("plan_code") or "-"
        remaining = gate.quota_remaining
        quota = "∞" if remaining < 0 else str(remaining)
        return f"License: {plan} · Quota: {quota}"

    def is_valid(self) -> bool:
        return bool(self.manager is not None and self.manager.gate.is_valid())

    # ------------------------------------------------------------------
    # Gate (gọi trên main thread)
    # ------------------------------------------------------------------
    def require(self, action: str, parent=None, silent: bool = False) -> bool:
        feature = ACTION_FEATURES.get(action, action)
        if self.manager is None:
            if not silent:
                self._show_warning(
                    parent,
                    "License chưa được cấu hình",
                    self.error or "Thiếu cấu hình license server (.env).",
                )
            return False
        try:
            self.manager.gate.require(feature)
            return True
        except FeatureDenied:
            if not silent:
                self._show_info(
                    parent,
                    "Tính năng không khả dụng",
                    f"Gói license hiện tại không hỗ trợ tính năng '{feature}'.",
                )
            return False
        except LicenseInactive:
            if not silent:
                self.open_dialog(parent)
            return False

    def open_dialog(self, parent=None):
        parent = parent or self._root
        if self.manager is None:
            self._show_warning(
                parent,
                "License chưa được cấu hình",
                self.error or "Thiếu cấu hình license server (.env).",
            )
            return None
        if self._dialog is not None and not getattr(self._dialog, "_closed", True):
            return self._dialog
        dialog_parent = self._root if self._root is not None else parent
        try:
            self._dialog = show_license_dialog(
                dialog_parent, self.manager, modal=True, on_close=self._on_dialog_closed,
            )
        except Exception as exc:
            self._dialog = None
            self._show_warning(parent, "License", f"Không mở được cửa sổ license: {exc}")
            return None
        return self._dialog

    def _on_dialog_closed(self):
        self._dialog = None
        self.valid = self.is_valid()

    # ------------------------------------------------------------------
    # Consume + chạy worker
    # ------------------------------------------------------------------
    def start_task(self, action: str, target, args=(), kwargs=None, on_denied=None, units: int = 1):
        """Chạy `target` trong worker thread sau khi trừ quota thành công.

        Nếu không được phép (hết quota / license khóa) thì gọi `on_denied` trên
        main thread để UI khôi phục nút bấm.
        """
        kwargs = kwargs or {}

        def runner():
            allowed = self.consume_blocking(action, units=units)
            if not allowed:
                self._schedule(on_denied)
                return
            target(*args, **kwargs)

        thread = threading.Thread(target=runner, name=f"licensed-{action}", daemon=True)
        thread.start()
        return thread

    def consume_blocking(self, action: str, units: int = 1) -> bool:
        """Trừ quota 1 batch. Trả về True nếu được phép chạy tiếp.

        Luôn gọi trong worker thread. Cùng một batch chỉ dùng một idempotency_key;
        nếu mất mạng thì lưu pending để retry sau với đúng key đó.
        """
        if self.manager is None:
            self._schedule(lambda: self.open_dialog(None))
            return False
        gate = self.manager.gate
        if not gate.is_valid():
            self._schedule(lambda: self.open_dialog(None))
            return False

        action_code = ACTION_CODES.get(action, action)
        idempotency_key = uuid.uuid4().hex

        try:
            self.manager.consume(
                units=units,
                action_code=action_code,
                idempotency_key=idempotency_key,
            )
        except LicenseInactive:
            self._schedule(lambda: self.open_dialog(None))
            return False
        except NetworkError as exc:
            # Trong grace: vẫn cho chạy và ghi pending để trừ quota sau.
            self._save_pending(action_code, units, idempotency_key)
            if gate.is_valid():
                print(f"[License] Mất mạng khi trừ quota ({action_code}); đã lưu pending: {exc}")
                return True
            self._schedule(lambda: self.open_dialog(None))
            return False
        except LicenseApiError as exc:
            code = getattr(exc, "code", "") or ""
            message = getattr(exc, "message", "") or str(exc)
            if code == "QUOTA_EXCEEDED":
                self._schedule(lambda: self._show_warning(
                    None, "Hết quota",
                    f"Đã hết quota tháng cho thao tác này.\n{message}",
                ))
            elif code == "IDEMPOTENCY_CONFLICT":
                self._schedule(lambda: self._show_error(
                    None, "Lỗi dữ liệu batch", message,
                ))
            elif code in ("LICENSE_REVOKED", "LICENSE_EXPIRED", "LICENSE_SUSPENDED"):
                self._schedule(lambda: self.open_dialog(None))
            else:
                self._schedule(lambda: self._show_warning(
                    None, "License lỗi", f"{code}: {message}",
                ))
            return False
        except Exception as exc:
            self._schedule(lambda: self._show_error(
                None, "License lỗi", str(exc),
            ))
            return False

        self._retry_pending_async()
        return True

    # ------------------------------------------------------------------
    # Pending consume khi mất mạng (giữ nguyên idempotency_key)
    # ------------------------------------------------------------------
    def _load_pending(self) -> list:
        try:
            with PENDING_FILE.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _write_pending(self, entries: list):
        try:
            PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
            temp = PENDING_FILE.with_suffix(".tmp")
            with temp.open("w", encoding="utf-8") as handle:
                json.dump(entries, handle, ensure_ascii=False, indent=2)
            os.replace(temp, PENDING_FILE)
        except Exception as exc:
            print(f"[License] Không ghi được pending consume: {exc}")

    def _save_pending(self, action_code: str, units: int, idempotency_key: str):
        with self._pending_lock:
            entries = self._load_pending()
            entries.append({
                "action_code": action_code,
                "units": units,
                "idempotency_key": idempotency_key,
                "created_at": int(time.time()),
            })
            self._write_pending(entries)

    def _retry_pending_async(self):
        if self.manager is None:
            return
        if not self._retry_lock.acquire(blocking=False):
            return

        def runner():
            try:
                self._retry_pending()
            finally:
                self._retry_lock.release()

        threading.Thread(target=runner, name="license-pending-retry", daemon=True).start()

    def _retry_pending(self):
        with self._pending_lock:
            entries = self._load_pending()
        if not entries:
            return
        done_keys = set()
        for entry in entries:
            key = str(entry.get("idempotency_key") or "")
            try:
                self.manager.consume(
                    units=int(entry.get("units", 1)),
                    action_code=str(entry.get("action_code") or "default"),
                    idempotency_key=key,
                )
                done_keys.add(key)
            except NetworkError:
                pass  # vẫn mất mạng: giữ lại chờ lần sau
            except LicenseInactive:
                pass  # license đang khóa: giữ lại chờ gia hạn/mở khóa
            except LicenseApiError as exc:
                code = getattr(exc, "code", "") or ""
                if code in ("QUOTA_EXCEEDED", "IDEMPOTENCY_CONFLICT"):
                    print(f"[License] Bỏ pending {key}: {code}")
                    done_keys.add(key)
                elif self.manager.gate.is_valid():
                    pass
                else:
                    print(f"[License] Bỏ pending {key}: {code}")
                    done_keys.add(key)
            except Exception as exc:
                print(f"[License] Retry pending lỗi: {exc}")
        if not done_keys:
            return
        with self._pending_lock:
            current = self._load_pending()
            merged = [
                item for item in current
                if str(item.get("idempotency_key") or "") not in done_keys
            ]
            self._write_pending(merged)

    # ------------------------------------------------------------------
    # Main-thread helpers
    # ------------------------------------------------------------------
    def _schedule(self, callback):
        if callback is None:
            return
        root = self._root
        if root is None:
            return
        try:
            root.after(0, callback)
        except Exception:
            pass

    def _show_info(self, parent, title, message):
        from tkinter import messagebox
        try:
            messagebox.showinfo(title, message, parent=parent or self._root)
        except Exception:
            pass

    def _show_warning(self, parent, title, message):
        from tkinter import messagebox
        try:
            messagebox.showwarning(title, message, parent=parent or self._root)
        except Exception:
            pass

    def _show_error(self, parent, title, message):
        from tkinter import messagebox
        try:
            messagebox.showerror(title, message, parent=parent or self._root)
        except Exception:
            pass
