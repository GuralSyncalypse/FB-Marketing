import json
import os
import threading
from queue import Empty, Queue
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import urllib.parse

import customtkinter as ctk

import bot
from services.cookie_store import CookieStore
from services.license_service import LicenseService
from services.local_server import start_local_server
from services.profile_manager import ProfileManager, load_config, save_config
from services.ui_theme import TitledFrame, apply_theme
from views.dev_screen import DevelopScreen
from views.comment_scan_screen import CommentScanScreen
from views.post_screen import PostScreen
from views.library_screen import LibraryScreen
from views.post_scan_screen import PostScanScreen
from views.reaction_scan_screen import ReactionScanScreen
from views.sms_screen import SmsScreen
from views.uid_scan_screen import UidScanScreen
from views.group_sync import GroupSyncMixin
from views.groups_window import GroupsWindow


BASE_DIR = bot.APP_DIR
GROUPS_FILE = os.path.join(BASE_DIR, "groups_saved.json")


# ================= CLASS GIAO DIỆN CHÍNH (APP) =================
class App(GroupSyncMixin, ctk.CTk):

  def __init__(self):
    super().__init__()
    apply_theme()  # Cấu hình CustomTkinter + style các widget ttk giữ lại
    self.title("H2 Tool - Công cụ Marketing Facebook")

    # Cửa sổ vừa với màn hình (kể cả màn hình 768px) và căn giữa
    win_w = 950
    win_h = min(700, self.winfo_screenheight() - 90)
    win_x = max(0, (self.winfo_screenwidth() - win_w) // 2)
    win_y = max(0, (self.winfo_screenheight() - win_h) // 2 - 20)
    self.geometry(f"{win_w}x{win_h}+{win_x}+{win_y}")

    self.protocol("WM_DELETE_WINDOW", self.__on_close)

    # --- License (khởi động heartbeat nền, không gọi mạng trên main thread) ---
    self.license = LicenseService()
    self._license_last_notice = None
    self.license.startup(self)

    # --- Biến cấu hình chung ---
    config = load_config(BASE_DIR)
    self.is_demo_mode = bool(config.get("demo_mode", False))
    self.auto_update_groups = bool(config.get("auto_update_groups", True))
    self.init_group_sync()
    self.profile_mode = config.get("profile_mode", "persistent")
    self.profile_manager = ProfileManager(BASE_DIR)
    self.empty_uid = "Chờ tín hiệu từ Extension..."
    self._closing = False
    self._group_scan_bot = None


    # --- Khởi tạo dữ liệu ---
    self.has_uid = False
    self._server_events = Queue()
    self.selected_files_s1 = []
    self.selected_files_s2 = []

    # Biến lưu trữ dữ liệu từ server
    self.uid = ""
    self.cookies = []
    self.user_agent = ""

    # Biến dùng chung
    self.groups_data = []

    # --- Xây dựng các thành phần Giao diện ---
    self.__build_menu()  # 🌟 Thêm thanh Taskbar / Menu Bar ở trên cùng
    self.__build_shared_panel()  # 1. Khu vực thông tin phía trên (Cố định chiều cao)
    self.__build_navigation_tabs()  # 2. Khu vực Notebook (Tab) chính

    # --- Khởi chạy dịch vụ ngầm ---
    self.after(100, self._process_server_events)
    self.after(300, self._poll_license_events)
    if self.license.is_configured() and not self.license.is_valid():
      self.after(250, lambda: self.license.open_dialog(self))
    start_local_server(
        port=8000,
        on_uid_received_callback=self.on_server_received
    )

  # ================= LICENSE =================
  def license_require(self, action, parent=None, silent=False):
    """Kiểm tra license/feature trước khi chạy hành động (gọi trên main thread)."""
    return self.license.require(action, parent or self, silent=silent)

  def start_licensed_task(self, action, target, args=(), on_denied=None, units=1):
    """Chạy worker trong thread sau khi server trừ điểm (`/consume`) cho action."""
    return self.license.start_task(
        action, target, args=args, on_denied=on_denied, units=units,
    )

  def _refresh_license_label(self):
    btn = getattr(self, "btn_license", None)
    if btn is None:
      return
    try:
      valid = self.license.is_valid()
      btn.configure(
          text=self.license.status_text(),
          fg_color="#2d6a4f" if valid else "#8b2e2e",
      )
    except Exception:
      pass

  def _handle_license_event(self, event):
    name = event.get("event")
    if name in ("locked", "offline"):
      key = (name, event.get("state"), event.get("code"))
      if key != self._license_last_notice:
        self._license_last_notice = key
        if name == "offline":
          messagebox.showwarning(
              "License offline (chỉ đọc)",
              "Không kết nối được license server. Chỉ được đọc dữ liệu cache; "
              "thao tác quét/ghi/xuất bị chặn cho tới khi kết nối lại.",
          )
        else:
          messagebox.showwarning(
              "License bị khóa",
              "Không thể quét/ghi/xuất/CRM lúc này: %s"
              % (event.get("state") or name),
          )
    elif name in ("active", "deactivated", "unlicensed", "inactive"):
      self._license_last_notice = None

  def _poll_license_events(self):
    if self._closing:
      return
    manager = self.license.manager
    if manager is not None:
      while True:
        event = manager.poll_status()
        if event is None:
          break
        self._handle_license_event(event)
    self._refresh_license_label()
    if not self._closing and self.winfo_exists():
      self.after(500, self._poll_license_events)


  # Hàm dùng chung
  def get_uid(self) -> str:
    """Lấy UID hiện tại từ Entry"""
    return self.ent_uid_shared.get().strip()

  def get_user_agent(self) -> str:
    """Lấy User Agent hiện tại từ Entry"""
    return self.ent_ua.get().strip()

  # ---

  @staticmethod
  def _normalize_saved_groups_data(raw_data: object) -> dict:
    """Chuẩn hóa dữ liệu groups_saved.json về dạng {uid: {"groups": [...]}}."""
    if isinstance(raw_data, dict):
      entries = [raw_data]
    elif isinstance(raw_data, list):
      entries = raw_data
    else:
      return {}

    normalized_data = {}
    for entry in entries:
      if not isinstance(entry, dict):
        continue

      for uid, payload in entry.items():
        if not isinstance(payload, dict):
          continue

        groups = payload.get("groups", [])
        normalized_data[str(uid)] = {
          "groups": groups if isinstance(groups, list) else []
        }

    return normalized_data

  def load_data(self) -> list:
    """Đọc dữ liệu của User chỉ trong 1 dòng"""
    try:
        self.screens["Quét UID"].refresh_groups_preview()
        with open(GROUPS_FILE, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
            data = self._normalize_saved_groups_data(raw_data)
            # Lấy trực tiếp groups của uid, nếu không có trả về []
            return data.get(str(self.uid), {}).get("groups", [])
    except Exception:
        return []

  def save_data(self) -> bool:
      """Lưu dữ liệu của User không cần vòng lặp"""
      if not self.uid:
          return False

      file_path = GROUPS_FILE
      data = {}

      # 1. Đọc file cũ
      if os.path.exists(file_path):
          try:
              with open(file_path, "r", encoding="utf-8") as f:
                  data = self._normalize_saved_groups_data(json.load(f))
          except Exception:
              data = {}

      data = self._normalize_saved_groups_data(data)

      # 2. Cập nhật hoặc thêm mới User trực tiếp
      data[str(self.uid)] = {"groups": self.groups_data}

      # 3. Ghi lại file
      temporary = file_path + ".tmp"
      with open(temporary, "w", encoding="utf-8") as f:
          json.dump(data, f, ensure_ascii=False, indent=4)
      os.replace(temporary, file_path)
      return True

  def __on_close(self):
    if getattr(self, "_closing", False):
      return
    self._closing = True
    self.license.shutdown()
    self._group_stop.set()
    self._group_pending_uid = ""
    if hasattr(self, "library_screen"):
      self.library_screen.library.db.close()
    print("Đang dừng tác vụ và lưu trạng thái ứng dụng...")

    # 1. Yêu cầu dừng + đóng mọi browser đang chạy. Nếu bỏ bước này,
    #    chrome.exe sẽ mồ côi và giữ profile → lần mở sau gặp DevToolsActivePort.
    for name, screen in list(getattr(self, "screens", {}).items()):
      stop_event = getattr(screen, "stop_event", None)
      if stop_event is not None:
        try:
          stop_event.set()
        except Exception:
          pass

      bot_obj = getattr(screen, "current_bot", None)
      if bot_obj is not None:
        try:
          # close() đã chờ/kill chrome và nhả profile lock bên trong.
          bot_obj.close()
        except Exception as e:
          print(f"[Close] {name}: {e}")

    # Bot của tab "Quét nhóm" không thuộc screen nào.
    group_scan_bot = getattr(self, "_group_scan_bot", None)
    if group_scan_bot is not None:
      try:
        group_scan_bot.close()
      except Exception as e:
        print(f"[Close] Quét nhóm: {e}")

    # 2. Lưu dữ liệu nhóm hiện tại của User
    try:
      self.save_data()
    except Exception as e:
      print(f"Không thể lưu trạng thái ứng dụng: {e}")

    # 3. Cho worker một nhịp ngắn để thoát vòng lặp rồi mới đóng UI
    try:
      self.after(400, self.destroy)
    except Exception:
      self.destroy()

  # ================= THANH MENU BAR (TASKBAR) =================
  def __build_menu(self):
    """Thanh menu trên cùng, dùng widget CustomTkinter để đồng bộ dark theme."""
    topbar = ctk.CTkFrame(self, corner_radius=0)
    topbar.pack(side="top", fill="x")

    self.menu_settings = ctk.CTkOptionMenu(
        topbar,
        values=["Quản lý License", "Cấu hình hệ thống", "Thoát"],
        command=self._on_settings_menu,
        width=140,
    )
    self.menu_settings.set("Cài đặt")
    self.menu_settings.pack(side="left", padx=8, pady=5)

    self.btn_license = ctk.CTkButton(
        topbar,
        text=self.license.status_text(),
        width=220,
        command=lambda: self.license.open_dialog(self),
    )
    self.btn_license.pack(side="right", padx=8, pady=5)
    self._refresh_license_label()

  def _on_settings_menu(self, choice):
    # Trả nhãn về "Cài đặt" sau mỗi lần chọn
    self.menu_settings.set("Cài đặt")
    if choice == "Quản lý License":
      self.license.open_dialog(self)
    elif choice == "Cấu hình hệ thống":
      self.open_settings_window()
    elif choice == "Thoát":
      self.__on_close()

  def open_settings_window(self):
    """Mở cửa sổ Popup Cài đặt hệ thống"""
    settings_win = ctk.CTkToplevel(self)
    settings_win.title("Cài đặt hệ thống")
    settings_win.geometry("520x570")
    settings_win.resizable(False, False)
    settings_win.grab_set()  # Khóa tương tác với màn hình chính khi popup đang mở
    ua_frame = ctk.CTkFrame(settings_win, fg_color="transparent")
    ua_frame.pack(fill="x", padx=18, pady=(10, 0))
    ctk.CTkLabel(ua_frame, text="User Agent", anchor="w").pack(fill="x")
    settings_ua = ctk.CTkEntry(ua_frame)
    settings_ua.insert(0, self.get_user_agent())
    settings_ua.pack(fill="x")

    # Tiêu đề Popup
    ctk.CTkLabel(
        settings_win, text="CẤU HÌNH CÀI ĐẶT", font=ctk.CTkFont(size=14, weight="bold")
    ).pack(pady=(20, 10))

    # Khung chứa nội dung cài đặt
    form_frame = ctk.CTkFrame(settings_win, fg_color="transparent")
    form_frame.pack(fill="both", expand=True, padx=18, pady=10)

    # Biến quản lý trạng thái Checkbox
    chk_demo_var = tk.BooleanVar(value=getattr(self, "is_demo_mode", False))

    # --- TÙY CHỌN DEMO MODE (CHECKBOX) ---
    chk_demo = ctk.CTkCheckBox(
        form_frame,
        text=" Hiện cửa sổ Chrome (Demo Mode)",
        variable=chk_demo_var,
    )
    chk_demo.pack(anchor="w", pady=(0, 12))
    auto_groups_var = tk.BooleanVar(value=self.auto_update_groups)
    ctk.CTkCheckBox(form_frame, text="Tự cập nhật nhóm khi nhận UID đã có dữ liệu",
                   variable=auto_groups_var).pack(anchor="w", pady=(0, 8))
    ctk.CTkLabel(form_frame, text="Tài khoản chưa có nhóm luôn được quét lần đầu.",
                 text_color="#aaaaaa").pack(anchor="w", pady=(0, 8))

    # --- CHẾ ĐỘ PROFILE ---
    ctk.CTkLabel(
        form_frame, text="Chế độ profile Chrome:", anchor="w"
    ).pack(anchor="w", pady=(0, 4))

    mode_var = tk.StringVar(value=getattr(self, "profile_mode", "persistent"))
    ctk.CTkRadioButton(
        form_frame,
        text="Profile bền (khuyến nghị)",
        variable=mode_var,
        value="persistent",
    ).pack(anchor="w", pady=2)
    ctk.CTkRadioButton(
        form_frame,
        text="Profile mới mỗi lần chạy (dùng để test)",
        variable=mode_var,
        value="fresh",
    ).pack(anchor="w", pady=2)

    ctk.CTkLabel(
        form_frame,
        text=(
            "Profile bền: giữ phiên đăng nhập, khởi động nhanh.\n"
            "Profile mới: tạo từ storage/cookies/<uid>.json rồi xoá sau khi xong.\n"
            "Cookie nguồn được Extension cập nhật tự động."
        ),
        justify="left",
        anchor="w",
        font=ctk.CTkFont(size=11),
    ).pack(anchor="w", pady=(4, 12))

    # Hàm xử lý khi bấm nút Lưu
    def save_settings():
        self.ent_ua.delete(0, tk.END)
        self.ent_ua.insert(0, settings_ua.get().strip())
        self.user_agent = settings_ua.get().strip()
        self.is_demo_mode = chk_demo_var.get()
        self.auto_update_groups = auto_groups_var.get()
        self.profile_mode = mode_var.get()

        try:
            save_config(
                BASE_DIR,
                profile_mode=self.profile_mode,
                demo_mode=self.is_demo_mode,
                auto_update_groups=self.auto_update_groups,
            )
        except Exception as e:
            messagebox.showerror("Lỗi", f"Không lưu được cấu hình: {e}")
            return

        status_text = "BẬT" if self.is_demo_mode else "TẮT"
        messagebox.showinfo(
            "Thông báo",
            "Đã lưu cài đặt thành công!\n"
            f"Demo Mode: {status_text}\n"
            f"Profile: {self.profile_mode}",
        )
        settings_win.destroy()

    def reset_profile():
        uid = (getattr(self, "uid", "") or "").strip()
        if not uid:
            messagebox.showwarning(
                "Thông báo", "Chưa nhận được UID từ Extension."
            )
            return

        if not messagebox.askyesno(
            "Xác nhận",
            f"Tạo lại profile Chrome cho UID {uid}?\n\n"
            "Profile cũ sẽ được đổi tên thành <uid>.bak-<thời gian> và giữ lại.\n"
            "Cookie nguồn không bị xoá.",
        ):
            return

        try:
            backup = self.profile_manager.reset(uid)
            detail = backup.name if backup else "không có profile cũ"
            messagebox.showinfo(
                "Hoàn tất", f"Đã tạo lại profile.\nBackup: {detail}"
            )
        except Exception as e:
            messagebox.showerror("Lỗi", str(e))

    # Nút điều khiển
    action_frame = ctk.CTkFrame(settings_win, fg_color="transparent")
    action_frame.pack(fill="x", padx=18, pady=(0, 18))

    ctk.CTkButton(
        action_frame, text="Tạo lại profile", command=reset_profile
    ).pack(side="left", fill="x", expand=True, padx=(0, 6))

    ctk.CTkButton(
        action_frame, text="Lưu cấu hình", command=save_settings
    ).pack(side="right", fill="x", expand=True, padx=(6, 0))

  # =========================================================================

  def __build_shared_panel(self):
    """Xây dựng khu vực cấu hình thông tin tài khoản dùng chung phía trên (Đã thu gọn)"""
    top_shared_frame = ctk.CTkFrame(self)
    top_shared_frame.pack(side="top", fill="x", padx=10, pady=5)
    body = top_shared_frame

    # Định hình layout sử dụng grid để kiểm soát khoảng cách tốt hơn thay vì pack hỗn hợp
    body.columnconfigure(1, weight=1)
    body.columnconfigure(
        3, weight=2
    )  # Cho ô User Agent rộng hơn vì UA thường rất dài

    # HÀNG 1: UID & USER AGENT
    # --- Cụm UID ---
    ctk.CTkLabel(body, text="UID:", width=40, anchor="w").grid(
        row=0, column=0, sticky="w", pady=5
    )
    self.ent_uid_shared = ctk.CTkEntry(
        body,
        font=ctk.CTkFont(family="Arial", size=13, weight="bold"),
        width=200,
    )
    self.ent_uid_shared.grid(row=0, column=1, sticky="w", pady=5, padx=(0, 20))
    self.ent_uid_shared.insert(0, self.empty_uid)
    self.ent_uid_shared.configure(state="disabled")

    # --- Cụm User Agent ---
    self.ent_ua = ctk.CTkEntry(body)

    # HÀNG 2: QUẢN LÝ GROUPS (Rút gọn thành hiển thị số lượng)
    group_status_frame = ctk.CTkFrame(body, fg_color="transparent")
    group_status_frame.grid(
        row=0, column=2, columnspan=2, sticky="e", padx=10, pady=5
    )

    # Biến lưu trữ số lượng group để cập nhật động lên giao diện
    self.lbl_group_count_var = tk.StringVar(value="Đã quét: 0 groups")
    lbl_count = ctk.CTkLabel(
        group_status_frame,
        textvariable=self.lbl_group_count_var,
        font=ctk.CTkFont(size=12, slant="italic"),
    )
    lbl_count.pack(side="left", padx=(0, 15))

    btn_show_groups = ctk.CTkButton(
        group_status_frame,
        text="Danh sách nhóm",
        width=130,
        command=self.open_groups_window,
    )
    btn_show_groups.pack(side="left")
    self.group_sync_frame = ctk.CTkFrame(self, fg_color="transparent")
    self.group_sync_status = tk.StringVar(value="")
    ctk.CTkLabel(self.group_sync_frame, textvariable=self.group_sync_status, anchor="w",
                 wraplength=700).pack(side="left", fill="x", expand=True)
    self.group_sync_progress = ctk.CTkProgressBar(self.group_sync_frame, width=100, mode="indeterminate")
    self.group_sync_progress.pack(side="left", padx=8)
    self.group_stop_button = ctk.CTkButton(self.group_sync_frame, text="Dừng", width=60, command=self.stop_group_sync)
    self.group_stop_button.pack(side="right")

  def get_selected_groups(self):
    """Trả về danh sách các object group đang được tích chọn"""
    # Sử dụng getattr để lấy dữ liệu an toàn, mặc định là [] nếu chưa có attribute
    groups = getattr(self, "groups_data", []) or []
    return [g for g in groups if g.get("checked", False)]

  def update_group_selection(self):
    """Cập nhật UI số lượng nhóm đã chọn"""
    groups = getattr(self, "groups_data", []) or []
    selected_count = len(self.get_selected_groups())  # Tái sử dụng hàm trên
    total_count = len(groups)

    self.lbl_group_count_var.set(f"Đã chọn: {selected_count}/{total_count} nhóm")

  def open_groups_window(self):
    window = getattr(self, '_groups_window', None)
    if window is not None and window.winfo_exists():
      window.lift()
      window.focus_set()
      return
    self._groups_window = GroupsWindow(self)

  def __build_navigation_tabs(self):
    """Xây dựng khu vực Notebook và nhúng các màn hình tính năng vào"""
    self.notebook = ctk.CTkTabview(self, command=self.on_tab_changed)
    self.notebook.pack(fill="both", expand=True, padx=5, pady=5)

    self.screens = {}
    self.sections = {}
    self.screen_sections = {}
    self.screen_groups = {}
    collect = self.notebook.add("Thu thập")
    library = self.notebook.add("Kho dữ liệu")
    tasks = self.notebook.add("Tác vụ")
    self.library_screen = LibraryScreen(library, self)
    for section, parent, screens in [
      ("Thu thập", collect, [
        ("Quét UID", UidScanScreen),
        ("Quét bài", PostScanScreen),
        ("Quét bình luận", CommentScanScreen),
        ("Quét reaction", ReactionScanScreen),
      ]),
      ("Tác vụ", tasks, [
        ("Đăng bài", PostScreen), ("Chia sẻ hàng loạt", DevelopScreen), ("Bắn SMS", SmsScreen),
      ]),
    ]:
      tabs = ctk.CTkTabview(parent, command=self.on_tab_changed)
      tabs.pack(fill="both", expand=True)
      self.sections[section] = tabs
      groups = {}
      for label, screen_cls in screens:
        group = None
        if group:
          if group not in groups:
            groups[group] = ctk.CTkTabview(tabs.add(group))
            groups[group].pack(fill="both", expand=True)
          self.screen_groups[label] = (group, groups[group])
          target = groups[group].add(label)
        else:
          target = tabs.add(label)
        self.screens[label] = screen_cls(target, self)
        self.screen_sections[label] = section

  def open_screen(self, label):
    section = self.screen_sections[label]
    self.notebook.set(section)
    if label in self.screen_groups:
      group, tabs = self.screen_groups[label]
      self.sections[section].set(group)
      tabs.set(label)
    else:
      self.sections[section].set(label)
    self.on_tab_changed()
    return self.screens[label]

  def open_library(self, kind="Người dùng", run=""):
    self.notebook.set("Kho dữ liệu")
    self.library_screen.kind.set(kind)
    self.library_screen.refresh()
    self.library_screen.clear()
    if run:
      prefix = {"Người dùng": "members", "Bài viết": "posts", "Bình luận": "comments", "Reaction": "reactions"}[kind]
      self.library_screen.run = f"live/{prefix}_{run}"

  def on_tab_changed(self):
    """Làm mới preview khi chuyển sang tab Quét UID / Quét bài."""
    # CTkTabview có thể gọi command ngay trong lúc khởi tạo, khi các thuộc tính
    # này chưa sẵn sàng -> bỏ qua an toàn.
    if not hasattr(self, "notebook") or not hasattr(self, "screens"):
      return

    tab_title = self.notebook.get()
    if tab_title == "Kho dữ liệu":
      self.library_screen.refresh()
      return
    if tab_title in self.sections:
      tab_title = self.sections[tab_title].get()
    if tab_title in ("Quét UID", "Quét bài"):
      screen = self.screens.get(tab_title)
      if screen is not None:
        screen.refresh_groups_preview()

  # ================= CÁC HÀM XỬ LÝ LOGIC =================
  def save_to_profile_folder(self, uid: str, cookies: list):
    """Lưu cookie vào kho nguồn storage/cookies/<uid>.json.

    Profile Chrome sẽ được seed từ đây mỗi lần mở (xem bot.start_browser).
    """
    try:
      path = CookieStore(BASE_DIR).save(uid, cookies)
      print(f"[Cookie] Đã lưu cookie nguồn: {path}")
    except ValueError:
      print(f"[Cookie] Bỏ qua UID không hợp lệ: {uid!r}")
    except Exception as e:
      print(f"[Cookie] Không ghi được cookie cho {uid}: {e}")

  def _update_ui_after_scan(self):
    self.lbl_group_count_var.set(f"Đã quét: {len(self.groups_data)} groups")
    if hasattr(self, "popup_refresh_func") and self.popup_refresh_func:
      self.popup_refresh_func()

  def on_server_received(self, data: dict):
    """Nhận dữ liệu từ HTTP server mà không thao tác Tkinter ở server thread."""
    self._server_events.put(data)

  def _process_server_events(self):
    """Xử lý dữ liệu server trên main thread của Tkinter."""
    if self._closing:
      return

    try:
      while True:
        self._apply_server_received(self._server_events.get_nowait())
    except Empty:
      pass

    if not self._closing and self.winfo_exists():
      self.after(100, self._process_server_events)

  def _apply_server_received(self, data: dict):
    uid = str(data.get("uid", "") or "").strip()
    if not uid.isdigit():
      print(f"[Server] Bỏ qua payload có UID không hợp lệ: {uid!r}")
      return

    if self.uid and self.uid != uid:
        self.save_data()
        self.group_sync_status.set("")
        self.group_sync_frame.pack_forget()
        if self._group_scan_running:
            self._group_stop.set()
    self.uid = uid
    self.cookies = data.get("cookies", []) or []
    self.user_agent = data.get("user_agent", "") or ""

    self.ent_uid_shared.configure(state="normal")
    self.ent_uid_shared.delete(0, tk.END)
    self.ent_uid_shared.insert(0, self.uid)
    self.ent_uid_shared.configure(state="disabled")

    self.ent_ua.delete(0, tk.END)
    self.ent_ua.insert(0, self.user_agent)

    # Cập nhật lại danh sách nhóm từ file JSON nếu có
    self.groups_data = self.load_data()
    self.update_group_selection()

    if self.uid:
        self.has_uid = True
        self.save_to_profile_folder(self.uid, self.cookies)

    self.screens["Quét UID"].refresh_groups_preview()
    self.screens["Quét bài"].refresh_groups_preview()
    self._refresh_groups_window()
    self.auto_refresh_groups()


if __name__ == "__main__":
  app = App()
  app.mainloop()
