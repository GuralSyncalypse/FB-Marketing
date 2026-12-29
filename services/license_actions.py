"""Module trung tâm cho mọi hành động cần license/quota.

Mọi screen chỉ cần gọi:
  - `license_require_action(controller, action, parent)` trước khi bắt đầu
    (kiểm tra license + feature trên main thread).
  - `license_run_action(controller, action, target, args=..., on_denied=...)`
    để trừ quota trong worker thread rồi chạy `target`.

Fallback thread thuần khi `controller` không phải App thật (unit test dùng
controller giả), nhờ vậy logic nghiệp vụ trong screen không bị phụ thuộc SDK.
"""

from __future__ import annotations

import threading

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


def feature_for_action(action: str) -> str:
    return ACTION_FEATURES.get(action, action)


def action_code_for(action: str) -> str:
    return ACTION_CODES.get(action, action)


def license_require_action(controller, action: str, parent=None, silent: bool = False) -> bool:
    """Kiểm tra license/feature cho `action` (gọi trên main thread).

    Trả về False nếu bị chặn (chưa cấu hình, gói không có feature, license khóa).
    """
    require = getattr(controller, "license_require", None)
    if require is None:
        return True
    return bool(require(action, parent, silent=silent))


def license_run_action(
    controller,
    action: str,
    target,
    args=(),
    on_denied=None,
    units: int = 1,
) -> bool:
    """Trừ quota cho `action` trong worker thread rồi chạy `target(*args)`.

    `on_denied` được gọi trên main thread khi không được phép chạy (hết quota /
    license khóa) để screen khôi phục trạng thái nút bấm.
    """
    run = getattr(controller, "start_licensed_task", None)
    if run is not None:
        run(action, target, args=args, on_denied=on_denied, units=units)
        return True
    threading.Thread(target=target, args=args, daemon=True).start()
    return True
