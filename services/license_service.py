"""Tích hợp license_sdk vào app (lớp wrapper mỏng, không đụng logic bot).

Cấu hình đọc từ biến môi trường / file `.env` ở thư mục gốc app:
  LICENSE_BASE_URL, LICENSE_API_SECRET, LICENSE_TOKEN_SECRET,
  LICENSE_APP_SALT, LICENSE_APP_VERSION, LICENSE_HEARTBEAT_INTERVAL,
  LICENSE_USE_KEYRING, LICENSE_STORAGE_DIR
Xem Docs/LICENSE_SETUP.md để biết cách lấy secret từ Odoo.

Contract v2.2.0 (Docs/README_LICENSE.md, Docs/APP_INTEGRATION.md):
  - Server có `/activate`, `/heartbeat` và `/consume`.
  - Điểm duy trì được server trừ theo chu kỳ 24h (exact-hour billing); action
    đặc thù gọi `manager.consume(action_code, units, idempotency_key)` trong
    worker thread (không có offline grace cho consume).
  - `/activate` trả `device_secret`/`device_id`; `/heartbeat` và `/consume` ký
    bằng `device_secret`, timestamp cộng `clock_offset` từ `server_time`.
  - Mất mạng → `OfflineReadOnly`: chặn ghi/quét/xuất/consume, vẫn cho đọc cache
    local qua `gate.require_read(...)`; token cache vẫn valid tới khi hết `exp`.
  - `manager.last_billing {points_remaining, next_billing_at, ...}`,
    `manager.last_plan`, `manager.last_license` là snapshot hiển thị từ
    response server gần nhất.
  - Token chỉ chứa sub/device_id/plan_code/tier/features/fingerprint_hash/iat/exp.
"""

from __future__ import annotations

import os
import threading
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
    OfflineReadOnly,
    bootstrap_license,
)
from license_sdk.ui_dialog import show_license_dialog

from services.license_actions import (
    ACTION_CODES,
    ACTION_FEATURES,
    action_code_for,
    feature_for_action,
)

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

    - Network call (activate/heartbeat/consume) luôn chạy trong worker thread
      của SDK hoặc dialog, không block main thread.
    - `start_task()` gọi `manager.consume` cho action_code tương ứng trước khi
      chạy worker thật; không có offline grace cho ghi/consume.
    - Billing/plan/license snapshot lấy từ `manager.last_*` để hiển thị.
    """

    def __init__(self, config: dict | None = None):
        self.config = config or load_license_config()
        self.manager = None
        self.valid = False
        self.error = ""
        self._root = None
        self._dialog = None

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
        return self.valid

    def shutdown(self):
        if self.manager is not None:
            try:
                self.manager.stop()
            except Exception as exc:
                print(f"[License] Lỗi khi dừng heartbeat: {exc}")

    def billing_info(self) -> dict:
        """Snapshot billing/points mới nhất từ response server (chỉ để hiển thị)."""
        billing = dict(getattr(self.manager, "last_billing", None) or {})
        return {
            "points_remaining": billing.get("points_remaining"),
            "next_billing_at": billing.get("next_billing_at"),
            "last_billed_at": billing.get("last_billed_at"),
            "activated_at": billing.get("activated_at"),
            "billing_tz": billing.get("billing_tz"),
        }

    def is_offline(self) -> bool:
        return bool(getattr(self.manager, "offline", False))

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
        plan = dict(getattr(self.manager, "last_plan", None) or {})
        plan_name = plan.get("name") or plan.get("code") or claims.get("plan_code") or "-"
        points = self.billing_info()["points_remaining"]
        points_text = "-" if points is None else str(points)
        text = f"License: {plan_name} · Điểm: {points_text}"
        if self.is_offline():
            text += " · Offline"
        return text

    def is_valid(self) -> bool:
        return bool(self.manager is not None and self.manager.gate.is_valid())

    # ------------------------------------------------------------------
    # Gate (gọi trên main thread)
    # ------------------------------------------------------------------
    def require(self, action: str, parent=None, silent: bool = False) -> bool:
        feature = feature_for_action(action)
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
        except OfflineReadOnly:
            if not silent:
                self._show_warning(
                    parent,
                    "Offline (chỉ đọc)",
                    "Không kết nối được license server. Chế độ offline chỉ cho "
                    "đọc dữ liệu cache; thao tác quét/ghi/xuất bị chặn.",
                )
            return False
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
    def start_task(self, action: str, target, args=(), kwargs=None, on_denied=None,
                   units: int = 1):
        """Chạy `target` trong worker thread sau khi `/consume` thành công.

        Sinh một `idempotency_key` cho mỗi batch và giữ nguyên khi SDK retry
        cùng request. Nếu không được phép (hết điểm / license khóa / offline)
        thì gọi `on_denied` trên main thread để UI khôi phục nút bấm.
        """
        kwargs = kwargs or {}
        if (
            self.manager is None
            or not self.is_valid()
            or getattr(self.manager.gate, "writes_blocked", False)
            or self.is_offline()
        ):
            self._schedule(on_denied)
            return None

        action_code = action_code_for(action)
        idempotency_key = uuid.uuid4().hex

        def runner():
            try:
                self.manager.consume(
                    action_code,
                    units=units,
                    idempotency_key=idempotency_key,
                )
            except (OfflineReadOnly, NetworkError):
                self._schedule(on_denied)
                self._schedule(lambda: self._show_warning(
                    None,
                    "Offline (chỉ đọc)",
                    "Không kết nối được license server. Thao tác quét/ghi/xuất "
                    "bị chặn cho tới khi kết nối lại.",
                ))
                return
            except LicenseInactive:
                self._schedule(on_denied)
                self._schedule(lambda: self.open_dialog(None))
                return
            except LicenseApiError as exc:
                self._schedule(on_denied)
                code = getattr(exc, "code", "") or ""
                message = getattr(exc, "message", "") or str(exc)
                if code == "INSUFFICIENT_POINTS":
                    self._schedule(lambda: self._show_warning(
                        None,
                        "Hết điểm",
                        f"Không đủ điểm cho thao tác này.\n{message}",
                    ))
                elif code == "FEATURE_NOT_ALLOWED":
                    self._schedule(lambda: self._show_info(
                        None,
                        "Tính năng không khả dụng",
                        f"Gói license hiện tại không hỗ trợ thao tác '{action_code}'.\n{message}",
                    ))
                elif code in (
                    "LICENSE_REVOKED", "LICENSE_EXPIRED", "LICENSE_SUSPENDED",
                    "POINTS_EXHAUSTED", "DEVICE_REVOKED", "DEVICE_LIMIT_REACHED",
                ):
                    self._schedule(lambda: self.open_dialog(None))
                elif code in ("IDEMPOTENCY_CONFLICT", "ACTION_NOT_FOUND"):
                    self._schedule(lambda: self._show_error(
                        None, "License lỗi", f"{code}: {message}",
                    ))
                else:
                    self._schedule(lambda: self._show_warning(
                        None, "License lỗi", f"{code}: {message}",
                    ))
                return
            except Exception as exc:
                self._schedule(on_denied)
                self._schedule(lambda: self._show_error(
                    None, "License lỗi", str(exc),
                ))
                return

            target(*args, **kwargs)

        thread = threading.Thread(
            target=runner,
            name=f"licensed-{action}",
            daemon=True,
        )
        thread.start()
        return thread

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
