# Phân tích tham số request trong `sample.txt`

## 1. Tổng quan

`sample.txt` chứa **body URL-encoded** (application/x-www-form-urlencoded) của một request GraphQL do Facebook web (Comet) gửi đi.

| Thuộc tính | Giá trị |
|---|---|
| Loại request | GraphQL mutation (Relay Modern) |
| Endpoint | `POST https://www.facebook.com/api/graphql/` |
| Operation | `ComposerStoryCreateMutation` |
| `doc_id` | `29516870347952028` |
| Số tham số | 29 |
| Thời điểm | `1796109319` = **2026-12-01 07:15:19 UTC** |
| Người dùng (`av` / `__user` / `actor_id`) | `61573394223842` |
| Hành động | Chia sẻ (share) một bài viết gốc lên News Feed, quyền riêng tư **FRIENDS** |
| Bài viết gốc (`share_params`) | `1687780169520691`, `share_type = 37` |

Kết quả đầy đủ đã được chuẩn hoá vào [`sample.json`](./sample.json): toàn bộ 29 tham số đã URL-decode, riêng `variables` được parse thành object JSON lồng nhau; file vẫn giữ `raw_query` gốc để đối chiếu.

---

## 2. Bảng 29 tham số cấp request

| # | Tham số | Giá trị (đã decode, rút gọn) | Kiểu | Ý nghĩa / vai trò |
|---|---|---|---|---|
| 1 | `av` | `61573394223842` | number (string) | ID tài khoản đang đăng nhập (viewer/actor). Trùng `__user` và `input.actor_id`. |
| 2 | `__aaid` | `0` | number | ID tài khoản quảng cáo (ad account); `0` = không có / không dùng. |
| 3 | `__user` | `61573394223842` | number | ID user hiện tại, dùng cho phân vùng cache và logging phía server. |
| 4 | `__a` | `1` | number | Cờ "async request" của Facebook AJAX (`1` = gọi bất đồng bộ). |
| 5 | `__req` | `3n` | base36 | Số thứ tự request trong phiên (base36), dùng để ghép request/response. |
| 6 | `__hs` | `20788.HYP:comet_pkg.2.1...0` | string | Hash phiên bản "haste" / gói JS server-side (`comet_pkg`), dùng kiểm tra phiên bản bundle. |
| 7 | `dpr` | `1` | number | Device Pixel Ratio của màn hình (1 = màn hình chuẩn, không Retina/HiDPI). |
| 8 | `__ccg` | `EXCELLENT` | enum | Chất lượng kết nối mạng mà client tự đánh giá (`EXCELLENT`, `GOOD`, `POOR`...). |
| 9 | `__rev` | `1056658690` | number | Revision build frontend đang chạy. |
| 10 | `__s` | `5zbh3t:07nyr2:xuzdx9` | string | Session token nội bộ, 3 phần ngăn bởi `:` (session id / tương tác / hash). |
| 11 | `__hsi` | `7714230785978835737` | number | Hydration Session ID — định danh lượt tải trang/SSR hiện tại. |
| 12 | `__dyn` | `7xe5WKewgUng5K8...` (320 ký tự) | base64-like | Danh sách module/bundle JS động (dynamic bundles) mà client đã nạp. |
| 13 | `__csr` | `g6Z4gJMPlgR4...` (1006 ký tự) | base64-like | Client-side rendered content hash — mô tả cây component đã render (chống cache/SSR mismatch). |
| 14 | `__hsdp` | `g4v682sgb8mC...` (609 ký tự) | base64-like | Hydration Server Data Props — dữ liệu props server đã nhúng cho React hydrate. |
| 15 | `__hblp` | `1_yC3x6C4iDx...` (884 ký tự) | base64-like | Hydration Bootloader Payload — payload khởi động/khôi phục state phía client. |
| 16 | `__sjsp` | `g4v682sgb8mC...` (304 ký tự) | base64-like | Server JS Payload — tham số cấu hình JS phía server cho trang. |
| 17 | `__comet_req` | `15` | number | Phiên bản/loại request của giao diện Comet (router version). |
| 18 | `fb_dtsg` | `NAfzCE6FDxeykCRuwlvesbMebXGSY0nUlDQurHb48-oAMJDKHbTYrmw:29:1792490286` | token | **CSRF token** chính của Facebook (form token), gồm token:version:timestamp. |
| 19 | `jazoest` | `25636` | number | Token chống CSRF phụ sinh từ `fb_dtsg`: `"2" + tổng mã ASCII các ký tự`. |
| 20 | `lsd` | `WZLyizMDccNhouP9XIoWhr` | token | Legacy Site Data — nonce phiên cũ, vẫn được gửi kèm để tương thích. |
| 21 | `__spin_r` | `1056658690` | number | Revision của deployment đang phục vụ (thường trùng `__rev`). |
| 22 | `__spin_b` | `trunk` | string | Nhánh build/deploy (`trunk` = nhánh chính). |
| 23 | `__spin_t` | `1796109319` | unix ts | Thời điểm server tạo/phục vụ trang (2026-12-01 07:15:19 UTC). |
| 24 | `__crn` | `comet.fbweb.CometSinglePostDialogRoute` | string | Tên route React đang mở — hộp thoại xem bài viết đơn (single post dialog). |
| 25 | `fb_api_caller_class` | `RelayModern` | string | Lớp client gọi API — Relay Modern (GraphQL client của Facebook). |
| 26 | `fb_api_req_friendly_name` | `ComposerStoryCreateMutation` | string | Tên operation GraphQL: mutation tạo story từ composer (đăng/chia sẻ bài). |
| 27 | `server_timestamps` | `true` | boolean | Yêu cầu server trả kèm timestamp trong response. |
| 28 | `variables` | object JSON (5.928 ký tự encoded → 5.066 decoded) | JSON | Toàn bộ biến đầu vào của mutation (phân tích ở mục 4). |
| 29 | `doc_id` | `29516870347952028` | number | ID của persisted GraphQL document (query/mutation đã lưu server-side). |

---

## 3. Phân tích theo nhóm chức năng

### 3.1. Định danh người dùng & phiên

- `av`, `__user`, `input.actor_id` **cùng giá trị** `61573394223842` → xác nhận đây là request của chính chủ tài khoản, không phải page/actor khác.
- `__req=3n` (base36 = 131 thập phân) chỉ là bộ đếm request, không mang ý nghĩa bảo mật.
- `__hsi` + `__hs` + `__s` tạo thành bộ "dấu vân tay phiên" để server đối chiếu phiên SSR/hydration.

### 3.2. Build & deployment

- `__rev` = `__spin_r` = `1056658690` → frontend và deployment cùng một revision.
- `__spin_b=trunk`, `__spin_t=1796109319`, `__rev` thường bị Facebook thay đổi liên tục; **không nên hard-code** khi tái tạo request.
- `__comet_req=15` và `__crn=comet.fbweb.CometSinglePostDialogRoute` cho biết request phát sinh từ route hộp thoại bài viết đơn.

### 3.3. Client hints

- `dpr=1`: màn hình 1x.
- `__ccg=EXCELLENT`: mạng tốt, server có thể trả nhiều dữ liệu hơn.
- `__hs`: phiên bản gói `comet_pkg`.

### 3.4. Bảo mật / chống CSRF

| Tham số | Vai trò | Ghi chú |
|---|---|---|
| `fb_dtsg` | Token CSRF chính | Định dạng `token:version:timestamp`; phải lấy mới từ trang trước khi gọi. |
| `jazoest` | Token CSRF phụ | Kiểm chứng: tổng ASCII của `fb_dtsg` = `5636`, ghép `"2"` → `25636` khớp giá trị thực tế. |
| `lsd` | Nonce phiên legacy | Sinh ngẫu nhiên mỗi phiên, gửi kèm để hợp lệ với các endpoint cũ. |

> `jazoest` **không phải** giá trị cố định — nó phụ thuộc trực tiếp vào `fb_dtsg`, nên khi đổi token phải tính lại.

### 3.5. Payload render / hydration

`__dyn`, `__csr`, `__hsdp`, `__hblp`, `__sjsp` là các chuỗi mã hoá do Facebook sinh tự động, mô tả:

- module JS đã nạp (`__dyn`),
- cây component đã render (`__csr`),
- props/dữ liệu server nhúng (`__hsdp`, `__hblp`),
- cấu hình JS server (`__sjsp`).

Chúng rất dài, thay đổi theo từng lần tải trang và **không cần thiết** nếu gọi GraphQL trực tiếp; server thường không kiểm tra chặt các giá trị này.

### 3.6. Metadata GraphQL

- `fb_api_caller_class=RelayModern` + `fb_api_req_friendly_name=ComposerStoryCreateMutation`: cặp chuẩn để server định tuyến operation.
- `doc_id=29516870347952028`: thay cho việc gửi toàn bộ query text; server tra persisted document theo ID này.
- `server_timestamps=true`: yêu cầu response kèm mốc thời gian server.
- `variables`: xem mục 4.

---

## 4. Phân tích `variables`

`variables` sau khi decode là JSON có 57 khoá: 1 khoá `input` (chi tiết mutation) + 22 khoá cấu hình UI + **34 cờ Relay provider** (`__relay_internal__pv__*`).

### 4.1. Các khoá cấp cao nhất (ngoài `input`)

| Khoá | Giá trị | Ý nghĩa |
|---|---|---|
| `feedLocation` | `NEWSFEED` | Vị trí feed nơi thao tác diễn ra. |
| `feedbackSource` | `1` | Nguồn feedback (1 = news feed). |
| `focusCommentID` | `null` | Không focus bình luận nào. |
| `gridMediaWidth` | `null` | Không áp dụng cho lưới media. |
| `groupID` | `null` | Không phải bài trong group. |
| `scale` | `1` | Tỉ lệ hiển thị. |
| `privacySelectorRenderLocation` | `COMET_STREAM` | Nơi render bộ chọn quyền riêng tư. |
| `checkPhotosToReelsUpsellEligibility` | `false` | Không kiểm tra upsell Photos → Reels. |
| `referringStoryRenderLocation` | `null` | Không có story tham chiếu. |
| `renderLocation` | `homepage_stream` | Render tại trang chủ. |
| `useDefaultActor` | `false` | Không dùng actor mặc định. |
| `inviteShortLinkKey` | `null` | Không có link mời. |
| `isFeed` | `true` | Thao tác từ feed. |
| `isFundraiser` / `isFunFactPost` / `isGroup` / `isEvent` / `isTimeline` / `isSocialLearning` / `isPageNewsFeed` / `isProfileReviews` / `isWorkSharedDraft` | `false` | Tất cả bối cảnh đặc biệt đều tắt → bài chia sẻ thông thường. |

### 4.2. `input` — dữ liệu mutation

| Trường | Giá trị | Ý nghĩa |
|---|---|---|
| `composer_entry_point` | `share_modal` | Mở composer từ modal chia sẻ. |
| `composer_source_surface` | `feed_story` | Bề mặt nguồn là story trên feed. |
| `composer_type` | `share` | Loại composer: chia sẻ bài có sẵn. |
| `idempotence_token` | `aec21ad8-1e5f-4726-be09-a19caeb6970c_FEED` | Chống tạo trùng bài khi retry; hậu tố `_FEED` chỉ bề mặt feed. |
| `source` | `WWW` | Nguồn nền tảng web. |
| `attachments` | 1 link attachment | Xem 4.3. |
| `reshare_original_post` | `RESHARE_ORIGINAL_POST` | Chia sẻ nguyên bài gốc (không kèm nội dung mới). |
| `audience.privacy` | `base_state=FRIENDS`, `allow=[]`, `deny=[]`, `tag_expansion_state=UNSPECIFIED` | Quyền riêng tư: **Bạn bè**. |
| `is_tracking_encrypted` | `true` | Chuỗi tracking đã mã hoá. |
| `tracking` | mảng 2 phần tử: chuỗi 939 ký tự + `null` | Dữ liệu tracking hành vi đã mã hoá. |
| `message` | `{ "ranges": [], "text": "" }` | Không kèm caption/nội dung khi chia sẻ. |
| `logging.composer_session_id` | `aec21ad8-1e5f-4726-be09-a19caeb6970c` | Session id của composer (trùng phần đầu idempotence token). |
| `navigation_data.attribution_id_v2` | `CometSinglePostDialogRoot.react,comet.post.single_dialog.group,via_cold_start,1796109321071,726218,,,` | Chuỗi attribution: component gốc, route, cách vào (`via_cold_start`), timestamp ms, ID. |
| `event_share_metadata.surface` | `newsfeed` | Chia sẻ từ newsfeed. |
| `actor_id` | `61573394223842` | ID người thực hiện. |
| `client_mutation_id` | `"1"` | ID mutation phía client (đánh số trong phiên). |

### 4.3. `attachments[0].link` và `share_scrape_data`

```json
{
  "link": {
    "link_call_to_action_type": null,
    "link_preview_photo_id": null,
    "share_scrape_data": "{\"share_type\":37,\"share_params\":[1687780169520691]}"
  }
}
```

- `share_scrape_data` là **chuỗi JSON lồng trong chuỗi** (double-encoded). Sau khi parse lần 2:

```json
{ "share_type": 37, "share_params": [1687780169520691] }
```

- `share_type = 37`: mã loại đối tượng được chia sẻ (bài viết/post).
- `share_params[0] = 1687780169520691`: **ID bài viết gốc** được chia sẻ.
- `link_call_to_action_type`, `link_preview_photo_id` đều `null` → không có CTA, không có ảnh preview đính kèm.

### 4.4. `audience.privacy`

```json
{
  "allow": [],
  "base_state": "FRIENDS",
  "deny": [],
  "tag_expansion_state": "UNSPECIFIED"
}
```

- `base_state = FRIENDS`: đối tượng xem là bạn bè.
- `allow` / `deny` rỗng: không có ngoại lệ cho phép/chặn.
- `tag_expansion_state = UNSPECIFIED`: không cấu hình mở rộng tag.

### 4.5. `tracking`

Mảng gồm 1 chuỗi base64-like dài 939 ký tự và `null`. Đây là blob tracking được mã hoá (`is_tracking_encrypted = true`), chứa dữ liệu hành vi/clickstream. Không giải mã được nếu không có khoá phía Facebook; có thể bỏ qua khi tái tạo request.

### 4.6. 34 cờ Relay provider (`__relay_internal__pv__*`)

Đây là các **feature gate / rollout flags** do server nhúng vào để client bật/tắt tính năng. Giá trị `true/false/string/số` phản ánh cấu hình thử nghiệm tại thời điểm chụp.

| Cờ (rút gọn bỏ tiền tố `__relay_internal__pv__`) | Giá trị |
|---|---|
| `GeminiUFISaveToKnowledgeHubGKrelayprovider` | `false` |
| `CometUFIShareActionMigrationrelayprovider` | `true` |
| `GHLShouldChangeSponsoredDataFieldNamerelayprovider` | `true` |
| `GHLShouldChangeAdIdFieldNamerelayprovider` | `true` |
| `CometUFI_dedicated_comment_routable_dialog_gkrelayprovider` | `true` |
| `CometUFICommentAutoTranslationTyperelayprovider` | `"AUTO_TRANSLATE"` |
| `IsWorkUserrelayprovider` | `false` |
| `CometUFICommentAvatarStickerAnimatedImagerelayprovider` | `false` |
| `CometUFICommentActionLinksRewriteEnabledrelayprovider` | `true` |
| `CometUFICommentActionLinkStableIDsrelayprovider` | `false` |
| `ShowWorkplaceAgentAttributionrelayprovider` | `false` |
| `CometUFIReactionsEnableShortNamerelayprovider` | `false` |
| `CometUFISingleLineUFIrelayprovider` | `true` |
| `CometFeedStory_enable_reactor_facepilerelayprovider` | `false` |
| `CometFeedStory_enable_social_bubblesrelayprovider` | `false` |
| `CometFeedStory_enable_post_permalink_white_space_clickrelayprovider` | `false` |
| `TestPilotShouldIncludeDemoAdUseCaserelayprovider` | `false` |
| `FBReels_deprecate_short_form_video_context_gkrelayprovider` | `true` |
| `FBReels_enable_view_dubbed_audio_type_gkrelayprovider` | `true` |
| `CometFeedShareMedia_shouldPrefetchShareImagerelayprovider` | `true` |
| `CometImmersivePhotoCanUserDisable3DMotionrelayprovider` | `false` |
| `WorkCometIsEmployeeGKProviderrelayprovider` | `false` |
| `IsMergQAPollsrelayprovider` | `false` |
| `FBReelsMediaFooter_comet_enable_reels_ads_gkrelayprovider` | `true` |
| `relay_provider_comet_ufi_ssr_seo_deferrelayprovider` | `true` |
| `FBReelsIFUTileContent_reelsIFUPlayOnHoverrelayprovider` | `true` |
| `GroupsCometGYSJFeedItemHeightrelayprovider` | `206` |
| `StoriesShouldEnablePhotosensitiveContentWarningrelayprovider` | `false` |
| `ShouldEnableBakedInTextStoriesrelayprovider` | `false` |
| `StoriesShouldIncludeFbNotesrelayprovider` | `true` |
| `groups_comet_use_glvrelayprovider` | `false` |
| `GHLShouldChangeSponsoredAuctionDistanceFieldNamerelayprovider` | `true` |
| `GHLShouldUseSponsoredAuctionLabelFieldNameV1relayprovider` | `true` |
| `GHLShouldUseSponsoredAuctionLabelFieldNameV2relayprovider` | `false` |

---

## 5. Kiểm chứng chéo các giá trị

| Kiểm tra | Kết quả |
|---|---|
| `av` = `__user` = `input.actor_id` | ✅ cùng `61573394223842` |
| `__rev` = `__spin_r` | ✅ cùng `1056658690` |
| `jazoest` = `"2" + sum(ASCII(fb_dtsg))` | ✅ `"2" + 5636 = 25636` |
| `composer_session_id` là tiền tố `idempotence_token` | ✅ cùng `aec21ad8-1e5f-4726-be09-a19caeb6970c` |
| `__spin_t` ↔ timestamp trong `attribution_id_v2` | ✅ 1796109319s ↔ 1796109321071ms (lệch ~2 giây) |
| `__crn` ↔ route attribution | ✅ `CometSinglePostDialog...` ↔ `comet.post.single_dialog...` |

---

## 6. Cách tái tạo request (tham khảo)

Request gốc tương đương:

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
  --data-urlencode 'variables@variables.json'
```

Trong đó `variables.json` là object `variables` trong `sample.json`.

**Bắt buộc phải lấy mới:** `fb_dtsg`, `jazoest`, `lsd`, `__s`, `__rev`, `__spin_*`, `doc_id`. Các trường `__dyn`, `__csr`, `__hsdp`, `__hblp`, `__sjsp` có thể bỏ qua trong nhiều trường hợp.

---

## 7. Lưu ý bảo mật

- File chứa **token phiên và CSRF token thật** (`fb_dtsg`, `lsd`, `__s`) cùng ID người dùng → không chia sẻ công khai.
- `tracking` là blob hành vi đã mã hoá; không nên cố giải mã nếu không có quyền.
- Các giá trị deployment (`__rev`, `__spin_t`) và feature flags thay đổi liên tục, chỉ có giá trị tại thời điểm chụp 2026-12-01.
