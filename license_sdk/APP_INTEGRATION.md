# Hướng dẫn tích hợp `license_sdk` vào app Python/tkinter

Tài liệu này dành cho team phát triển app desktop. Mục tiêu là mô tả đủ luồng
nghiệp vụ và cách dùng SDK để:

- Kích hoạt license bằng raw key người dùng nhập.
- Duy trì heartbeat nền, tự khóa khi license bị `revoked` / `expired` / `suspended`.
- Cho phép chạy offline trong thời gian `grace_until`, khóa khi hết grace.
- Kiểm soát feature theo gói (`fb_scrape`, `crm_push`, `multi_source`,
  `advanced_export`).
- Trừ quota tháng an toàn, idempotent khi retry.

Tài liệu liên quan:

- `license_sdk/README.md`: tóm tắt package và test.
- `addons/sales_license_control/README.md`: cài đặt Odoo, API contract đầy đủ.
- `addons/sales_license_control/docs/business_flow.md`: sơ đồ nghiệp vụ và ảnh PNG/SVG.

---

## 1. Luồng nghiệp vụ tổng quát

```mermaid
sequenceDiagram
    participant Admin as Admin Odoo
    participant Odoo as Odoo Control Plane
    participant App as App tkinter
    participant SDK as license_sdk
    participant Store as StateStore local

    Admin->>Odoo: Tạo Plan (feature, quota, max_devices, grace)
    Admin->>Odoo: Generate key → raw key hiển thị 1 lần (state draft)
    Admin->>Odoo: Active license
    App->>SDK: Người dùng nhập raw key
    SDK->>Odoo: POST /activate (HMAC signed)
    Odoo-->>SDK: token đã ký + plan + quota
    SDK->>Store: Lưu token/key đã mã hóa + MAC
    loop Mỗi 300 giây (cấu hình được)
        SDK->>Odoo: POST /heartbeat (HMAC signed)
        Odoo-->>SDK: token mới hoặc lỗi state (revoked/expired/suspended)
    end
    App->>SDK: gate.require(feature) trước khi quét/xuất/CRM
    App->>SDK: consume(units, action_code, idempotency_key)
    SDK->>Odoo: POST /consume (HMAC signed)
    Odoo-->>SDK: quota_remaining / QUOTA_EXCEEDED / state lock
```

Nguyên tắc phía app:

1. **Không tin cờ local** kiểu `is_active=True`; chỉ dùng trạng thái từ token đã
   verify trong `manager.gate`.
2. **Không gọi mạng trên main thread tkinter** (`activate`, `heartbeat`,
   `consume` đều blocking). Dùng worker thread; `LicenseDialog` đã làm sẵn.
3. **Không xóa dữ liệu đang hiển thị** khi license khóa; chỉ khóa hành động
   ghi/xuất/CRM và hiển thị thông báo.
4. **Giữ nguyên `idempotency_key` khi retry** một batch để không bị trừ quota 2 lần.
5. **Không log raw license key, token, api_secret, token_secret.**

---

## 2. Điều kiện tiên quyết phía Odoo

### 2.1 Cấu hình secret

Module `sales_license_control` tự sinh secret khi cài lần đầu vào
`ir.config_parameter`:

| Parameter | App dùng để làm gì |
|---|---|
| `sales_license_control.api_secret` | Ký request HMAC (`X-Signature`) |
| `sales_license_control.token_secret` | Verify license token trả về |
| `sales_license_control.key_pepper` | Server hash raw key (app **không cần**) |
| `sales_license_control.timestamp_skew_seconds` | Cửa sổ timestamp (mặc định `120`) |

Lấy secret để cấu hình app (chạy trên máy có Docker Odoo):

```bash
docker exec -it odoo19-web odoo shell -d odoo --no-http
```

```python
env['ir.config_parameter'].sudo().get_param('sales_license_control.api_secret')
env['ir.config_parameter'].sudo().get_param('sales_license_control.token_secret')
```

Secret trong app phải **giống hệt** secret trên Odoo. Nếu đổi secret trên Odoo thì
phải phát hành lại cấu hình app tương ứng.

### 2.2 Cấu hình Plan và License

1. Vào **License Control → Plans**, tạo plan:
   - `code` (`basic`/`standard`/`premium` hoặc giá trị bạn dùng),
   - `max_devices` **phải >= 1** (nếu 0 thì không thiết bị nào activate được),
   - `monthly_quota` (`0` = không giới hạn),
   - `offline_grace_hours` (ví dụ `48`),
   - bật/tắt `allow_crm_push`, `allow_multi_source`, `allow_advanced_export`.
2. Vào **License Control → Generate License Key**, chọn plan/khách/hạn dùng, bấm
   **Generate**.
   - Raw key dạng `SLS-STD-XXXX-XXXX-XXXX-XXXX-XXXX` chỉ hiển thị **một lần**.
   - License mới tạo ở state `draft`.
3. Mở license vừa tạo, bấm **Activate** để chuyển sang `active`.
   - App gọi `/activate` khi license còn `draft` sẽ nhận `LICENSE_NOT_ACTIVE`.
4. Gửi raw key cho người dùng nhập vào app (không nhúng raw key vào source app).

Khách hàng license là một `res.partner` (danh bạ), **không cần tạo tài khoản
`res.users`** và khách không cần đăng nhập Odoo.

---

## 3. Cài SDK vào app

Copy nguyên thư mục `license_sdk/` vào project app (cùng cấp với module chính
hoặc thêm vào `sys.path`). SDK chỉ dùng thư viện chuẩn Python:

- Python 3.8+
- `tkinter` (chỉ cần khi mở `ui_dialog`)
- `keyring` (tùy chọn; nếu không có sẽ fallback file local mã hóa + MAC)

Không cần cài Odoo hay package ngoài trên máy người dùng.

### 3.1 Cấu hình app

| Tham số | Ý nghĩa | Ghi chú |
|---|---|---|
| `base_url` | URL Odoo, ví dụ `https://odoo.example.com` | Production bắt buộc HTTPS |
| `api_secret` | `sales_license_control.api_secret` | Dùng ký request |
| `token_secret` | `sales_license_control.token_secret` | Dùng verify token |
| `app_salt` | Chuỗi cố định của app, ví dụ `sales-desktop-v1` | **Không đổi giữa các lần chạy/version** |
| `app_version` | Version app hiện tại | Gửi lên server để audit |
| `heartbeat_interval` | Chu kỳ heartbeat (giây), mặc định `300` | SDK clamp tối thiểu `5` |
| `use_keyring` | Ưu tiên lưu state vào OS keyring | Mặc định `True` |
| `storage_dir` | Thư mục fallback nếu không dùng keyring | Mặc định `~/.sales_license_sdk` |
| `timeout` | Timeout mỗi HTTP request (giây) | Mặc định `10` |
| `max_retries` | Số lần retry lỗi mạng/5xx | Mặc định `2` |
| `device_label` | Tên thiết bị hiển thị trên Odoo | Mặc định `platform.node()` |

> **Quan trọng:** `app_salt` tham gia tính `fingerprint_hash`. Nếu đổi `app_salt`,
> thiết bị sẽ bị coi là thiết bị mới và có thể chạm `max_devices`. Giữ cố định
> theo app (có thể đổi khi muốn reset định danh toàn bộ phiên bản cũ).

### 3.2 Lưu secret khi đóng gói app

Ví dụ đọc từ biến môi trường khi dev, còn khi phát hành có thể đọc từ file cấu
hình mã hóa/obfuscated hoặc cơ chế riêng của app:

```python
LICENSE_CONFIG = {
    'base_url': 'https://odoo.example.com',
    'api_secret': '...',
    'token_secret': '...',
    'app_salt': 'sales-desktop-v1',
    'app_version': '2.0.0',
}
```

Không commit secret thật vào Git công khai.

---

## 4. Khởi động app và mở dialog kích hoạt

Gọi `bootstrap_license` **một lần** khi app khởi động, trên main thread, sau khi
đã tạo `tk.Tk()` (nếu cần mở dialog ngay):

```python
from license_sdk import bootstrap_license
from license_sdk.ui_dialog import show_license_dialog

manager, valid = bootstrap_license(
    base_url=LICENSE_CONFIG['base_url'],
    api_secret=LICENSE_CONFIG['api_secret'],
    token_secret=LICENSE_CONFIG['token_secret'],
    app_salt=LICENSE_CONFIG['app_salt'],
    app_version=LICENSE_CONFIG['app_version'],
    heartbeat_interval=300,
    use_keyring=True,
)

if not valid:
    dialog = show_license_dialog(root, manager, modal=True)
```

- `bootstrap_license` thực hiện:
  1. Tính `fingerprint_hash` từ OS/hardware + `app_salt`.
  2. Tạo `LicenseClient`, `FeatureGate`, `StateStore`, `LicenseManager`.
  3. Load token đã cache, verify chữ ký + fingerprint + hạn/grace.
  4. Khởi động daemon heartbeat nền (thread `daemon=True`) đẩy sự kiện vào
     `manager.status_queue`.
- `valid=True`: app có token hợp lệ, có thể vào màn hình chính.
- `valid=False`: chưa activate / token hỏng / hết hạn / hết grace / bị khóa /
  storage lỗi → mở dialog để người dùng nhập key hoặc bấm Refresh.
- Luôn giữ tham chiếu `manager` đến khi app thoát; gọi `manager.stop()` khi
  đóng app.

Nếu muốn chưa chạy heartbeat trước khi có license, dùng cách thủ công:

```python
from license_sdk import create_license_manager

manager = create_license_manager(**config)
valid = manager.load_cached()
# ... mở dialog / activate ...
manager.start()  # sau khi đã có token hoặc muốn bật nền
```

`LicenseDialog` không block vòng lặp tkinter: mọi request mạng chạy trong worker
thread và cập nhật widget bằng `root.after(0, ...)`. Dialog tự poll
`manager.poll_status()` để cập nhật trạng thái.

---

## 5. Các luồng sử dụng chi tiết

### 5.1 Kích hoạt (activate)

Người dùng nhập raw key vào `LicenseDialog` và bấm **Activate**. Nếu tự làm UI,
gọi `manager.activate(raw_key)` trong **worker thread** (không gọi trên main
thread):

```python
import threading

def activate_in_background(raw_key, on_done, on_error):
    def worker():
        try:
            data = manager.activate(raw_key)
        except Exception as exc:
            on_error(exc)
        else:
            on_done(data)

    threading.Thread(target=worker, daemon=True).start()
```

Kết quả thành công:

- Server tạo/cập nhật device theo `fingerprint_hash` (nếu chưa vượt `max_devices`).
- SDK verify token bằng `token_secret` + fingerprint, lưu state mã hóa + MAC.
- `manager.gate.is_valid()` → `True`; feature/quota lấy từ token.

Lỗi thường gặp khi activate (dạng `LicenseApiError`):

| `error.code` | HTTP | Ý nghĩa / app xử lý |
|---|---|---|
| `INVALID_LICENSE_KEY` | 401 | Raw key sai hoặc không khớp prefix → nhập lại |
| `LICENSE_NOT_ACTIVE` | 403 | License còn `draft` → admin bấm Activate trên Odoo |
| `LICENSE_EXPIRED` | 403 | License hết hạn |
| `LICENSE_SUSPENDED` | 403 | License đang bị treo |
| `LICENSE_REVOKED` | 403 | License đã thu hồi |
| `DEVICE_REVOKED` | 403 | Thiết bị này đã bị revoke → admin reset/revoke xử lý |
| `DEVICE_LIMIT_REACHED` | 403 | Đã đủ `max_devices` → admin Reset Devices hoặc gói cao hơn |
| `UNKNOWN_KEY_PREFIX` | 404 | Prefix không tồn tại (key không hợp lệ) |
| `TIMESTAMP_OUT_OF_RANGE` | 401 | Đồng hồ máy lệch > 120 giây → chỉnh NTP/giờ hệ thống |
| `NetworkError` (SDK) | — | Không kết nối được sau khi retry → thử lại |

### 5.2 Heartbeat và theo dõi trạng thái

Heartbeat tự chạy nền mỗi `heartbeat_interval` giây (lần đầu ngay khi
`manager.start()`). Mỗi heartbeat:

- Server cập nhật `last_seen_at`, `last_ip`, `app_version`.
- Trả token mới nếu license/device hợp lệ.
- Trả lỗi `LICENSE_REVOKED` / `LICENSE_EXPIRED` / `LICENSE_SUSPENDED` /
  `DEVICE_REVOKED` nếu bị khóa → `gate.writes_blocked = True`.
- Nếu mất mạng/timeout: không khóa ngay nếu còn grace; phát sự kiện `offline`.
  Hết `grace_until` → `offline_expired`, gate khóa.

App nên poll `manager.poll_status()` trên main thread bằng `root.after`:

```python
def poll_license_events():
    while True:
        event = manager.poll_status()
        if event is None:
            break
        name = event.get('event')
        if name in ('locked', 'offline_expired'):
            # Khóa nút ghi/xuất/CRM, hiển thị thông báo; KHÔNG xóa dữ liệu hiển thị
            update_write_actions(enabled=False, reason=name)
        elif name == 'active':
            update_write_actions(enabled=True)
        elif name == 'offline':
            show_status('Offline: đang dùng license trong thời gian grace.')
        elif name == 'error':
            show_status('%s: %s' % (event.get('code'), event.get('message')))
    root.after(300, poll_license_events)
```

Các sự kiện SDK phát ra trong `manager.status_queue`:

| `event` | Khi nào | App nên làm gì |
|---|---|---|
| `active` | Load cache OK, activate OK, heartbeat OK | Mở khóa chức năng theo token |
| `unlicensed` | Chưa có token cache | Mở dialog activate |
| `inactive` | Token cache không còn valid (hết grace/hết hạn/bị khóa) | Mở dialog / khóa ghi |
| `offline` | Heartbeat lỗi mạng nhưng vẫn trong grace | Cho chạy tiếp, hiện trạng thái offline |
| `offline_expired` | Heartbeat lỗi mạng và đã hết grace | Khóa ghi/xuất/CRM, yêu cầu Refresh khi có mạng |
| `locked` | Server báo revoked/expired/suspended hoặc device revoked | Khóa ngay, giữ nguyên dữ liệu |
| `error` | Lỗi khác (API/Storage/Config…) | Hiển thị thông báo, không crash app |
| `consume` | Consume thành công | Cập nhật quota hiển thị (gate đã cập nhật) |
| `deactivated` | Gọi `manager.deactivate()` | Về trạng thái chưa kích hoạt |

Lưu ý: khi admin **Resume** license đang `suspended`, heartbeat kế tiếp (hoặc
người dùng bấm **Refresh** trong dialog → `manager.heartbeat_once()`) sẽ nhận
token `active` mới và tự mở khóa. License `revoked` không Resume được.

### 5.3 Kiểm soát feature (FeatureGate)

Trước khi thực hiện hành động nhạy cảm, gọi `gate.require(...)`:

```python
from license_sdk import FeatureDenied, LicenseInactive

def require_feature(feature):
    try:
        manager.gate.require(feature)
        return True
    except FeatureDenied:
        messagebox.showinfo('Tính năng không khả dụng',
                            'Gói hiện tại không hỗ trợ tính năng này.')
        return False
    except LicenseInactive as exc:
        # exc.reason / exc.state cho biết lý do (revoked, expired, grace_expired,...)
        show_license_dialog(root, manager, modal=True)
        return False
```

Bảng feature:

| Việc app cần làm | Lệnh kiểm tra | Nguồn từ plan |
|---|---|---|
| Quét nguồn (mặc định) | `gate.require('fb_scrape')` | Luôn `True` với license active |
| Đẩy CRM | `gate.require('crm_push')` | `allow_crm_push` |
| Nhiều nguồn / multi-source | `gate.require('multi_source')` | `allow_multi_source` |
| Xuất nâng cao | `gate.require('advanced_export')` | `allow_advanced_export` |

Các thuộc tính tiện dụng:

- `gate.allow_fb_scrape`, `gate.allow_crm_push`, `gate.allow_multi_source`,
  `gate.allow_advanced_export` (trả `bool`, không raise).
- `gate.is_valid()`, `gate.writes_blocked`, `gate.state`,
  `gate.locked_reason`, `gate.plan_code`.
- `gate.quota_remaining`, `gate.quota_limit`, `gate.quota_unlimited`,
  `gate.can_consume(units)`.

Phân biệt lỗi:

- `LicenseInactive`: license không dùng được (revoked/expired/suspended/grace
  expired) → khóa thao tác ghi/xuất/CRM, mở dialog.
- `FeatureDenied`: license hợp lệ nhưng **gói không có feature** → chỉ chặn
  riêng tính năng đó, không khóa toàn app.
- Hết quota `QUOTA_EXCEEDED`: license vẫn active, chỉ thao tác cần trừ quota bị
  chặn; các chức năng không tiêu quota vẫn dùng bình thường.

### 5.4 Trừ quota (`consume`) — atomic + idempotent

Quy ước nghiệp vụ:

- `units`: số đơn vị tiêu quota cho batch (số nguyên `1..1,000,000`).
- `action_code`: mã hành động do app quy ước, ví dụ `fb_scrape_batch`,
  `crm_push`, `export_advanced` (chuỗi, tối đa 64 ký tự).
- `idempotency_key`: duy nhất cho **một batch logic**, ví dụ `uuid4().hex`; phải
  **giữ nguyên khi retry** cùng batch.
- `monthly_quota = 0` → không giới hạn (`quota_remaining = -1`,
  `quota.unlimited = true`).
- Quota tự reset khi sang tháng UTC mới.

Luồng gọi đúng:

1. Kiểm tra feature + `gate.is_valid()`.
2. Có thể kiểm tra nhanh `gate.can_consume(units)` để báo sớm; server vẫn là nơi
   quyết định cuối cùng.
3. Gọi `manager.consume(...)` trong **worker thread**.
4. Chỉ xem batch là đã trừ quota khi nhận response thành công. SDK tự cập nhật
   `quota_remaining` trên gate từ response.
5. Nếu lỗi mạng/5xx: SDK đã tự retry theo backoff. Nếu vẫn `NetworkError`, giữ
   batch ở trạng thái chờ và thử lại với **cùng `idempotency_key`**.
6. Nếu `QUOTA_EXCEEDED`: dừng batch, hiển thị quota còn lại; không tạo key mới
   cho cùng batch đã bị từ chối (key cũ chưa được ghi nhận).
7. Nếu `IDEMPOTENCY_CONFLICT`: cùng key nhưng `units`/`action_code` khác → lỗi
   logic phía app, không tự đổi key cho batch cũ.

```python
import uuid
from license_sdk import LicenseApiError, LicenseInactive, NetworkError

def consume_batch(units):
    manager.gate.require('fb_scrape')
    idempotency_key = uuid.uuid4().hex  # sinh 1 lần cho batch logic

    try:
        response = manager.consume(
            units=units,
            action_code='fb_scrape_batch',
            idempotency_key=idempotency_key,
        )
    except LicenseInactive:
        # License bị khóa -> gate đã cập nhật, khóa UI
        return None
    except LicenseApiError as exc:
        if exc.code == 'QUOTA_EXCEEDED':
            # exc.payload['quota'] có limit/used/remaining
            return None
        if exc.code == 'IDEMPOTENCY_CONFLICT':
            # Log lỗi logic; không retry mù
            raise
        return None
    except NetworkError:
        # Chưa biết server đã trừ hay chưa -> queue batch, retry cùng key
        return {'pending': True, 'idempotency_key': idempotency_key}

    # response: ok, idempotent_replay, quota_remaining, quota, state, ...
    if response.get('idempotent_replay'):
        # Request trước đã thành công; không trừ thêm
        pass
    return response
```

> **Quan trọng khi offline:** `consume` luôn cần gọi server thành công. Trong
> thời gian grace, app vẫn mở feature/đọc dữ liệu, nhưng nếu batch cần trừ quota
> mà đang mất mạng thì nên giữ batch chờ (pending) và retry khi có mạng với cùng
> `idempotency_key`; không tự commit batch như đã trừ quota.

### 5.5 Dialog UI có sẵn

```python
from license_sdk.ui_dialog import show_license_dialog

dialog = show_license_dialog(root, manager, modal=True, on_close=None)
```

- Phải gọi trên **main thread** (tkinter).
- Trả về instance `LicenseDialog` ngay (không block code gọi).
- Hiển thị: Plan, Status, Expires, Offline grace until, Quota; ô nhập key;
  nút **Activate**, **Refresh**, **Deactivate**, **Close**.
- Mọi request mạng trong dialog chạy worker thread; lỗi hiển thị ở dòng message.
- Có thể truyền `on_close` để biết người dùng đóng dialog.
- Nếu muốn khóa app cho đến khi kích hoạt xong, hãy disable root hoặc kiểm tra
  `manager.gate.is_valid()` trước mỗi hành động nhạy cảm.

### 5.6 Deactivate và thoát app

```python
manager.deactivate()   # xóa state local + clear gate; không gọi server
manager.stop()         # dừng heartbeat thread khi thoát app
```

- `deactivate()` chỉ xóa license khỏi máy hiện tại; **không giải phóng slot
  device trên server**. Muốn giải phóng slot cho máy khác, admin bấm **Reset
  Devices** trên license.
- Khi đóng app nên gọi `manager.stop()` trước khi `root.destroy()` để dừng
  thread nền gọn gàng.

---

## 6. Trạng thái license và hành vi app

| Tình huống | `gate.is_valid()` | `writes_blocked` | Hành vi app |
|---|---|---|---|
| Chưa activate / chưa có token | `False` | `True` | Mở dialog activate; chặn thao tác ghi |
| Active, heartbeat OK | `True` | `False` | Chạy theo feature/quota của token |
| Active, mất mạng trong `grace_until` | `True` | `False` | Tiếp tục đọc/feature; consume cần mạng; hiện offline |
| Mất mạng quá `grace_until` | `False` | `True` | Khóa ghi/xuất/CRM; yêu cầu kết nối + Refresh |
| `suspended` | `False` | `True` | Khóa ghi ngay; admin Resume → heartbeat/Refresh mở lại |
| `expired` | `False` | `True` | Khóa ghi; cần gia hạn/key mới theo quy trình |
| `revoked` | `False` | `True` | Khóa ghi; không thể Resume |
| Device bị `revoked` | `False` | `True` | Khóa ghi; admin xử lý device/key |
| Feature của gói = false | `True` | `False` | Chỉ chặn tính năng đó (`FeatureDenied`) |
| Hết quota tháng | `True` | `False` | Chặn batch cần consume; báo quota còn lại |
| Plan `monthly_quota = 0` | `True` | `False` | Unlimited, `quota_remaining = -1` |

Quy tắc UI: khi `writes_blocked=True`, khóa nút **quét/ghi/xuất/đẩy CRM**,
nhưng **không xóa dữ liệu đang hiển thị**. Người dùng vẫn có thể xem dữ liệu cũ,
mở dialog và Refresh.

---

## 7. API contract tóm tắt (nếu app tự gọi HTTP)

SDK đã tự làm phần này; phần dưới dành cho debug hoặc viết client khác.

Base path: `https://<odoo>/api/v1/license`

Header bắt buộc:

| Header | Giá trị |
|---|---|
| `X-Client-Key-Prefix` | Prefix key, ví dụ `SLS-STD-9F2A` (3 nhóm đầu) |
| `X-Timestamp` | Unix epoch seconds, lệch tối đa ±120 giây so với server |
| `X-Nonce` | Chuỗi ngẫu nhiên, mỗi request một lần (lưu DB chống replay) |
| `X-Signature` | HMAC-SHA256 hex |

Chuỗi ký:

```text
HMAC_SHA256(
  api_secret,
  method + "\n" + path + "\n" + timestamp + "\n" + nonce + "\n" + sha256_hex(raw_body)
)
```

Trong đó `path` là path đầy đủ, ví dụ `/api/v1/license/consume`.

### 7.1 Endpoints

**POST `/api/v1/license/activate`**

Request:

```json
{
  "license_key": "SLS-STD-9F2A-XXXX-XXXX-XXXX-XXXX",
  "fingerprint_hash": "<sha256 hex>",
  "device_label": "PC-ABC",
  "app_version": "2.0.0"
}
```

Response thành công (200):

```json
{
  "ok": true,
  "token": "eyJ...header.eyJ...payload.signature",
  "state": "active",
  "plan": {
    "code": "standard",
    "name": "Standard",
    "max_devices": 2,
    "offline_grace_hours": 48,
    "features": {
      "fb_scrape": true,
      "crm_push": true,
      "multi_source": false,
      "advanced_export": true
    }
  },
  "quota": {
    "limit": 10,
    "used": 0,
    "remaining": 10,
    "period": "2026-12",
    "unlimited": false
  },
  "license": {
    "key_prefix": "SLS-STD-9F2A",
    "state": "active",
    "expires_at": "2027-12-31T00:00:00Z"
  }
}
```

**POST `/api/v1/license/heartbeat`**

Request: `{"fingerprint_hash": "...", "app_version": "2.0.0"}`

Response thành công: cùng cấu trúc với activate (token mới, plan, quota, license).

**POST `/api/v1/license/consume`**

Request:

```json
{
  "fingerprint_hash": "...",
  "units": 4,
  "action_code": "fb_scrape_batch",
  "idempotency_key": "batch-2026-12-29-001"
}
```

Response thành công (200):

```json
{
  "ok": true,
  "idempotent_replay": false,
  "quota_remaining": 6,
  "units": 4,
  "action_code": "fb_scrape_batch",
  "idempotency_key": "batch-2026-12-29-001",
  "quota": {
    "limit": 10,
    "used": 4,
    "remaining": 6,
    "period": "2026-12",
    "unlimited": false
  },
  "state": "active"
}
```

Response lỗi chuẩn:

```json
{
  "ok": false,
  "error": {"code": "QUOTA_EXCEEDED", "message": "Monthly quota exceeded."},
  "state": "active",
  "quota": {"limit": 10, "used": 10, "remaining": 0, "period": "2026-12", "unlimited": false}
}
```

### 7.2 Mã lỗi API thường gặp

| Nhóm | Mã lỗi |
|---|---|
| Header/auth | `MISSING_AUTH_HEADERS` (401), `INVALID_AUTH_HEADERS` (400), `UNKNOWN_KEY_PREFIX` (404), `INVALID_TIMESTAMP` (401), `TIMESTAMP_OUT_OF_RANGE` (401), `INVALID_SIGNATURE` (401), `REPLAY_DETECTED` (401), `SERVER_CONFIG_ERROR` (503) |
| Body | `INVALID_JSON` (400), `INVALID_FINGERPRINT` (400) |
| License state | `LICENSE_NOT_ACTIVE`, `LICENSE_REVOKED`, `LICENSE_EXPIRED`, `LICENSE_SUSPENDED` (đều 403) |
| Thiết bị | `DEVICE_NOT_REGISTERED` (403), `DEVICE_REVOKED` (403), `DEVICE_LIMIT_REACHED` (403) |
| Key | `INVALID_LICENSE_KEY` (401) |
| Consume | `INVALID_UNITS` (400), `INVALID_ACTION_CODE` (400), `INVALID_IDEMPOTENCY_KEY` (400), `QUOTA_EXCEEDED` (403), `IDEMPOTENCY_CONFLICT` (409) |
| Khác | `NOT_FOUND` (404), `INTERNAL_ERROR` (500) |

---

## 8. Checklist kiểm thử tích hợp app

Chuẩn bị: Odoo chạy, app trỏ đúng `base_url`, cặp `api_secret`/`token_secret`
khớp Odoo, plan đã cấu hình và license đã Active.

- [ ] App khởi động chưa có license → mở dialog, không crash, không gọi mạng
      trên main thread.
- [ ] Nhập raw key đúng → báo thành công, hiển thị plan/hạn/quota, tạo device
      `active` trên Odoo, audit `activate/ok`.
- [ ] Activate lại cùng máy (cùng fingerprint) → thành công, không tăng số
      device.
- [ ] Activate máy thứ 3 khi `max_devices=2` → lỗi `DEVICE_LIMIT_REACHED`,
      audit `activate/denied`.
- [ ] Heartbeat tự chạy sau `heartbeat_interval`; `last_seen_at`, `app_version`
      cập nhật; audit `heartbeat/ok`; app nhận sự kiện `active`.
- [ ] `gate.require('fb_scrape')` OK; feature tắt → `FeatureDenied`;
      feature bật → OK.
- [ ] Consume `units=4` → `quota_remaining` giảm đúng, audit `consume/ok`.
- [ ] Retry cùng `idempotency_key` → `idempotent_replay=true`, quota không trừ
      thêm.
- [ ] Dùng cùng key nhưng khác `units` → `IDEMPOTENCY_CONFLICT`.
- [ ] Consume vượt quota → `QUOTA_EXCEEDED`, không tăng `quota_used`.
- [ ] Tắt mạng trong `grace_until` → app vẫn valid, hiện `offline`; feature vẫn
      hoạt động; consume báo lỗi mạng và batch được giữ chờ.
- [ ] Để quá `grace_until` (hoặc giảm `offline_grace_hours`) → `offline_expired`,
      `writes_blocked=True`, nút ghi/xuất/CRM bị khóa, dữ liệu hiển thị còn nguyên.
- [ ] Admin Suspend → heartbeat trả `LICENSE_SUSPENDED`, app khóa ghi; Admin
      Resume → heartbeat/Refresh mở khóa lại.
- [ ] Admin Revoke license → heartbeat trả `LICENSE_REVOKED`, device bị revoked;
      app khóa ghi.
- [ ] Admin Revoke một device → máy đó nhận `DEVICE_REVOKED`; máy khác trong
      slot vẫn hoạt động.
- [ ] Admin Reset Devices → slot được giải phóng; máy activate lại thành công.
- [ ] Xóa/sửa file state local → app không dùng token giả, yêu cầu activate lại
      (hoặc lỗi `StorageError`).
- [ ] Kiểm tra audit log Odoo: không có raw key; các thao tác đều có entry.

---

## 9. Lưu ý bảo mật và vận hành

- **Bắt buộc HTTPS** ở production để bảo vệ raw key, token và secret khi truyền.
- **Đồng bộ giờ máy khách**: lệch quá `120` giây sẽ bị `TIMESTAMP_OUT_OF_RANGE`;
  bật NTP cho máy người dùng.
- **Shared secret trên desktop**: mô hình hiện tại ký HMAC bằng
  `api_secret`/`token_secret` cấu hình trong app. Nếu máy người dùng bị dịch
  ngược binary, secret có thể lộ. Cần HTTPS, hạn chế chia sẻ source/config và
  cân nhắc nâng cấp token sang chữ ký bất đối xứng (private key chỉ nằm trên
  Odoo, public key trong app) cho bản phát hành chính thức.
- **Không log** raw key, token, secret; không hiển thị raw key lại sau khi tạo.
- **State local**: ưu tiên OS keyring; fallback file `state_<fp>.dat` được mã
  hóa + MAC, gắn với fingerprint và `app_salt`. Nếu người dùng đổi máy/OS phần
  cứng, fingerprint có thể đổi → admin cần Reset Devices.
- **Raw key chỉ hiển thị một lần** trong wizard Odoo; nếu người dùng làm mất,
  admin tạo key mới và thu hồi/khóa key cũ.
- **Consume idempotent**: luôn giữ `idempotency_key` theo batch logic; không
  sinh key mới khi retry cùng batch.
- **Không chạy network/blocking trên main thread tkinter**; `LicenseDialog` và
  worker thread đã hỗ trợ.
- **Dừng nền**: gọi `manager.stop()` khi thoát app.

---

## 10. Mẫu tích hợp tkinter tối giản

```python
import threading
import tkinter as tk
import uuid
from tkinter import messagebox

from license_sdk import (
    FeatureDenied,
    LicenseApiError,
    LicenseInactive,
    NetworkError,
    bootstrap_license,
)
from license_sdk.ui_dialog import show_license_dialog

APP_VERSION = '2.0.0'
CONFIG = {
    'base_url': 'https://odoo.example.com',
    'api_secret': 'REPLACE_ME',
    'token_secret': 'REPLACE_ME',
    'app_salt': 'sales-desktop-v1',
    'app_version': APP_VERSION,
    'heartbeat_interval': 300,
    'use_keyring': True,
}


class LicenseAwareApp:
    def __init__(self, root):
        self.root = root
        self.root.title('Sales Desktop')
        self.dialog = None
        self.manager, valid = bootstrap_license(**CONFIG)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(300, self._poll_license_events)
        if not valid:
            self.open_license_dialog()

    def open_license_dialog(self):
        if self.dialog is not None:
            return
        self.dialog = show_license_dialog(
            self.root, self.manager, modal=True,
            on_close=self._on_dialog_closed,
        )

    def _on_dialog_closed(self):
        self.dialog = None

    def _poll_license_events(self):
        while True:
            event = self.manager.poll_status()
            if event is None:
                break
            name = event.get('event')
            if name in ('locked', 'offline_expired'):
                self._set_write_enabled(False)
                messagebox.showwarning(
                    'License bị khóa',
                    'Không thể ghi/xuất/CRM lúc này: %s' %
                    (event.get('state') or name),
                )
            elif name == 'active':
                self._set_write_enabled(True)
        self.root.after(300, self._poll_license_events)

    def _set_write_enabled(self, enabled):
        state = 'normal' if enabled else 'disabled'
        self.btn_scrape.configure(state=state)
        self.btn_crm.configure(state=state)
        self.btn_export.configure(state=state)

    def _require(self, feature):
        try:
            self.manager.gate.require(feature)
            return True
        except FeatureDenied:
            messagebox.showinfo(
                'Không hỗ trợ', 'Gói license hiện tại không có tính năng %s.' % feature,
            )
            return False
        except LicenseInactive:
            self.open_license_dialog()
            return False

    def _run_worker(self, fn, on_ok, on_err):
        def runner():
            try:
                result = fn()
            except Exception as exc:
                self.root.after(0, lambda e=exc: on_err(e))
            else:
                self.root.after(0, lambda r=result: on_ok(r))

        threading.Thread(target=runner, daemon=True).start()

    def start_scrape(self, units=1):
        if not self._require('fb_scrape'):
            return
        if not self.manager.gate.can_consume(units):
            messagebox.showwarning(
                'Hết quota', 'Quota còn lại: %s' % self.manager.gate.quota_remaining,
            )
            return

        idempotency_key = uuid.uuid4().hex

        def do_consume():
            return self.manager.consume(
                units=units,
                action_code='fb_scrape_batch',
                idempotency_key=idempotency_key,
            )

        def on_ok(response):
            # Chỉ bắt đầu batch thực tế sau khi consume thành công.
            # (Hoặc dùng response['idempotent_replay'] để biết retry đã thành công.)
            self.run_scrape_job(units=units, response=response)

        def on_err(exc):
            if isinstance(exc, LicenseApiError):
                if exc.code == 'QUOTA_EXCEEDED':
                    messagebox.showwarning('Hết quota', exc.message)
                elif exc.code == 'IDEMPOTENCY_CONFLICT':
                    messagebox.showerror('Lỗi dữ liệu batch', exc.message)
                else:
                    messagebox.showwarning('License lỗi', ' %s: %s' % (exc.code, exc.message))
            elif isinstance(exc, NetworkError):
                messagebox.showwarning(
                    'Mất kết nối',
                    'Chưa trừ quota. Giữ batch và retry với cùng idempotency_key:\n%s'
                    % idempotency_key,
                )
            elif isinstance(exc, LicenseInactive):
                self.open_license_dialog()

        self._run_worker(do_consume, on_ok, on_err)

    def start_crm_push(self, units=1):
        if not self._require('crm_push'):
            return
        # Tương tự start_scrape nhưng action_code='crm_push'.
        ...

    def run_scrape_job(self, units, response):
        # Thực hiện quét thực tế rồi cập nhật UI bằng root.after nếu cần.
        ...

    def close(self):
        self.manager.stop()
        self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    app = LicenseAwareApp(root)
    root.geometry('420x240')
    app.btn_scrape = tk.Button(root, text='Quét', command=app.start_scrape)
    app.btn_scrape.pack()
    app.btn_crm = tk.Button(root, text='Đẩy CRM', command=app.start_crm_push)
    app.btn_crm.pack()
    app.btn_export = tk.Button(root, text='Xuất nâng cao', command=lambda: None)
    app.btn_export.pack()
    app._set_write_enabled(app.manager.gate.is_valid())
    root.mainloop()
```

Mẫu trên là khung tối thiểu; khi tích hợp thật, thay phần `run_scrape_job` bằng
logic quét của app và giữ nguyên `idempotency_key` theo batch cho đến khi batch
được xác nhận hoàn tất.
