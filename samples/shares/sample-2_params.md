# Phân tích tham số request trong `sample-2.txt`

## 1. Tổng quan

`sample-2.txt` là **body URL-encoded** của một request GraphQL Facebook web (Comet) — cùng loại với `sample.txt` nhưng lần này là **đăng bài vào Group** (group composer), có kèm nội dung text.

| Thuộc tính | Giá trị |
|---|---|
| Loại request | GraphQL mutation (Relay Modern) |
| Endpoint | `POST https://www.facebook.com/api/graphql/` |
| Operation | `ComposerStoryCreateMutation` |
| `doc_id` | `29516870347952028` (giống hệt sample 1) |
| Số tham số | 29 |
| Thời điểm | `__spin_t = 1796110731` → **2026-12-01 07:38:51 UTC** |
| Người dùng | `61573394223842` (giống sample 1) |
| Route phát sinh | `comet.fbweb.CometHomeRoute` (từ trang chủ) |
| Hành động | Đăng bài vào group, nội dung **"Chia sẻ nha"**, chia sẻ một đối tượng `share_type = 22` |
| Đích đăng (`audience.to_id`) | `1052274051191670` |
| Đối tượng chia sẻ (`share_params`) | `1080575568329936` | 1778941629886562
| Thời điểm click (attribution) | `1796111088289` ms → **2026-12-01 07:44:48 UTC** |

Kết quả đầy đủ: [`sample-2.json`](./sample-2.json) — 29 tham số đã decode, `variables` parse thành object, các chuỗi JSON lồng (`share_scrape_data`, `composed_text.*`) được parse thêm trong mục `decoded`, kèm `raw_query` gốc.

---

## 2. Bảng 29 tham số cấp request

| # | Tham số | Giá trị (đã decode, rút gọn) | Kiểu | Ý nghĩa / vai trò |
|---|---|---|---|---|
| 1 | `av` | `61573394223842` | number | ID tài khoản đang đăng nhập (viewer/actor). |
| 2 | `__aaid` | `0` | number | ID tài khoản quảng cáo; `0` = không dùng. |
| 3 | `__user` | `61573394223842` | number | ID user hiện tại. |
| 4 | `__a` | `1` | number | Cờ gọi AJAX bất đồng bộ. |
| 5 | `__req` | `7m` | base36 | Số thứ tự request trong phiên (base36 = 274 thập phân) — khác sample 1 (`3n`). |
| 6 | `__hs` | `20788.HYP:comet_pkg.2.1...0` | string | Hash phiên bản gói JS `comet_pkg` (giống sample 1). |
| 7 | `dpr` | `1` | number | Device Pixel Ratio = 1. |
| 8 | `__ccg` | `EXCELLENT` | enum | Chất lượng kết nối do client đánh giá. |
| 9 | `__rev` | `1056658690` | number | Revision build frontend (giống sample 1). |
| 10 | `__s` | `l4qc0j:07nyr2:hcrii5` | string | Session token 3 phần; khác sample 1. |
| 11 | `__hsi` | `7714236850078729362` | number | Hydration Session ID — khác sample 1. |
| 12 | `__dyn` | `7xe5WKewgUng5K8...` (320 ký tự) | base64-like | Danh sách module JS động đã nạp. |
| 13 | `__csr` | `g6Z4gN3dgjNBhRs...` (1006 ký tự) | base64-like | Client-side rendered content hash. |
| 14 | `__hsdp` | `g4Uwu8soNx26E4W...` (609 ký tự) | base64-like | Hydration Server Data Props. |
| 15 | `__hblp` | `1_yC3x6C4iDAx...` (884 ký tự) | base64-like | Hydration Bootloader Payload. |
| 16 | `__sjsp` | `g4Uwu8soNx26E4W...` (304 ký tự) | base64-like | Server JS Payload. |
| 17 | `__comet_req` | `15` | number | Phiên bản request Comet (giống sample 1). |
| 18 | `fb_dtsg` | `NAfwzKwGjjNfJ3a9YWQJsRambo9jLh3zGnWrIexo6o_tbeEcq-IllbQ:29:1792490286` | token | CSRF token chính (token:version:timestamp). Khác sample 1. |
| 19 | `jazoest` | `25788` | number | Token CSRF phụ: `"2" + tổng ASCII(fb_dtsg)` = `"2" + 5788`. |
| 20 | `lsd` | `6sLcFk2h-vdZpFuCJ_hI1k` | token | Legacy Site Data nonce. Khác sample 1. |
| 21 | `__spin_r` | `1056658690` | number | Deployment revision (trùng `__rev`). |
| 22 | `__spin_b` | `trunk` | string | Nhánh deploy. |
| 23 | `__spin_t` | `1796110731` | unix ts | Server render timestamp = 2026-12-01 07:38:51 UTC. |
| 24 | `__crn` | `comet.fbweb.CometHomeRoute` | string | Route React đang mở: **trang chủ** (sample 1 là single post dialog). |
| 25 | `fb_api_caller_class` | `RelayModern` | string | GraphQL client class. |
| 26 | `fb_api_req_friendly_name` | `ComposerStoryCreateMutation` | string | Tên operation: tạo story từ composer. |
| 27 | `server_timestamps` | `true` | boolean | Yêu cầu server trả timestamp. |
| 28 | `variables` | object JSON (encoded 7.142 ký tự → decoded 6.150 ký tự) | JSON | Biến đầu vào mutation (mục 4). |
| 29 | `doc_id` | `29516870347952028` | number | Persisted GraphQL document ID (giống sample 1). |

---

## 3. Phân tích theo nhóm chức năng

### 3.1. Định danh & phiên

- `av` = `__user` = `input.actor_id` = `61573394223842` → cùng một người dùng như sample 1.
- `__req` tăng từ `3n` (sample 1) lên `7m` → request sau trong cùng phiên.
- `__hsi`, `__s`, `fb_dtsg`, `lsd` đều **mới**, xác nhận đây là lần tải trang/phiên khác.

### 3.2. Build & deployment

- `__rev` = `__spin_r` = `1056658690`, `__spin_b=trunk` → cùng deployment với sample 1.
- `__spin_t` = `1796110731` (07:38:51 UTC); timestamp trong `navigation_data` là `1796111088289` ms (07:44:48 UTC) → người dùng mở trang lúc 07:38:51 và bấm đăng/chia sẻ khoảng **~6 phút sau**.
- `__crn=CometHomeRoute` + attribution `CometHomeRoot.react,comet.home,logo,...` cho thấy thao tác bắt đầu từ **trang chủ** (bấm logo/feed), rồi mở composer của group.

### 3.3. Bảo mật / CSRF

| Tham số | Vai trò | Kiểm chứng |
|---|---|---|
| `fb_dtsg` | CSRF token chính | Định dạng `token:29:1792490286` |
| `jazoest` | CSRF phụ | ✅ `"2" + 5788 = 25788` |
| `lsd` | Nonce phiên legacy | Sinh mới theo phiên |

> `jazoest` phụ thuộc trực tiếp `fb_dtsg`, nên không dùng lại giá trị cũ khi đổi token.

### 3.4. Payload render / hydration

`__dyn` (320), `__csr` (1006), `__hsdp` (609), `__hblp` (884), `__sjsp` (304) đều là chuỗi mã hoá tự sinh, khác sample 1 dù cùng độ dài — phản ánh cây component/route khác (`CometHomeRoute` thay vì `CometSinglePostDialogRoute`). Không cần thiết khi gọi GraphQL trực tiếp.

### 3.5. Metadata GraphQL

- Cùng `doc_id=29516870347952028` với sample 1: **cùng một persisted mutation** `ComposerStoryCreateMutation`, chỉ khác `variables`.
- `server_timestamps=true`, `fb_api_caller_class=RelayModern` giữ nguyên.

---

## 4. Phân tích `variables`

Gồm 57 khoá: `input` + 22 khoá cấu hình UI + 34 cờ Relay (giống hệt bộ cờ của sample 1, cùng giá trị).

### 4.1. Các khoá cấp cao nhất (ngoài `input`)

| Khoá | Giá trị | Ý nghĩa |
|---|---|---|
| `feedLocation` | `GROUP` | Thao tác trong bối cảnh group (sample 1: `NEWSFEED`). |
| `feedbackSource` | `0` | Nguồn feedback = group (sample 1: `1`). |
| `focusCommentID` | `null` | Không focus bình luận. |
| `gridMediaWidth` | `null` | Không áp dụng. |
| `groupID` | `null` | Không truyền trực tiếp; group đích nằm ở `input.audience.to_id`. |
| `scale` | `1` | Tỉ lệ hiển thị. |
| `privacySelectorRenderLocation` | `COMET_STREAM` | Nơi render privacy selector. |
| `checkPhotosToReelsUpsellEligibility` | `false` | Không kiểm tra upsell Photos → Reels. |
| `referringStoryRenderLocation` | `null` | Không có story tham chiếu. |
| `renderLocation` | `group` | Render trong group (sample 1: `homepage_stream`). |
| `useDefaultActor` | `false` | Không dùng actor mặc định. |
| `inviteShortLinkKey` | `null` | Không có link mời. |
| `isFeed` | `false` | Không phải feed thường. |
| `isGroup` | `true` | **Đăng trong group** (khác biệt chính so với sample 1). |
| `isFundraiser` / `isFunFactPost` / `isEvent` / `isTimeline` / `isSocialLearning` / `isPageNewsFeed` / `isProfileReviews` / `isWorkSharedDraft` | `false` | Các bối cảnh đặc biệt khác đều tắt. |

> Lưu ý: `groupID = null` nhưng `isGroup = true` và `feedLocation = GROUP`. Server xác định group qua `input.audience.to_id`, không qua `groupID` ở cấp ngoài.

### 4.2. `input` — dữ liệu mutation

| Trường | Giá trị | Ý nghĩa |
|---|---|---|
| `composer_entry_point` | `inline_composer` | Composer mở inline (sample 1: `share_modal`). |
| `composer_source_surface` | `group` | Bề mặt nguồn là group. |
| `composer_type` | `group` | Loại composer: đăng vào group (sample 1: `share`). |
| `logging.composer_session_id` | `d6435e0f-a9a3-4237-9885-54785ec82993` | Session id của composer. |
| `source` | `WWW` | Nền tảng web. |
| `is_tracking_encrypted` | `true` | Tracking đã mã hoá. |
| `tracking` | mảng: chuỗi **1.972 ký tự** + `null` | Blob tracking hành vi (dài gấp đôi sample 1). |
| `message` | `{ "ranges": [], "text": "Chia sẻ nha" }` | **Nội dung bài đăng**. |
| `with_tags_ids` | `null` | Không tag ai. |
| `inline_activities` | `[]` | Không có activity inline (feeling/check-in...). |
| `text_format_preset_id` | `"0"` | Không dùng preset định dạng text. |
| `group_flair` | `{ "flair_id": null }` | Không gắn flair cho group. |
| `attachments` | 1 link attachment | Xem 4.3. |
| `composed_text` | object 7 trường | Biểu diễn rich-text của nội dung (xem 4.4). |
| `navigation_data.attribution_id_v2` | `CometHomeRoot.react,comet.home,logo,1796111088289,286281,4748854339,,` | Attribution: từ trang chủ, qua logo, timestamp ms. |
| `event_share_metadata.surface` | `newsfeed` | Bề mặt chia sẻ. |
| `audience.to_id` | `1052274051191670` | **ID group đích** (thay cho `privacy` của sample 1). |
| `actor_id` | `61573394223842` | Người thực hiện. |
| `client_mutation_id` | `"6"` | Số thứ tự mutation phía client. |

Khác sample 1: **không có** `reshare_original_post`, `audience.privacy`, `idempotence_token`; **có thêm** `with_tags_ids`, `inline_activities`, `text_format_preset_id`, `group_flair`, `composed_text`.

### 4.3. `attachments[0].link` và `share_scrape_data`

```json
{
  "link": {
    "link_call_to_action_type": null,
    "link_preview_photo_id": null,
    "share_scrape_data": "{\"share_type\":22,\"share_params\":[1080575568329936]}"
  }
}
```

Parse lần 2:

```json
{ "share_type": 22, "share_params": [1080575568329936] }
```

- `share_type = 22`: loại đối tượng được chia sẻ lần này (sample 1 là `37` — post). Đây là loại khác, gắn với ngữ cảnh group.
- `share_params[0] = 1080575568329936`: ID đối tượng nguồn được chia sẻ.
- `audience.to_id = 1052274051191670`: ID group nhận bài — **khác** với `share_params`, nên không nhầm hai giá trị này.
- Không có CTA, không có ảnh preview (`null`).

### 4.4. `composed_text` — rich text

| Trường | Giá trị thô | Sau khi parse |
|---|---|---|
| `blocks` | `["Chia sẻ nha"]` | 1 block text. |
| `block_types` | `[0]` | Block type 0 = đoạn text thường. |
| `block_depths` | `[0]` | Độ sâu 0 (không nested). |
| `block_data` | `["{}"]` | `[{}]` — không metadata. |
| `entities` | `["[]"]` | `[[]]` — không entity (không tag/link). |
| `entity_map` | `"{}"` | Không map entity. |
| `inline_styles` | `["[]"]` | `[[]]` — không style. |

→ Nội dung thuần text, không mention, không link, không định dạng.

### 4.5. `tracking`

Chuỗi base64-like **1.972 ký tự** + `null`, dài hơn nhiều so với sample 1 (939 ký tự), phù hợp với phiên/trang có nhiều tương tác hơn. Đây là blob mã hoá (`is_tracking_encrypted = true`), không cần khi tái tạo request.

### 4.6. 34 cờ Relay provider

Giống **hoàn toàn** sample 1: cùng 34 khoá `__relay_internal__pv__*`, cùng giá trị (`CometUFICommentAutoTranslationTyperelayprovider = "AUTO_TRANSLATE"`, `GroupsCometGYSJFeedItemHeightrelayprovider = 206`, còn lại boolean). Xem bảng đầy đủ trong `sample_params.md` mục 4.6 — không lặp lại ở đây.

---

## 5. Kiểm chứng chéo

| Kiểm tra | Kết quả |
|---|---|
| `av` = `__user` = `input.actor_id` | ✅ `61573394223842` |
| `__rev` = `__spin_r` | ✅ `1056658690` |
| `jazoest` = `"2" + sum(ASCII(fb_dtsg))` | ✅ `"2" + 5788 = 25788` |
| `__spin_t` ↔ attribution timestamp | ✅ 07:38:51 ↔ 07:44:48 (cùng ngày, click sau khi tải trang) |
| `__crn` ↔ attribution root | ✅ `CometHomeRoute` ↔ `CometHomeRoot.react,comet.home` |
| `doc_id` = sample 1 | ✅ cùng `29516870347952028` |
| Bộ cờ Relay = sample 1 | ✅ 34/34 giống hệt |

---

## 6. So sánh trực tiếp với sample 1

| Khía cạnh | `sample.txt` | `sample-2.txt` |
|---|---|---|
| Hành động | Chia sẻ bài viết lên News Feed | Đăng/chia sẻ vào Group kèm text |
| `composer_type` | `share` | `group` |
| `composer_entry_point` | `share_modal` | `inline_composer` |
| `__crn` | `CometSinglePostDialogRoute` | `CometHomeRoute` |
| `feedLocation` / `renderLocation` | `NEWSFEED` / `homepage_stream` | `GROUP` / `group` |
| `isFeed` / `isGroup` | `true` / `false` | `false` / `true` |
| Quyền riêng tư | `audience.privacy` = `FRIENDS` | `audience.to_id` = `1052274051191670` |
| Nội dung | rỗng (`""`) | `"Chia sẻ nha"` |
| `share_type` / `share_params` | `37` / `[1687780169520691]` | `22` / `[1080575568329936]` |
| `client_mutation_id` | `"1"` | `"6"` |
| `jazoest` | `25636` | `25788` |
| `tracking` | 939 ký tự | 1.972 ký tự |
| `__req` / `__spin_t` | `3n` / 07:15:19 | `7m` / 07:38:51 |

---

## 7. Cách tái tạo request (tham khảo)

```bash
curl 'https://www.facebook.com/api/graphql/' \
  --data-urlencode 'av=<USER_ID>' \
  --data-urlencode '__user=<USER_ID>' \
  --data-urlencode '__a=1' \
  --data-urlencode 'fb_dtsg=<TOKEN>' \
  --data-urlencode 'jazoest=<2+sum_ascii(fb_dtsg)>' \
  --data-urlencode 'lsd=<LSD>' \
  --data-urlencode 'fb_api_caller_class=RelayModern' \
  --data-urlencode 'fb_api_req_friendly_name=ComposerStoryCreateMutation' \
  --data-urlencode 'server_timestamps=true' \
  --data-urlencode 'doc_id=29516870347952028' \
  --data-urlencode 'variables@variables-2.json'
```

`variables-2.json` = object `variables` trong `sample-2.json`.

**Phải lấy mới:** `fb_dtsg`, `jazoest`, `lsd`, `__s`, `__hsi`, `__spin_t`, `__dyn`, `__csr`, `__hsdp`, `__hblp`, `__sjsp`.

---

## 8. Lưu ý bảo mật

- File chứa **token phiên/CSRF thật** (`fb_dtsg`, `lsd`, `__s`) và ID người dùng → không chia sẻ công khai.
- `tracking` là blob hành vi mã hoá 1.972 ký tự, không nên cố giải mã.
- Nội dung bài đăng và ID group là dữ liệu cá nhân — cần cân nhắc khi lưu trữ/chia sẻ.
