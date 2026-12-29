import csv
import os
import random
import threading
import time

import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import bot
from services.gemini_writer import GeminiRewriter
from services.data_library import DataLibrary
from services.message_templates import render_message
from services.ui_theme import (
	BG_PANEL,
	INFO_COLOR,
	SELECT_COLOR,
	TEXT,
	TEXT_MUTED,
	TitledFrame,
	apply_theme,
)


class SmsScreen(ctk.CTkFrame):

	def __init__(self, parent, controller):
		super().__init__(parent)
		self.parent = parent
		self.controller = controller
		self.user_list = []
		self.current_bot = None
		self.stop_event = threading.Event()
		apply_theme()
		self._build_ui()

	def _build_ui(self):
		# Cấu hình grid tổng cho self.parent để phân chia 2 cột Left - Right
		self.parent.columnconfigure(0, weight=3)  # Cột cấu hình chiếm nhiều không gian hơn
		self.parent.columnconfigure(1, weight=2)  # Cột danh sách UID
		self.parent.rowconfigure(0, weight=1)

		# ================= CỘT BÊN TRÁI: CẤU HÌNH =================
		left_container = ctk.CTkFrame(self.parent, fg_color="transparent")
		left_container.grid(row=0, column=0, sticky="nsew", padx=(10, 5), pady=10)
		left_container.rowconfigure(0, weight=1)
		left_container.columnconfigure(0, weight=1)

		# CTkScrollableFrame thay cho Canvas + Scrollbar + LabelFrame thủ công
		config_scroll = ctk.CTkScrollableFrame(
			left_container,
			label_text=" Cấu hình ",
			label_anchor="w",
			label_fg_color=BG_PANEL,
			fg_color=BG_PANEL,
			corner_radius=10,
		)
		config_scroll.grid(row=0, column=0, sticky="nsew")

		# --- 1. CẤU HÌNH AI REWRITER ---
		ai_frame = TitledFrame(config_scroll, title=" Cấu hình AI ")
		ai_frame.pack(fill="x", pady=(0, 8))
		ai_body = ai_frame.body
		ai_body.columnconfigure(1, weight=1)

		# Checkbox bật/tắt AI
		self.var_use_ai = tk.BooleanVar(value=True)
		chk_ai = ctk.CTkCheckBox(
			ai_body,
			text="Viết lại bằng AI",
			variable=self.var_use_ai,
		)
		chk_ai.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))

		# API Key
		ctk.CTkLabel(ai_body, text="API Key:").grid(
			row=1, column=0, sticky="w", padx=(0, 5), pady=3
		)
		self.ent_api_key = ctk.CTkEntry(ai_body, show="*")
		self.ent_api_key.grid(row=1, column=1, sticky="ew", padx=(0, 5), pady=3)

		self.btn_check_key = ctk.CTkButton(
			ai_body, text="Kiểm tra", width=80, command=self.check_api_key
		)
		self.btn_check_key.grid(row=1, column=2, sticky="e", pady=3)

		# Model AI
		ctk.CTkLabel(ai_body, text="Model AI:").grid(
			row=2, column=0, sticky="w", padx=(0, 5), pady=3
		)
		self.cbo_model = ctk.CTkComboBox(
			ai_body,
			values=[
				"gemini-3.5-flash-lite",
				"gemini-1.5-flash",
				"gemini-3.5-flash",
			],
			state="readonly",
		)
		self.cbo_model.set("gemini-3.5-flash-lite")
		self.cbo_model.grid(
			row=2, column=1, columnspan=2, sticky="ew", pady=3
		)

		# Custom Prompt
		ctk.CTkLabel(ai_body, text="Custom Prompt:").grid(
			row=3, column=0, sticky="w", padx=(0, 5), pady=3
		)
		self.ent_custom_prompt = ctk.CTkEntry(ai_body)
		self.ent_custom_prompt.grid(
			row=3, column=1, columnspan=2, sticky="ew", pady=3
		)

		# Ghi chú AI
		ctk.CTkLabel(ai_body, text="Ghi chú AI:").grid(
			row=4, column=0, sticky="w", padx=(0, 5), pady=3
		)
		self.ent_ai_note = ctk.CTkEntry(ai_body)
		self.ent_ai_note.grid(
			row=4, column=1, columnspan=2, sticky="ew", pady=3
		)

		# --- 2. NỘI DUNG MẪU ---
		content_frame = TitledFrame(config_scroll, title=" Nội dung mẫu ")
		content_frame.pack(fill="x", pady=(0, 8))

		self.txt_content = ctk.CTkTextbox(
			content_frame.body,
			height=100,
			wrap="word",
			font=ctk.CTkFont(family="Segoe UI", size=12),
		)
		self.txt_content.pack(fill="x", pady=(0, 4))
		template_bar = ctk.CTkFrame(content_frame.body, fg_color="transparent")
		template_bar.pack(fill="x", pady=4)
		self.template_choice = ctk.CTkOptionMenu(template_bar, values=["Chọn mẫu"], command=self.load_template)
		self.template_choice.pack(side="left", fill="x", expand=True)
		ctk.CTkButton(template_bar, text="Lưu mẫu", width=75, command=self.save_template).pack(side="left", padx=3)
		ctk.CTkButton(template_bar, text="Xóa mẫu", width=75, command=self.delete_template).pack(side="left")
		ctk.CTkButton(content_frame.body, text="Xem trước với người nhận đầu tiên", command=self.preview_message).pack(fill="x", pady=4)
		self.refresh_templates()

		ctk.CTkLabel(
			content_frame.body,
			text="Dùng {ten} cho tên khách, {uid} cho UID. AI giữ nguyên các biến này.",
			font=ctk.CTkFont(size=11, slant="italic"),
			text_color=INFO_COLOR,
			anchor="w",
		).pack(anchor="w")

		# --- 3. ĐÍNH KÈM HÌNH ẢNH ---
		img_frame = TitledFrame(config_scroll, title=" Đính kèm hình ảnh ")
		img_frame.pack(fill="x", pady=(0, 8))
		img_body = img_frame.body
		img_body.columnconfigure(0, weight=1)

		self.ent_image_path = ctk.CTkEntry(img_body)
		self.ent_image_path.grid(row=0, column=0, sticky="ew", padx=(0, 5))

		btn_browse_img = ctk.CTkButton(
			img_body, text="Chọn ảnh", width=80, command=self.browse_image
		)
		btn_browse_img.grid(row=0, column=1, padx=(0, 3))

		btn_clear_img = ctk.CTkButton(
			img_body, text="Xóa", width=60, command=self.clear_image
		)
		btn_clear_img.grid(row=0, column=2)

		# --- 4. CẤU HÌNH DELAY (CHỐNG SPAM) ---
		delay_frame = TitledFrame(config_scroll, title=" Cấu hình Delay (Giãn cách) ")
		delay_frame.pack(fill="x", pady=(0, 8))
		delay_body = delay_frame.body

		# Chờ giữa 2 tin
		ctk.CTkLabel(delay_body, text="Chờ giữa 2 tin:").grid(
			row=0, column=0, sticky="w", pady=2
		)
		self.ent_delay_min = ctk.CTkEntry(delay_body, width=70, justify="center")
		self.ent_delay_min.insert(0, "30")
		self.ent_delay_min.grid(row=0, column=1, padx=4, pady=2)

		ctk.CTkLabel(delay_body, text="đến").grid(row=0, column=2, pady=2)
		self.ent_delay_max = ctk.CTkEntry(delay_body, width=70, justify="center")
		self.ent_delay_max.insert(0, "60")
		self.ent_delay_max.grid(row=0, column=3, padx=4, pady=2)

		ctk.CTkLabel(delay_body, text="giây").grid(
			row=0, column=4, sticky="w", pady=2
		)

		# Giả lập gõ phím
		ctk.CTkLabel(delay_body, text="Giả lập gõ phím:").grid(
			row=1, column=0, sticky="w", pady=2
		)
		self.ent_typing_min = ctk.CTkEntry(delay_body, width=70, justify="center")
		self.ent_typing_min.insert(0, "3")
		self.ent_typing_min.grid(row=1, column=1, padx=4, pady=2)

		ctk.CTkLabel(delay_body, text="đến").grid(row=1, column=2, pady=2)
		self.ent_typing_max = ctk.CTkEntry(delay_body, width=70, justify="center")
		self.ent_typing_max.insert(0, "5")
		self.ent_typing_max.grid(row=1, column=3, padx=4, pady=2)

		ctk.CTkLabel(delay_body, text="giây").grid(
			row=1, column=4, sticky="w", pady=2
		)

		# --- 5. TIẾN TRÌNH & NÚT CHẠY (cố định ở đáy cột) ---
		footer_frame = ctk.CTkFrame(left_container, fg_color="transparent")
		footer_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(8, 0))

		self.progress = ctk.CTkProgressBar(footer_frame, mode="determinate")
		self.progress.set(0)
		self.progress.pack(fill="x", pady=(0, 8))
		self.ent_campaign = ctk.CTkEntry(footer_frame, placeholder_text="Tên chiến dịch (dùng lại tên để tránh gửi trùng)")
		self.ent_campaign.insert(0, "SMS-" + time.strftime("%Y%m%d-%H%M%S"))
		self.ent_campaign.pack(fill="x", pady=4)

		self.btn_start = ctk.CTkButton(
			footer_frame, text="Chạy tiến trình", command=self.start_screen_2
		)
		self.btn_start.pack(fill="x", ipady=4)
		self.btn_stop = ctk.CTkButton(footer_frame, text="Dừng", state="disabled", command=self.stop)
		self.btn_stop.pack(fill="x", pady=4)
		self.lbl_status = ctk.CTkLabel(footer_frame, text="Sẵn sàng")
		self.lbl_status.pack(anchor="w")
		ctk.CTkButton(footer_frame, text="Kết quả / Thử lại mục lỗi", command=self.show_results).pack(fill="x", pady=4)

		# ================= CỘT BÊN PHẢI: DANH SÁCH UIDS =================
		right_frame = TitledFrame(
			self.parent, title=" Danh sách UIDs "
		)
		right_frame.grid(row=0, column=1, sticky="nsew", padx=(5, 10), pady=10)

		ctk.CTkLabel(
			right_frame.body,
			text="(Phím Delete hoặc Double Click để xóa dòng)",
			font=ctk.CTkFont(size=11, slant="italic"),
			text_color=TEXT_MUTED,
			anchor="w",
		).pack(anchor="w", pady=(0, 4))

		# Bọc Listbox + Scrollbar vào Frame để cuộn mượt mà
		list_container = ctk.CTkFrame(right_frame.body, fg_color="transparent")
		list_container.pack(fill="both", expand=True, pady=(0, 8))

		# Giữ tk.Listbox (CustomTkinter không có widget tương đương), style theo theme
		self.listbox_uids = tk.Listbox(
			list_container,
			selectmode="extended",
			font=("Consolas", 10),
			bg=BG_PANEL,
			fg=TEXT,
			selectbackground=SELECT_COLOR,
			selectforeground="#ffffff",
			highlightthickness=0,
			borderwidth=0,
			relief="flat",
		)
		scrollbar = ctk.CTkScrollbar(
			list_container, orientation="vertical", command=self.listbox_uids.yview
		)
		self.listbox_uids.configure(yscrollcommand=scrollbar.set)

		self.listbox_uids.pack(side="left", fill="both", expand=True)
		scrollbar.pack(side="right", fill="y")

		self.listbox_uids.bind("<Delete>", self.delete_selected_uid)
		self.listbox_uids.bind("<Double-1>", self.delete_selected_uid)

		# ---- NÚT ĐIỀU KHIỂN DANH SÁCH ----
		btn_frame = ctk.CTkFrame(right_frame.body, fg_color="transparent")
		btn_frame.pack(fill="x")

		btn_import_txt = ctk.CTkButton(
			btn_frame,
			text="Thêm vào list (.csv/.txt)",
			command=self.import_uids,
		)
		btn_import_txt.pack(side="left", fill="x", expand=True, padx=(0, 3))

		btn_clear_all = ctk.CTkButton(
			btn_frame, text="Clear All", command=self.clear_all_uids
		)
		btn_clear_all.pack(side="right", fill="x", expand=True, padx=(3, 0))

	# ================= LOGIC HÀM PHỤ TRỢ =================
	def refresh_templates(self):
		library = DataLibrary(os.path.join(bot.APP_DIR, "data"))
		try:
			self.saved_templates = dict(library.templates())
		finally:
			library.db.close()
		self.template_choice.configure(values=list(self.saved_templates) or ["Chọn mẫu"])
		self.template_choice.set("Chọn mẫu")

	def load_template(self, name):
		if name in self.saved_templates:
			self.txt_content.delete("1.0", tk.END)
			self.txt_content.insert("1.0", self.saved_templates[name])

	def save_template(self):
		content = self.txt_content.get("1.0", tk.END).strip()
		if not content:
			messagebox.showinfo("Mẫu tin", "Hãy nhập nội dung mẫu.")
			return
		name = simpledialog.askstring("Lưu mẫu", "Tên mẫu:", parent=self.parent)
		if not name or not name.strip():
			return
		if name.strip() in self.saved_templates and not messagebox.askyesno("Lưu mẫu", "Ghi đè mẫu đã có?"):
			return
		library = DataLibrary(os.path.join(bot.APP_DIR, "data"))
		try:
			library.save_template(name, content)
		finally:
			library.db.close()
		self.refresh_templates()
		self.template_choice.set(name.strip())

	def delete_template(self):
		name = self.template_choice.get()
		if name not in self.saved_templates or not messagebox.askyesno("Xóa mẫu", f"Xóa mẫu {name}?"):
			return
		library = DataLibrary(os.path.join(bot.APP_DIR, "data"))
		try:
			library.delete_template(name)
		finally:
			library.db.close()
		self.refresh_templates()

	def preview_message(self):
		if not self.user_list:
			messagebox.showinfo("Xem trước", "Hãy chọn người nhận trước.")
			return
		content = render_message(self.txt_content.get("1.0", tk.END).strip(), self.user_list[0])
		messagebox.showinfo("Xem trước (trước khi AI viết lại)", content or "Chỉ gửi ảnh")

	def show_results(self):
		campaign = self.ent_campaign.get().strip()
		library = DataLibrary(os.path.join(bot.APP_DIR, "data"))
		try:
			rows = library.campaign_results(campaign)
		finally:
			library.db.close()
		window = ctk.CTkToplevel(self.parent)
		window.title(f"Kết quả · {campaign}")
		window.geometry("850x450")
		labels = {"confirmed": "Đã xác nhận gửi", "attempted": "Đã thao tác gửi (chưa xác nhận)",
			"failed": "Lỗi", "skipped": "Bỏ qua", "sending": "Đang gửi / chưa rõ kết quả", "test": "Chạy thử"}
		table = ttk.Treeview(window, columns=("uid", "status", "detail", "account", "time"), show="headings")
		for col, title in zip(table["columns"], ["UID", "Kết quả", "Chi tiết", "Tài khoản", "Thời gian"]):
			table.heading(col, text=title)
			table.column(col, width=155)
		for uid, status, detail, account, stamp in rows:
			table.insert("", "end", values=(uid, labels.get(status, status), detail, account, stamp))
		scroll = ttk.Scrollbar(window, orient="vertical", command=table.yview)
		scroll.pack(side="right", fill="y")
		table.configure(yscrollcommand=scroll.set)
		table.pack(fill="both", expand=True)
		ctk.CTkLabel(window, text="Kết quả mới nhất mỗi người nhận. Không thử lại mục đã thao tác gửi hoặc chưa rõ kết quả.").pack()
		def retry():
			if self.btn_start.cget("state") == "disabled":
				messagebox.showinfo("Thử lại", "Hãy đợi tác vụ hiện tại kết thúc.")
				return
			library = DataLibrary(os.path.join(bot.APP_DIR, "data"))
			try:
				recipients = library.retry_recipients(campaign)
			finally:
				library.db.close()
			if not recipients:
				messagebox.showinfo("Thử lại", "Không có mục lỗi đủ điều kiện để thử lại.")
				return
			self.user_list = recipients
			self.listbox_uids.delete(0, tk.END)
			for recipient in recipients:
				self.listbox_uids.insert(tk.END, f"{recipient['user_id']} - {recipient['name']}")
			self.ent_campaign.delete(0, tk.END)
			self.ent_campaign.insert(0, campaign)
			window.destroy()
			self.lbl_status.configure(text=f"Đã nạp {len(recipients)} mục lỗi. Kiểm tra nội dung rồi bấm chạy.")
		ctk.CTkButton(window, text="Nạp lại riêng mục lỗi", command=retry).pack(pady=8)

	def browse_image(self):
		"""Mở hộp thoại chọn NHIỀU hình ảnh cùng lúc."""
		file_paths = filedialog.askopenfilenames(
			title="Chọn một hoặc nhiều hình ảnh đính kèm",
			filetypes=[
				("Image Files", "*.png *.jpg *.jpeg *.gif *.bmp"),
				("All Files", "*.*"),
			],
		)
		if file_paths:
			# Nối các đường dẫn lại với nhau bằng dấu semicolon ";"
			joined_paths = ";".join(file_paths)
			self.ent_image_path.delete(0, tk.END)
			self.ent_image_path.insert(0, joined_paths)

	def clear_image(self):
		"""Xóa toàn bộ đường dẫn ảnh đã chọn."""
		self.ent_image_path.delete(0, tk.END)


	def check_api_key(self):
		key = self.ent_api_key.get().strip()
		if not key:
			messagebox.showwarning("Cảnh báo", "Vui lòng nhập API Key!")
			return

		if not GeminiRewriter:
			messagebox.showerror(
				"Lỗi", "Không tìm thấy module gemini_rewriter.py!"
			)
			return

		try:
			test_rewriter = GeminiRewriter(
				api_key=key, model_name=self.cbo_model.get()
			)
			res = test_rewriter.generate_variant("Test kết nối")
			if res:
				messagebox.showinfo(
					"Thành công", "API Key hợp lệ và hoạt động tốt!"
				)
			else:
				messagebox.showerror("Lỗi", "API Key không trả về kết quả.")
		except Exception as e:
			messagebox.showerror("Lỗi API Key", f"Chi tiết lỗi: {e}")

	def import_uids(self):
		file_path = filedialog.askopenfilename(
			title="Chọn file UIDs",
			filetypes=[("CSV Files", "*.csv"), ("Text Files", "*.txt")],
		)
		if not file_path:
			return

		try:
			with open(file_path, mode="r", encoding="utf-8-sig") as f:
				if file_path.endswith(".csv"):
					reader = csv.DictReader(f)
					for row in reader:
						u_id = row.get("user_id", "").strip()
						u_name = row.get("name", "").strip()
						u_url = row.get("url", "").strip()

						if u_id:
							# 1. Lưu dict đầy đủ thông tin
							user_data = {
								"user_id": u_id,
								"name": u_name if u_name else "bạn",
								"url": (
									u_url
									if u_url
									else f"https://facebook.com/profile.php?id={u_id}"
								),
							}
							self.user_list.append(user_data)

							# 2. Hiển thị dạng "UID - Tên" lên Listbox giao diện
							display_str = (
								f"{u_id} - {u_name}" if u_name else u_id
							)
							self.listbox_uids.insert("end", display_str)

				else:  # Đọc file .txt chỉ có UID
					for line in f:
						u_id = line.strip()
						if u_id:
							self.user_list.append({
								"user_id": u_id,
								"name": "bạn",
								"url": (
									f"https://facebook.com/profile.php?id={u_id}"
								),
							})
							self.listbox_uids.insert("end", u_id)

			messagebox.showinfo(
				"Thành công", f"Đã nạp {len(self.user_list)} người dùng!"
			)
		except Exception as e:
			messagebox.showerror("Lỗi", f"Không đọc được file: {e}")

	def delete_selected_uid(self, event=None):
		selected_indices = self.listbox_uids.curselection()
		if not selected_indices:
			return
		for idx in reversed(selected_indices):
			self.listbox_uids.delete(idx)
			if idx < len(self.user_list):
				del self.user_list[idx]

	def clear_all_uids(self):
		self.listbox_uids.delete(0, "end")
		self.user_list.clear()

	def start_screen_2(self):
		license_require = getattr(self.controller, "license_require", None)
		if license_require is not None and not license_require("sms", self):
			return
		# Lấy dữ liệu từ giao diện tại luồng chính trước khi truyền vào Thread
		content = self.txt_content.get("1.0", tk.END).strip()
		uid = self.controller.ent_uid_shared.get().strip()

		if uid == self.controller.empty_uid:
			messagebox.showerror("Lỗi", "Không có tài khoản để chạy!")
			return

		if not self.user_list:
			messagebox.showerror("Lỗi", "Không danh sách uids!")
			return

		if not content and not self.ent_image_path.get().strip():
			messagebox.showerror("Lỗi", "Hãy nhập nội dung hoặc chọn ảnh.")
			return

		# daemon=True để khi tắt app tkinter thì tiến trình Selenium này cũng tự tắt theo
		try:
			delay_min = float(self.ent_delay_min.get().strip())
			delay_max = float(self.ent_delay_max.get().strip())
			typing_min = float(self.ent_typing_min.get().strip())
			typing_max = float(self.ent_typing_max.get().strip())
			if min(delay_min, delay_max, typing_min, typing_max) < 0:
				raise ValueError
			if delay_min > delay_max or typing_min > typing_max:
				raise ValueError
		except ValueError:
			messagebox.showerror("Lỗi", "Delay phải là số không âm và giá trị đầu không được lớn hơn giá trị cuối.")
			return

		settings = {
			"campaign": self.ent_campaign.get().strip(),
			"use_ai": self.var_use_ai.get(),
			"ai_note": self.ent_ai_note.get().strip(),
			"api_key": self.ent_api_key.get().strip(),
			"custom_prompt": self.ent_custom_prompt.get().strip() or None,
			"model_name": self.cbo_model.get(),
			"image_paths": self.ent_image_path.get().strip(),
			"delay_min": delay_min,
			"delay_max": delay_max,
			"typing_min": typing_min,
			"typing_max": typing_max,
			"user_agent": self.controller.get_user_agent(),
		}
		users = list(self.user_list)
		if not settings["campaign"]:
			messagebox.showerror("Chiến dịch", "Hãy nhập tên chiến dịch để lưu lịch sử và chống gửi trùng.")
			return
		users = list({str(u["user_id"]): u for u in users}.values())
		self.stop_event.clear()
		self.btn_stop.configure(state="normal")
		self.lbl_status.configure(text="Đang khởi tạo Chrome…")
		self.btn_start.configure(state="disabled", text="Đang chạy...")
		self.progress.set(0)

		def reset_after_license_denied():
			self.btn_start.configure(state="normal", text="Chạy Tiến Trình")
			self.btn_stop.configure(state="disabled")

		license_start = getattr(self.controller, "start_licensed_task", None)
		if license_start is not None:
			license_start(
				"sms",
				self.run_selenium_process_s2,
				args=(uid, content, users, settings),
				on_denied=reset_after_license_denied,
			)
		else:
			selenium_thread = threading.Thread(
				target=self.run_selenium_process_s2,
				args=(uid, content, users, settings),
				daemon=True,
			)
			selenium_thread.start()

	def stop(self):
		self.stop_event.set()
		self.btn_stop.configure(state="disabled")
		self.lbl_status.configure(text="Đang dừng sau thao tác hiện tại…")

	def run_selenium_process_s2(self, user, content, users, settings):
		print(
			f"\n[Selenium Màn 2] Đang khởi chạy tiến trình ngầm cho UID:"
			f" {user}..."
		)

		obj = None
		library = None
		try:
			from services.data_library import DataLibrary
			library = DataLibrary(os.path.join(bot.APP_DIR, "data"))
			eligible = []
			for recipient in users:
				uid = str(recipient["user_id"])
				reason = library.contact_reason(uid, settings["campaign"])
				if reason:
					library.sms_record(uid, settings["campaign"], user, "skipped", reason)
				else:
					eligible.append(recipient)
			preview = f"{len(users)} đã chọn · {len(eligible)} đủ điều kiện · {len(users) - len(eligible)} bị loại"
			self.after(0, lambda text=preview: self.lbl_status.configure(text=text))
			users = eligible
			if not users:
				self.after(0, lambda text=preview: messagebox.showinfo("Người nhận", text))
				return
			# Chat needs image previews; scan mode blocks image loading in Chrome.
			obj = bot.FacebookBot(
				self.controller.is_demo_mode, browser_mode="analysis", stop_event=self.stop_event
			)
			self.current_bot = obj
			obj.user_agent = settings["user_agent"]
			success = obj.start_browser(
				user, user_agent=settings["user_agent"]
			)
			if not success:
				error_message = obj.get_start_error_message()
				self.after(
					0, lambda msg=error_message: messagebox.showerror("Lỗi", msg)
				)
				return

			# 1. Lấy thông số cấu hình AI từ giao diện
			use_ai = settings["use_ai"]
			ai_note = settings["ai_note"]
			api_key = settings["api_key"]
			custom_prompt = settings["custom_prompt"]

			# Khởi tạo AI Rewriter nếu bật AI
			rewriter = None
			if use_ai and api_key and GeminiRewriter:
				rewriter = GeminiRewriter(
					api_key=api_key, model_name=settings["model_name"],custom_instruction=custom_prompt
				)

			success_count = 0
			total_users = len(users)

			raw_image_str = settings["image_paths"]
			image_paths = (
				[p.strip() for p in raw_image_str.split(";") if p.strip()]
				if raw_image_str
				else []
			)

			# Lọc chỉ lấy các file thực sự tồn tại trên ổ đĩa
			missing = [p for p in image_paths if not os.path.isfile(p)]
			if missing:
				raise ValueError("Không tìm thấy ảnh: " + "; ".join(missing))
			valid_image_paths = image_paths

			# 2. Vòng lặp gửi tin nhắn
			for idx, user_data in enumerate(users):
				if self.stop_event.is_set():
					break
				# Trích xuất UID (xử lý cả trường hợp user_data là dict hoặc string)
				target_uid = (
					user_data.get("user_id", "")
					if isinstance(user_data, dict)
					else str(user_data)
				)

				if not target_uid:
					continue
				reason = library.contact_reason(target_uid, settings["campaign"])
				if reason:
					library.sms_record(target_uid, settings["campaign"], user, "skipped", reason)
					continue

				# Mặc định sử dụng nội dung gốc
				msg_to_send = content

				# Nếu bật AI -> Viết lại biến thể mới
				if use_ai and rewriter:
					ai_variant = rewriter.generate_variant(content, extra_note=ai_note)
					if ai_variant and all(ai_variant.count(token) == content.count(token) for token in ("{ten}", "{uid}")):
						msg_to_send = ai_variant  # Gán kết quả AI trả về

				msg_to_send = render_message(msg_to_send, user_data)
				# Gửi tin nhắn qua Selenium
				if self.stop_event.is_set():
					break
				self.after(0, lambda i=idx + 1: self.lbl_status.configure(text=f"Đang gửi {i}/{total_users}"))
				history_id, reason = library.claim_sms(target_uid, settings["campaign"], user)
				if history_id is None:
					library.sms_record(target_uid, settings["campaign"], user, "skipped", reason)
					continue
				obj.last_message_status = "sending"
				obj.last_message_error = ""
				try:
					success = obj.send_message_via_uid(
						target_uid,
						msg_to_send,
						image_paths=valid_image_paths,
						typing_delay_range=(settings["typing_min"], settings["typing_max"]),
					)
				except Exception as exc:
					success = False
					obj.last_message_error = str(exc)
				status = getattr(obj, "last_message_status", "sending")
				library.sms_finish(history_id, status, getattr(obj, "last_message_error", ""))
				if success and status in {"attempted", "confirmed"}:
					success_count += 1

				# Cập nhật thanh Progressbar trên giao diện (CTkProgressBar dùng thang 0..1)
				progress_val = int(((idx + 1) / total_users) * 100)
				self.after(0, lambda v=progress_val: self.progress.set(v / 100))

				if idx < total_users - 1:
					self.stop_event.wait(random.uniform(settings["delay_min"], settings["delay_max"]))

			# 3. Thông báo kết quả sau khi hoàn thành
			results = library.campaign_results(settings["campaign"])
			counts = {status: sum(row[1] == status for row in results) for status in
				("confirmed", "attempted", "failed", "skipped", "sending", "test")}
			summary = (f"{'Đã dừng' if self.stop_event.is_set() else 'Hoàn thành'}\n"
				f"Kết quả mới nhất trong chiến dịch:\nĐã xác nhận: {counts['confirmed']} · Đã thao tác gửi: {counts['attempted']}\n"
				f"Lỗi: {counts['failed']} · Bỏ qua: {counts['skipped']} · Chưa rõ: {counts['sending']} · Chạy thử: {counts['test']}\n"
				"Bấm Kết quả / Thử lại mục lỗi để xem chi tiết.")
			self.after(
				0,
				lambda text=summary: messagebox.showinfo(
					"Thông báo",
					text,
				),
			)

		except Exception as e:
			self.after(
				0,
				lambda msg=str(e): messagebox.showerror(
					"Lỗi Tiến Trình", f"Có lỗi xảy ra: {msg}"
				),
			)
		finally:
			if library:
				library.db.close()
			if obj:
				try:
					obj.close()
				except Exception:
					pass
			self.current_bot = None
			self.after(0, lambda: self.btn_stop.configure(state="disabled"))
			self.after(0, lambda: self.lbl_status.configure(text="Đã dừng" if self.stop_event.is_set() else "Đã kết thúc"))
			self.after(
				0,
				lambda: self.btn_start.configure(
					state="normal", text="Chạy Tiến Trình"
				),
			)
