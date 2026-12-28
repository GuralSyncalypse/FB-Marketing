"""Quét bình luận/reply của một bài viết Facebook.

Transport GraphQL nằm ở ``bot.graphql``; parse ở
``services.comment_extractor``. Module này chỉ điều phối phân trang, lưu JSON
và xuất Excel/CSV.
"""

from __future__ import annotations

import json
import base64
import os
import re
import time
from urllib.parse import parse_qs, urlsplit
from functools import partial
from selenium.common.exceptions import TimeoutException

import pandas as pd

from services.comment_extractor import (
    CommentParseError,
    feedback_global_id,
    dedupe_comments,
    parse_comments_page,
    parse_replies_page,
)

from .paths import APP_DIR


COMMENT_EXPORT_COLUMNS = (
    "post_id",
    "comment_id",
    "parent_comment_id",
    "depth",
    "is_reply",
    "author_id",
    "author_name",
    "author_url",
    "content",
    "reaction_count",
    "reply_count",
    "created_at",
    "permalink",
    "attachment_count",
    "attachment_urls",
    "is_hidden_by_viewer",
    "is_disabled",
    "scraped_at",
)


def _short(value, limit: int = 24) -> str:
    """Rút gọn cursor/token để log không làm rối console."""
    text = str(value or "")
    if not text:
        return "-"
    return text[:limit] + ("..." if len(text) > limit else "")

# URL dạng bài thường có sẵn ID feedback. Reel/permalink đặc biệt cần đọc
# ``"post_id"`` trong page source vì ID trên URL là video/story ID.
POST_URL_ID_PATTERNS = (
    re.compile(r"/posts/(\d+)"),
    re.compile(r"/permalink/(\d+)"),
    re.compile(r"[?&]story_fbid=(\d+)"),
    re.compile(r"[?&]multi_permalinks=(\d+)"),
)
PAGE_POST_ID_PATTERNS = (
    re.compile(r'"post_id"\s*:\s*"(\d+)"'),
    re.compile(r'"feedback_id"\s*:\s*"(\d+)"'),
    re.compile(r"feedback%3A(\d+)"),
)


def _url_pfbid(target):
    url = urlsplit(target)
    if url.hostname and url.hostname.lower() not in {"facebook.com", "www.facebook.com", "m.facebook.com"}:
        return None
    path = url.path.strip("/")
    match = re.fullmatch(r"[^/]+/posts/(pfbid[A-Za-z0-9]+)", path)
    if match:
        return match[1]
    ids = parse_qs(url.query).get("story_fbid", [])
    if path == "permalink.php" and len(ids) == 1 and re.fullmatch(r"pfbid[A-Za-z0-9]+", ids[0]):
        return ids[0]
    return None


def _story_feedback_keys(html, post_id):
    """Prefer explicit post ownership; never inherit it into comment branches."""
    post_id = str(post_id)
    direct_keys = set()
    inherited_keys = set()
    comment_branches = {
        "comments", "top_level_comments", "replies", "replies_connection",
        "comment", "comment_action_links", "parent_object_ent",
    }

    def visit(value, owner=None):
        if isinstance(value, list):
            for child in value:
                visit(child, owner)
        elif isinstance(value, dict):
            if value.get("__typename") == "Comment":
                return
            if value.get("__typename") == "Story" or "post_id" in value:
                owner = str(value.get("post_id") or "")
            feedback = value.get("feedback")
            if owner == post_id and isinstance(feedback, dict):
                try:
                    decoded = base64.b64decode(feedback.get("id") or "", validate=True).decode()
                except (ValueError, UnicodeError):
                    decoded = ""
                if re.fullmatch(r"feedback:pfbid[A-Za-z0-9]+", decoded):
                    keys = direct_keys if str(value.get("post_id") or "") == post_id else inherited_keys
                    keys.add(decoded.split(":", 1)[1])
            for name, child in value.items():
                # A feedback object can itself contain comments and parent references.
                # Its nested feedback IDs cannot establish ownership of this story.
                if name in comment_branches or (
                    name == "feedback" and isinstance(child, dict) and child.get("id")
                ):
                    continue
                if isinstance(child, (dict, list)):
                    visit(child, owner)
    for script in re.findall(r'<script\b[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        if post_id in script:
            try:
                visit(json.loads(script))
            except ValueError:
                continue
    return direct_keys or inherited_keys


def _comment_rows(comments: list[dict]) -> list[dict]:
    rows = []
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        urls = comment.get("attachment_urls") or []
        if isinstance(urls, str):
            urls = [urls]
        elif not isinstance(urls, (list, tuple)):
            urls = []
        urls = [str(url) for url in urls if url]
        rows.append(
            {
                "post_id": str(comment.get("post_id") or ""),
                "comment_id": str(comment.get("comment_id") or ""),
                "parent_comment_id": str(
                    comment.get("parent_comment_id") or ""
                ),
                "depth": comment.get("depth") or 0,
                "is_reply": bool(comment.get("is_reply")),
                "author_id": str(comment.get("author_id") or ""),
                "author_name": comment.get("author_name") or "",
                "author_url": comment.get("author_url") or "",
                "content": str(comment.get("content") or ""),
                "reaction_count": comment.get("reaction_count"),
                "reply_count": comment.get("reply_count"),
                "created_at": comment.get("created_at") or "",
                "permalink": comment.get("permalink") or "",
                "attachment_count": len(urls),
                "attachment_urls": " | ".join(urls),
                "is_hidden_by_viewer": bool(
                    comment.get("is_hidden_by_viewer")
                ),
                "is_disabled": bool(comment.get("is_disabled")),
                "scraped_at": comment.get("scraped_at") or "",
            }
        )
    return rows


def _truncate_excel_cells(dataframe: pd.DataFrame) -> pd.DataFrame:
    result = dataframe.copy()
    for column in result.columns:
        result[column] = result[column].map(
            lambda value: (
                value[:32000]
                if isinstance(value, str) and len(value) > 32000
                else value
            )
        )
    return result


def export_comments_to_spreadsheet(
    json_filepath: str,
    output_dir: str | None = None,
    output_basename: str | None = None,
) -> dict:
    """Xuất JSON bình luận ra cả .xlsx và .csv.

    Trả về ``{"csv": path, "xlsx": path}``; định dạng lỗi sẽ bị bỏ qua để
    định dạng còn lại vẫn được tạo.
    """
    if not os.path.exists(json_filepath):
        print(f"⚠️ Không tìm thấy file JSON bình luận: {json_filepath}")
        return {}

    try:
        with open(json_filepath, "r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"⚠️ Không đọc được file JSON bình luận: {error}")
        return {}

    if isinstance(payload, dict):
        comments = payload.get("comments") or []
    elif isinstance(payload, list):
        comments = payload
    else:
        comments = []

    rows = _comment_rows(comments)
    if not rows:
        print("⚠️ File JSON không có bình luận nào để xuất Excel/CSV.")
        return {}

    base_name = output_basename or os.path.splitext(
        os.path.basename(json_filepath)
    )[0]
    target_dir = output_dir or os.path.join(APP_DIR, "data", "processed")
    os.makedirs(target_dir, exist_ok=True)

    csv_path = os.path.join(target_dir, f"{base_name}.csv")
    xlsx_path = os.path.join(target_dir, f"{base_name}.xlsx")
    df = pd.DataFrame(rows, columns=list(COMMENT_EXPORT_COLUMNS))
    exported = {}

    try:
        df.to_csv(csv_path, index=False, encoding="utf-8-sig", na_rep="")
        exported["csv"] = csv_path
    except Exception as error:
        print(f"⚠️ Không xuất được CSV bình luận: {error}")

    try:
        from openpyxl.utils import get_column_letter

        excel_df = _truncate_excel_cells(df)
        with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
            excel_df.to_excel(writer, index=False, sheet_name="Comments")
            worksheet = writer.sheets["Comments"]
            worksheet.freeze_panes = "A2"
            for index, column in enumerate(excel_df.columns, start=1):
                max_length = len(str(column))
                if len(excel_df):
                    max_length = max(
                        max_length,
                        int(excel_df[column].astype(str).map(len).max()),
                    )
                worksheet.column_dimensions[
                    get_column_letter(index)
                ].width = min(max_length + 2, 60)
        exported["xlsx"] = xlsx_path
    except Exception as error:
        print(f"⚠️ Không xuất được Excel bình luận: {error}")

    if exported:
        print(
            f"📊 Đã xuất {len(df)} bình luận ra Excel/CSV:\n"
            + "\n".join(f"   - {path}" for path in exported.values())
        )
    return exported


class CommentMixin:
    def _report_scan_progress(self, message):
        callback = getattr(self, "scan_progress", None)
        if callback:
            callback(message)

    def _read_comment_page(self, fetch, parse, label, cursor):
        for attempt in range(1, 4):
            if self.is_stopped():
                return None
            try:
                response = fetch()
                started = time.perf_counter()
                parsed = parse(response)
                print(f"[Perf] {label} parse_ms={(time.perf_counter() - started) * 1000:.1f}")
                return parsed
            except (CommentParseError, TimeoutException) as error:
                detail = f"{label}, cursor={_short(cursor)}: {error}"
                print(f"[Comments] Lần {attempt}/3: {detail}")
                self._report_scan_progress(f"{label}: lỗi đọc dữ liệu · lần {attempt}/3")
                if attempt == 3:
                    if not hasattr(self, "_comment_page_errors"):
                        self._comment_page_errors = []
                    self._comment_page_errors.append(detail)
                    return None
                delay = attempt * 3
                event = getattr(self, "stop_event", None)
                if event is None:
                    time.sleep(delay)
                elif event.wait(delay):
                    return None

    """Điều phối quét bình luận/reply cho ``FacebookBot``."""

    def resolve_post_feedback_id(
        self,
        post_url_or_id: str,
        wait_seconds: float = 4.0,
        log_prefix: str = "Comments",
    ) -> str:
        """Đổi URL/ID bài viết thành ID feedback dùng cho GraphQL.

        - ID số: trả về nguyên giá trị.
        - URL bài thường (``/posts/``, ``story_fbid=``...): lấy ID ngay từ URL.
        - Reel/permalink không chứa feedback ID: mở URL rồi đọc
          ``"post_id"`` trong page source.
        """
        prefix = log_prefix or "Comments"
        text = str(post_url_or_id or "").strip()
        print(f"[{prefix}] Phân giải bài viết: {text[:160] or '(rỗng)'}")
        if not text:
            raise ValueError("Vui lòng nhập URL hoặc ID bài viết.")
        if text.isdigit():
            print(f"[{prefix}] Dùng ID feedback trực tiếp: {text}")
            return text

        url = text
        if not re.match(r"^https?://", url, flags=re.IGNORECASE):
            url = "https://www.facebook.com/" + url.lstrip("/")
            print(f"[{prefix}] Chuẩn hóa URL: {url}")

        # URL bài thường có ID feedback trực tiếp, không cần mở browser.
        if "/reel/" not in url.lower():
            for pattern in POST_URL_ID_PATTERNS:
                match = pattern.search(url)
                if match:
                    post_id = match.group(1)
                    print(f"[{prefix}] Lấy post_id từ URL: {post_id}")
                    return post_id

        if self.driver is None:
            raise ValueError(
                "Chưa mở browser để đọc ID bài viết từ URL này."
            )

        print(f"[{prefix}] Mở URL để tìm post_id: {url}")
        try:
            self.driver.get(url)
        except Exception as error:
            raise ValueError(
                f"Không mở được URL bài viết: {error}"
            ) from error

        time.sleep(max(0.0, float(wait_seconds)))
        try:
            page_source = self.driver.page_source or ""
        except Exception as error:
            raise ValueError(
                f"Không đọc được nội dung trang bài viết: {error}"
            ) from error
        print(
            f"[{prefix}] Đã đọc page source ({len(page_source)} ký tự), "
            "đang tìm post_id..."
        )

        for pattern in PAGE_POST_ID_PATTERNS:
            match = pattern.search(page_source)
            if match:
                post_id = match.group(1)
                print(f"[{prefix}] Tìm thấy post_id: {post_id}")
                return post_id

        print(f"[{prefix}] Không tìm thấy post_id trong page source.")
        raise ValueError(
            "Không tìm thấy ID feedback của bài viết. "
            "Hãy mở permalink bài viết rồi thử lại."
        )

    def collect_comment_replies(
        self,
        post_id: str,
        parent_comment_id: str,
        expansion_token: str,
        max_replies: int | None = None,
        *, feedback_id=None, feed_location="POST_PERMALINK_DIALOG",
    ) -> list[dict]:
        """Lấy toàn bộ reply của một comment cha."""
        if not expansion_token:
            print(
                f"[Comments] Bỏ qua reply của {parent_comment_id}: "
                "không có expansionToken."
            )
            return []

        print(
            f"[Comments] Bắt đầu lấy reply cho comment {parent_comment_id} "
            f"(token={_short(expansion_token)}, max={max_replies or 'không giới hạn'})"
        )
        replies = []
        seen = set()
        cursors = set()
        cursor = None
        page_number = 0
        while True:
            if self.is_stopped():
                print("[Comments] Đã yêu cầu dừng khi đang lấy reply.")
                break
            page_number += 1
            if cursor in cursors:
                self._comment_page_errors = getattr(self, "_comment_page_errors", [])
                self._comment_page_errors.append(f"Reply {parent_comment_id}: cursor lặp")
                break
            cursors.add(cursor)
            print(
                f"[Comments] Reply page #{page_number} cho {parent_comment_id}: "
                f"cursor={_short(cursor)}"
            )
            page = self._read_comment_page(
                partial(self.fetch_replies_page, post_id, parent_comment_id, expansion_token,
                        cursor=cursor, feedback_id=feedback_id, feed_location=feed_location),
                partial(parse_replies_page, post_id=post_id, parent_comment_id=parent_comment_id),
                f"reply {parent_comment_id}, trang {page_number}", cursor,
            )
            if page is None:
                break
            added = 0
            for reply in page["replies"]:
                key = reply.get("comment_id") or reply.get("global_id")
                if not key or key in seen:
                    print(f"[Comments] Bỏ qua reply trùng/rỗng: {key or '-'}")
                    continue
                seen.add(key)
                replies.append(reply)
                added += 1
                if max_replies and len(replies) >= max_replies:
                    print(
                        f"[Comments] Đạt giới hạn {max_replies} reply "
                        f"cho {parent_comment_id}."
                    )
                    break

            page_info = page["page_info"]
            from services.performance import journal_page
            journal_page(self, "replies", f"{post_id}:{parent_comment_id}", page_number,
                         replies[-added:] if added else [], page_info.get("end_cursor"))
            if max_replies and len(replies) >= max_replies:
                break
            cursor = page_info.get("end_cursor")
            self._report_scan_progress(f"Đang lấy trả lời · {len(replies)} trả lời")
            print(
                f"[Comments] Reply page #{page_number} cho {parent_comment_id}: "
                f"+{added} (tổng {len(replies)}), "
                f"has_next={page_info.get('has_next_page')}, "
                f"next_cursor={_short(cursor)}"
            )
            if not page_info.get("has_next_page") or not cursor:
                break
        print(
            f"[Comments] Hoàn tất reply cho {parent_comment_id}: "
            f"{len(replies)} reply."
        )
        return replies

    def collect_post_comments(
        self,
        post_id: str,
        include_replies: bool = True,
        max_comments: int | None = None,
        max_replies_per_comment: int | None = None,
        feedback_key: str | None = None,
        reply_feed_location="POST_PERMALINK_DIALOG",
    ) -> list[dict]:
        """Lấy bình luận top-level và (tùy chọn) reply của một bài/reel.

        ``post_id`` là ID feedback của bài, ví dụ ``1473471161654707``. Hàm
        giữ thứ tự comment cha do Facebook trả về; reply của mỗi cha được gắn
        ngay sau cha đó.
        """
        top_level = []
        cursors = set()
        self._comment_page_errors = []
        self._verified_comment_post_id = None
        self._comment_source_read = False
        def parse_source_page(response):
            page = parse_comments_page(response)
            if post_id.startswith("pfbid"):
                node = response["data"]["node"]
                if node.get("__typename") != "Feedback" or node.get("id") != feedback_global_id(post_id):
                    raise CommentParseError("Response không xác nhận Feedback của bài nguồn.")
                connection = (node.get("comment_rendering_instance_for_feed_location") or {}).get("comments") or {}
                if not isinstance(connection.get("edges"), list):
                    raise CommentParseError("Response thiếu danh sách bình luận của bài nguồn.")
                ids = set()
                for comment in page["comments"]:
                    try:
                        key = base64.b64decode(comment["global_id"], validate=True).decode()
                    except (ValueError, UnicodeError):
                        continue
                    match = re.fullmatch(r"comment:([0-9]+)_[0-9]+", key)
                    if match:
                        ids.add(match[1])
                if self._verified_comment_post_id:
                    ids.add(self._verified_comment_post_id)
                if len(ids) > 1:
                    raise CommentParseError("Các bình luận trả về thuộc nhiều ID bài khác nhau.")
                self._verified_comment_post_id = next(iter(ids), None)
            self._comment_source_read = True
            return page
        seen = set()
        cursor = None
        page_number = 0

        print(
            f"[Comments] Bắt đầu quét comment cho post {post_id} "
            f"(replies={include_replies}, max={max_comments or 'không giới hạn'})"
        )
        while True:
            if self.is_stopped():
                print("[Comments] Đã yêu cầu dừng khi đang lấy comment.")
                break
            if cursor in cursors:
                self._comment_page_errors.append("Bình luận: cursor lặp")
                break
            cursors.add(cursor)
            page_number += 1
            print(
                f"[Comments] Comment page #{page_number}: cursor={_short(cursor)}"
            )
            page = self._read_comment_page(
                partial(self.fetch_comments_page, feedback_key or post_id, cursor=cursor),
                parse_source_page, f"bình luận trang {page_number}", cursor,
            )
            if page is None:
                break
            added = 0

            for comment in page["comments"]:
                key = comment.get("comment_id") or comment.get("global_id")
                if not key or key in seen:
                    print(f"[Comments] Bỏ qua comment trùng/rỗng: {key or '-'}")
                    continue
                seen.add(key)
                top_level.append(comment)
                added += 1
                if max_comments and len(top_level) >= max_comments:
                    print(
                        f"[Comments] Đạt giới hạn {max_comments} mục top-level."
                    )
                    break

            page_info = page["page_info"]
            cursor = page_info.get("end_cursor")
            print(
                f"[Comments] Comment page #{page_number}: +{added} "
                f"(tổng top-level {len(top_level)}), "
                f"prev={page_info.get('has_previous_page')}, "
                f"next={page_info.get('has_next_page')}, "
                f"next_cursor={_short(cursor)}"
            )
            from services.performance import journal_page
            journal_page(self, "comments", post_id, page_number,
                         top_level[-added:] if added else [], cursor)
            self._report_scan_progress(f"Trang {page_number} · {len(top_level)} bình luận gốc")

            if max_comments and len(top_level) >= max_comments:
                break
            if not page_info.get("has_next_page") or not cursor:
                break

        if self._verified_comment_post_id:
            post_id = self._verified_comment_post_id
            for comment in top_level:
                comment["post_id"] = post_id
        ordered = []
        for parent in top_level:
            if max_comments and len(ordered) >= max_comments:
                break
            ordered.append(parent)
            if max_comments and len(ordered) >= max_comments:
                break

            if not include_replies:
                continue

            reply_count = parent.get("reply_count")
            token = parent.get("expansion_token")
            if not reply_count or not token:
                if reply_count:
                    print(
                        f"[Comments] Comment {parent.get('comment_id')} "
                        f"có {reply_count} reply nhưng thiếu expansionToken."
                    )
                continue

            parent_id = parent.get("comment_id")
            if not parent_id:
                continue

            remaining = None
            if max_comments:
                remaining = max_comments - len(ordered)
                if remaining <= 0:
                    print(
                        f"[Comments] Đã đủ {max_comments} mục, "
                        f"bỏ qua reply của {parent_id}."
                    )
                    break
            reply_limit = max_replies_per_comment
            if remaining is not None:
                reply_limit = (
                    min(reply_limit, remaining)
                    if reply_limit
                    else remaining
                )

            print(
                f"[Comments] Comment {parent_id} có {reply_count} reply "
                f"-> bắt đầu lấy reply (tối đa {reply_limit or 'không giới hạn'})."
            )
            ordered.extend(
                self.collect_comment_replies(
                    post_id,
                    parent_id,
                    token,
                    max_replies=reply_limit,
                    feedback_id=parent.get("feedback_id"),
                    feed_location=reply_feed_location,
                )
            )

        cleaned = []
        for item in dedupe_comments(ordered):
            row = dict(item)
            row.pop("raw_node", None)
            cleaned.append(row)
        reply_total = sum(1 for item in cleaned if item.get("is_reply"))
        print(
            f"[Comments] Hoàn tất quét post {post_id}: "
            f"{len(cleaned)} mục "
            f"({len(cleaned) - reply_total} comment, {reply_total} reply)."
        )
        return cleaned

    def _save_comments_json(
        self,
        post_id: str,
        comments: list[dict],
        source_url: str = "",
        source_info=None,
    ) -> str:
        """Lưu JSON bình luận vào ``data/<uid>/raw/comments_*.json``."""
        scraped_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        cleaned = []
        for comment in comments:
            row = dict(comment)
            row.pop("raw_node", None)
            row.setdefault("scraped_at", scraped_at)
            cleaned.append(row)

        safe_post_id = re.sub(r"[^A-Za-z0-9_-]+", "_", str(post_id)).strip("_")
        if not safe_post_id:
            safe_post_id = "post"
        target_dir = self.data_dir or os.path.join(APP_DIR, "data", "raw")
        os.makedirs(target_dir, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        file_path = os.path.join(
            target_dir, f"comments_{safe_post_id}_{timestamp}.json"
        )

        payload = {
            **(source_info or {}),
            "post_id": str(post_id),
            "source_url": source_url,
            "exported_at": scraped_at,
            "comment_count": len(cleaned),
            "page_errors": getattr(self, "_comment_page_errors", []),
            "top_level_count": sum(
                1 for item in cleaned if not item.get("is_reply")
            ),
            "reply_count": sum(
                1 for item in cleaned if item.get("is_reply")
            ),
            "comments": cleaned,
        }
        with open(file_path, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
        print(
            f"[Comments] Đã lưu JSON: {file_path} "
            f"({payload['comment_count']} mục, "
            f"{payload['top_level_count']} comment, "
            f"{payload['reply_count']} reply)."
        )
        return file_path

    def scan_post_comments(
        self,
        post_id: str,
        include_replies: bool = True,
        max_comments: int | None = None,
        max_replies_per_comment: int | None = None,
        source_url: str = "",
        save: bool = True,
        export: bool = False,
        feedback_key: str | None = None,
    ) -> dict:
        """Quét bình luận và (mặc định) lưu JSON + Excel/CSV.

        Trả về dict gồm ``post_id``, ``comments``, ``json_path`` và
        ``export_paths``.
        """
        path = urlsplit(source_url).path.lower()
        media_viewer = re.search(r"(?:^|/)(?:reels?|videos|watch|photo(?:\.php)?)(?:/|$)", path)
        comments = self.collect_post_comments(
            post_id,
            include_replies=include_replies,
            max_comments=max_comments,
            max_replies_per_comment=max_replies_per_comment,
            feedback_key=feedback_key,
            reply_feed_location="COMET_MEDIA_VIEWER" if media_viewer else "POST_PERMALINK_DIALOG",
        )
        print(
            f"[Comments] Chuẩn bị lưu kết quả post {post_id}: "
            f"{len(comments)} mục."
        )
        source_info = {
            "source_pfbid": _url_pfbid(source_url),
            "requested_feedback_id": feedback_global_id(feedback_key or post_id),
            "verified_post_id": self._verified_comment_post_id,
            "scan_status": ("source_unreadable" if self._comment_page_errors and not self._comment_source_read
                            else "partial" if self._comment_page_errors or self.is_stopped() else "complete"),
        }
        post_id = self._verified_comment_post_id or post_id
        result = {
            **source_info,
            "post_id": str(post_id),
            "source_url": source_url,
            "comments": comments,
            "page_errors": getattr(self, "_comment_page_errors", []),
            "json_path": None,
            "export_paths": {},
        }
        if not save:
            print("[Comments] Bỏ qua lưu file (save=False).")
            return result

        json_path = self._save_comments_json(
            post_id, comments, source_url=source_url, source_info=source_info
        )
        result["json_path"] = json_path

        return result

    def scan_post_comments_from_url(
        self,
        post_url_or_id: str,
        include_replies: bool = True,
        max_comments: int | None = None,
        max_replies_per_comment: int | None = None,
        save: bool = True,
        export: bool = False,
    ) -> dict:
        """Quét bình luận từ URL/ID bài viết (hỗ trợ cả Reel)."""
        print(f"[Comments] Nhận yêu cầu quét từ: {post_url_or_id}")
        target = str(post_url_or_id).strip()
        pfbid = _url_pfbid(target)
        post_id = pfbid or self.resolve_post_feedback_id(post_url_or_id)
        if target.isdigit():
            target = f"https://www.facebook.com/{post_id}"
        elif not re.match(r"^https?://", target, re.I):
            target = "https://www.facebook.com/" + target.lstrip("/")
        if self.driver.current_url != target:
            self.driver.get(target)
        keys = {pfbid} if pfbid else _story_feedback_keys(self.driver.page_source, post_id)
        if len(keys) > 1:
            raise ValueError("Tìm thấy nhiều feedback ID cho cùng bài viết.")
        feedback_key = next(iter(keys), None)
        print(f"[Comments] post_id={post_id}, feedback={feedback_key or post_id}")
        result = self.scan_post_comments(
            post_id,
            include_replies=include_replies,
            max_comments=max_comments,
            max_replies_per_comment=max_replies_per_comment,
            source_url=str(post_url_or_id or ""),
            feedback_key=feedback_key,
            save=save,
            export=export,
        )
        result["input"] = str(post_url_or_id or "")
        print(
            f"[Comments] Xong yêu cầu: {len(result.get('comments') or [])} mục, "
            f"JSON={result.get('json_path') or '-'}"
        )
        return result
