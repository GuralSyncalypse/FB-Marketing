# license_sdk

Package độc lập (chỉ dùng thư viện chuẩn Python) để tích hợp license với app
`tkinter` hiện có. Không phụ thuộc Odoo, không import `tkinter` trừ khi dùng
`ui_dialog`.

> Hướng dẫn tích hợp đầy đủ cho team app (luồng nghiệp vụ, code mẫu, bảng lỗi,
> checklist test): [`APP_INTEGRATION.md`](APP_INTEGRATION.md).

## Thành phần

| File | Chức năng |
|---|---|
| `fingerprint.py` | Tạo `fingerprint_hash` ổn định theo OS/hardware + `app_salt` |
| `client.py` | Gọi `activate`, `heartbeat`, `consume` (timeout, retry backoff, ký HMAC) |
| `storage.py` | Lưu token/state đã mã hóa + MAC; ưu tiên OS keyring, fallback file local |
| `guards.py` | `FeatureGate`: verify token, kiểm tra state/grace_until, gate feature/quota |
| `manager.py` | `LicenseManager`: load cache, heartbeat daemon (`queue.Queue`), consume, deactivate |
| `integration.py` | `create_license_manager` / `bootstrap_license` helper cho entrypoint |
| `ui_dialog.py` | Modal tkinter: nhập key, plan/hạn/quota, Refresh/Deactivate/Activate |
| `tests/test_sdk.py` | Unittest cho verify token, offline grace, storage, client, manager |

## Cấu hình & khởi động trong app tkinter

```python
import queue
from license_sdk import bootstrap_license
from license_sdk.ui_dialog import show_license_dialog

manager, valid = bootstrap_license(
    base_url='https://odoo.example.com',
    api_secret=API_SECRET,        # sales_license_control.api_secret
    token_secret=TOKEN_SECRET,    # sales_license_control.token_secret
    app_salt='my-tkinter-app-v1',
    app_version='2.0.0',
    heartbeat_interval=300,
)

if not valid:
    show_license_dialog(root, manager)  # không block network trên main thread
```

`bootstrap_license` verify cached token, mở heartbeat daemon nền (daemon thread,
không chạy mạng trên main thread) và đẩy status vào `manager.status_queue`.

## Hook tối thiểu

1. **Trước khi quét / xuất / đẩy CRM:**

```python
from license_sdk import FeatureDenied, LicenseInactive

try:
    manager.gate.require('fb_scrape')
    if mode == 'crm_sync':
        manager.gate.require('crm_push')
    if mode == 'multi_source':
        manager.gate.require('multi_source')
    if mode == 'advanced_export':
        manager.gate.require('advanced_export')
except (LicenseInactive, FeatureDenied) as exc:
    # Khóa thao tác, hiển thị thông báo; dữ liệu đang hiển thị giữ nguyên
    show_license_dialog(root, manager)
    return

# Gọi consume trong worker thread (không gọi trên main thread tkinter):
# idempotency_key nên sinh 1 lần cho mỗi batch và giữ nguyên khi retry.
idem = new_batch_idempotency_key()
manager.consume(units=batch_size, action_code='fb_scrape_batch', idempotency_key=idem)
```

2. **Khi heartbeat trả revoked/expired/suspended hoặc mất mạng quá
   `grace_until`:** `manager.gate.writes_blocked` thành `True`,
   `gate.require(...)`/`manager.consume(...)` raise `LicenseInactive`. UI có thể
   poll `manager.poll_status()` hoặc dialog tự poll để cập nhật trạng thái; dữ liệu
   đã hiển thị không bị xóa.

3. **UI không bị block khi mất mạng:** `LicenseDialog` chạy mọi network call trong
   worker thread và cập nhật widget qua `root.after(0, ...)`. Khi offline trong
   `grace_until`, `gate.is_valid()` vẫn `True` và app tiếp tục dùng token cache.

## Ghi chú thiết kế

- `api_secret` và `token_secret` là HMAC shared secret (cấu hình trong
  `ir.config_parameter` của Odoo). Có thể thay token sang asymmetric sau này mà
  không đổi API.
- State lưu local được mã hóa (HMAC-SHA256 keystream) + MAC và gắn với
  `fingerprint_hash`; keyring OS được ưu tiên nếu import được và backend hoạt
  động, nếu không sẽ fallback file `~/.sales_license_sdk/state_<fp>.dat`.
- Không ghi raw license key vào log.
- `monthly_quota` tính theo `units` truyền vào `consume`; `0` = không giới hạn
  (`quota_remaining = -1`).

## Chạy test

```bash
python -m unittest discover -s license_sdk/tests -v
```
