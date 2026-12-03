"""Export a snapshot selected in the library; scanners never call this module."""
import csv
from pathlib import Path
from services.data_library import DataLibrary


UID_HEADERS = [
    "UID", "Họ tên", "Link Facebook", "Nguồn", "Danh sách", "Không liên hệ",
    "Ảnh đại diện", "Tiểu sử", "Số người theo dõi", "Đã xác minh", "Danh mục",
    "Điểm đóng góp", "ID thành viên nhóm", "Thông tin tham gia nhóm",
    "UID người thêm", "Tên người thêm", "Trạng thái kết bạn", "Trạng thái theo dõi", "Số bạn chung",
]


def normalize_uid_row(row, info):
    profile = info.get("profile") or {}
    def text(key):
        value = profile.get(key)
        return "" if value is None else str(value).strip()

    def number(key):
        value = profile.get(key)
        if value is None or value == "":
            return ""
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raw = str(value).strip()
        return int(raw) if raw.isdecimal() else raw

    verified = profile.get("is_verified")
    verified = {"true": "Có", "false": "Không", "1": "Có", "0": "Không"}.get(str(verified).lower(), "" if verified is None else str(verified))
    friendship = text("friendship_status")
    friendship = {"ARE_FRIENDS": "Đã kết bạn", "CAN_REQUEST": "Có thể gửi lời mời",
                  "CANNOT_REQUEST": "Không thể gửi lời mời", "OUTGOING_REQUEST": "Đã gửi lời mời",
                  "INCOMING_REQUEST": "Đã nhận lời mời"}.get(friendship, friendship)
    subscription = text("subscribe_status")
    subscription = {"CAN_SUBSCRIBE": "Có thể theo dõi", "IS_SUBSCRIBED": "Đang theo dõi",
                    "CANNOT_SUBSCRIBE": "Không thể theo dõi"}.get(subscription, subscription)
    return [str(row[0]), row[1] or text("name") or text("author_name") or text("user_name"),
            row[2] or text("url") or text("profile_url"), row[3],
            ", ".join(info.get("lists", [])),
            "Có" if info.get("blocked") else "Không", text("avatar"), text("bio"),
            number("follower_count"), verified, text("category"), number("contribution_score"),
            text("membership_id"), text("join_status_text"), text("added_by_id"), text("added_by_name"),
            friendship, subscription, number("mutual_friends_count")]


def export_snapshot(root, filename, kind, records):
    headers = ["ID", "Nội dung / tên", "URL", "Nguồn"]
    rows = records
    library = None
    try:
        if kind == "Người dùng":
            library = DataLibrary(root)
            headers = UID_HEADERS
            def users():
                for row in records:
                    info = library.uid_detail(row[0])
                    yield normalize_uid_row(row, info)
            rows = users()
        elif kind == "Lần thu thập":
            headers = ["Lần thu thập", "Cập nhật", "Số bản ghi"]
            rows = ((path, stamp, count) for path, stamp, _, count in records)
        if Path(filename).suffix.lower() == ".csv":
            with open(filename, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(headers)
                for row in rows:
                    writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value for value in row])
        else:
            from openpyxl import Workbook
            from openpyxl.cell import WriteOnlyCell
            book = Workbook(write_only=True)
            sheet = book.create_sheet("Dữ liệu")
            sheet.append(headers)
            for row in rows:
                cells = []
                for value in row:
                    cell = WriteOnlyCell(sheet, value=value)
                    if isinstance(value, str):
                        cell.data_type = "s"
                    cells.append(cell)
                sheet.append(cells)
            book.save(filename)
    finally:
        if library:
            library.db.close()
