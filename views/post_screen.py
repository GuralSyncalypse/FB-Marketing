import os
import shutil
import threading
import time

import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox

import bot
from bot.graphql import parse_share_link
from services.ui_theme import (
    BG_PANEL,
    SELECT_COLOR,
    TEXT,
    TEXT_MUTED,
    TitledFrame,
    apply_theme,
    status_color,
)


class PostScreen(ctk.CTkFrame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.parent = parent
        self.controller = controller
        self.image_paths = []
        self.worker = None
        self.current_bot = None
        self.stop_event = threading.Event()

        apply_theme()
        self._build_ui()

    def _build_ui(self):
        left_frame = TitledFrame(self.parent, title=" Nội dung bài đăng ")
        left_frame.pack(side="left", fill="both", expand=True, padx=10, pady=10)

        self.mode = ctk.CTkSegmentedButton(
            left_frame.body, values=["Đăng bài", "Chia sẻ"], command=self._set_mode,
        )
        self.mode.set("Đăng bài")
        self.mode.pack(fill="x", pady=(0, 8))
        self.share_options = ctk.CTkFrame(left_frame.body)
        share_row = ctk.CTkFrame(self.share_options, fg_color="transparent")
        share_row.pack(fill="x")
        self.share_id = ctk.CTkEntry(share_row, placeholder_text="Dán link Facebook hoặc nhập ID")
        self.share_id.pack(side="left", fill="x", expand=True, padx=4)
        self.share_id.bind("<KeyRelease>", lambda _: self._describe_source())
        self.share_id.bind("<FocusOut>", lambda _: self._describe_source())
        self.share_destination = ctk.CTkOptionMenu(
            share_row, values=["Group đã chọn", "Trang cá nhân (Bạn bè)"],
        )
        self.share_destination.pack(side="left", padx=4)
        self.source_hint = ctk.CTkLabel(
            self.share_options,
            text="Dán link bài viết hoặc nhập ID Reel. App tự nhận dạng nguồn.",
            text_color=TEXT_MUTED,
            wraplength=440,
        )
        self.source_hint.pack(side="bottom", anchor="w", padx=4, pady=4)

        ctk.CTkLabel(left_frame.body, text="Nội dung bài viết:").pack(
            anchor="w", pady=(0, 4)
        )
        self.txt_content = ctk.CTkTextbox(left_frame.body, height=220, wrap="word")
        self.txt_content.pack(fill="both", expand=True, pady=(0, 10))
        self.txt_content.insert(
            "1.0",
            "Nhập nội dung bài viết tại đây..."
        )

        control_frame = TitledFrame(left_frame.body, title=" Điều khiển ")
        control_frame.pack(fill="x", pady=(0, 10))

        btn_row = ctk.CTkFrame(control_frame.body, fg_color="transparent")
        btn_row.grid(row=0, column=0, sticky="ew")
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=1)

        self.btn_select_images = ctk.CTkButton(
            btn_row,
            text="Chọn ảnh/video",
            command=self.select_images
        )
        self.btn_select_images.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.btn_start = ctk.CTkButton(
            btn_row,
            text="Đăng bài",
            command=self._start_selected_mode
        )
        self.btn_start.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.btn_stop = ctk.CTkButton(btn_row, text="Dừng", width=80,
                                    command=self.stop, state="disabled")
        self.btn_stop.grid(row=0, column=2, padx=(6, 0))

        self.lbl_status = ctk.CTkLabel(
            left_frame.body,
            text="Trạng thái: Sẵn sàng",
            text_color=status_color("blue"),
            anchor="w"
        )
        self.lbl_status.pack(anchor="w")

        right_frame = TitledFrame(self.parent, title=" Tệp đính kèm ")
        self.attachment_frame = right_frame
        right_frame.pack(side="right", fill="both", padx=10, pady=10)

        ctk.CTkLabel(
            right_frame.body,
            text="Danh sách file sẽ được gửi lên bài viết:",
            font=ctk.CTkFont(size=11, slant="italic"),
            text_color=TEXT_MUTED,
            anchor="w"
        ).pack(anchor="w", pady=(0, 6))

        self.listbox_files = tk.Listbox(
            right_frame.body,
            width=42,
            height=18,
            bg=BG_PANEL,
            fg=TEXT,
            selectbackground=SELECT_COLOR,
            selectforeground="#ffffff",
            highlightthickness=0,
            borderwidth=0,
            relief="flat",
        )
        self.listbox_files.pack(fill="both", expand=True, pady=(0, 8))

        file_btn_row = ctk.CTkFrame(right_frame.body, fg_color="transparent")
        file_btn_row.pack(fill="x")

        ctk.CTkButton(
            file_btn_row,
            text="Xóa file chọn",
            command=self.remove_selected_file
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))

        ctk.CTkButton(
            file_btn_row,
            text="Xóa tất cả",
            command=self.clear_files
        ).pack(side="left", fill="x", expand=True, padx=(4, 0))

    def _set_mode(self, mode):
        sharing = mode == "Chia sẻ"
        if sharing:
            self.share_options.pack(fill="x", pady=(0, 8), after=self.mode)
            self.attachment_frame.pack_forget()
            self.btn_select_images.grid_remove()
        else:
            self.share_options.pack_forget()
            self.attachment_frame.pack(side="right", fill="both", padx=10, pady=10)
            self.btn_select_images.grid()
        self.btn_start.configure(text=mode)

    def _describe_source(self):
        value = self.share_id.get().strip()
        if not value:
            text = "Dán link bài viết hoặc nhập ID Reel. App tự nhận dạng nguồn."
        else:
            try:
                kind = parse_share_link(value)[0] if "://" in value else "reel"
                text = {"group": "Bài trong group", "permalink": "Link bài viết",
                        "reel": "Reel · Sẽ tra ID chia sẻ", "short": "Link rút gọn · Sẽ mở để nhận dạng"}.get(kind, "Link bài viết")
            except ValueError as error:
                text = str(error)
        self.source_hint.configure(text=text)

    def _start_selected_mode(self):
        if self.mode.get() == "Chia sẻ":
            self.start_sharing()
        else:
            self.start_posting()

    def stop(self):
        self.stop_event.set()
        self.btn_stop.configure(state="disabled")
        self.lbl_status.configure(text="Đang dừng sau thao tác hiện tại…")

    def _begin(self):
        self.stop_event.clear()
        self.btn_stop.configure(state="normal")
        self.lbl_status.configure(text="Đang khởi tạo Chrome…")

    def start_sharing(self):
        license_require = getattr(self.controller, "license_require", None)
        if license_require is not None and not license_require("share", self):
            return
        uid = self.controller.ent_uid_shared.get().strip()
        post_id = self.share_id.get().strip()
        personal = self.share_destination.get() == "Trang cá nhân (Bạn bè)"
        content = self.txt_content.get("1.0", tk.END).strip()
        if content == "Nhập nội dung bài viết tại đây...":
            content = ""
        if not uid or uid == self.controller.empty_uid:
            messagebox.showerror("Lỗi", "Vui lòng nhập UID trước khi chia sẻ.")
            return
        if not post_id:
            messagebox.showerror("Lỗi", "Vui lòng nhập ID nguồn.")
            return
        if "://" in post_id:
            try:
                source_kind, post_id = parse_share_link(post_id)
            except ValueError as error:
                messagebox.showerror("Link Facebook", str(error))
                return
        else:
            source_kind = "reel"
        destinations = {None: "Trang cá nhân"} if personal else {
            str(group["id"]).strip(): group.get("name") or str(group["id"])
            for group in getattr(self.controller, "groups_data", [])
            if group.get("checked") and str(group.get("id") or "").strip()
        }
        if not destinations:
            messagebox.showerror("Lỗi", "Vui lòng chọn ít nhất một group.")
            return
        self.mode.configure(state="disabled")
        self.btn_start.configure(state="disabled", text="Đang chia sẻ...")
        self._begin()
        license_start = getattr(self.controller, "start_licensed_task", None)
        if license_start is not None:
            license_start(
                "share",
                self.run_sharing,
                args=(uid, post_id, content, destinations, self.controller.get_user_agent(),
                      self.controller.is_demo_mode, source_kind),
                on_denied=self._finish_sharing,
            )
        else:
            threading.Thread(
                target=self.run_sharing,
                args=(uid, post_id, content, destinations, self.controller.get_user_agent(),
                      self.controller.is_demo_mode, source_kind),
                daemon=True,
            ).start()

    def run_sharing(self, uid, post_id, content, destinations, user_agent, demo,
                    source_kind):
        driver = None
        results = []
        try:
            driver = bot.FacebookBot(
                demo, capture_network=source_kind in {"short", "permalink", "reel"},
                stop_event=self.stop_event,
            )
            self.current_bot = driver
            if not driver.start_browser(uid, user_agent=user_agent):
                message = driver.get_start_error_message()
                self.after(0, lambda msg=message: messagebox.showerror("Lỗi", msg))
                return
            if self.stop_event.is_set():
                return
            lookup_start = time.monotonic()
            redirected = source_kind == "short"
            if redirected:
                self.after(0, lambda: self.lbl_status.configure(
                    text="Đang mở link rút gọn...", text_color=status_color("orange"),
                ))
                source_kind, post_id = driver.resolve_short_share_link(post_id)
            source = "Group" if source_kind == "group" else "Page"
            if source_kind in {"permalink", "reel"}:
                self.after(0, lambda: self.lbl_status.configure(
                    text="Đang tra ID Share...", text_color=status_color("orange"),
                ))
                if source_kind == "permalink":
                    post_id = driver.resolve_permalink_share_id(post_id, already_open=redirected)
                else:
                    post_id = driver.resolve_reel_share_id(post_id, already_open=redirected)
                print(f"[Share] resolved share_id={post_id}")
            print(f"[Share] Tra nguồn {source_kind}: {time.monotonic() - lookup_start:.2f}s")
            for index, (group_id, name) in enumerate(destinations.items(), 1):
                if self.stop_event.is_set():
                    break
                progress = f"Đang chia sẻ {index}/{len(destinations)} - {name}"
                self.after(0, lambda msg=progress: self.lbl_status.configure(
                    text=msg, text_color=status_color("orange"),
                ))
                send_start = time.monotonic()
                try:
                    status, url = driver.share_story_graphql(uid, source, post_id, content, group_id)
                except Exception as error:
                    print(
                        f"[Share] post={post_id} target={group_id or 'personal'}: "
                        f"{type(error).__name__}"
                    )
                    status, url = "Chưa xác nhận", None
                print(f"[Share] {name}: {status} ({time.monotonic() - send_start:.2f}s)")
                results.append(f"{name}: {status}" + (f"\n{url}" if url else ""))
            summary = ("Đã dừng" if self.stop_event.is_set() else "Hoàn tất") + f" · Đã xử lý {len(results)}/{len(destinations)}\n\n" + "\n\n".join(results)
            self.after(0, lambda text=summary.split("\n")[0]: self.lbl_status.configure(text=text))
            self.after(0, lambda: messagebox.showinfo("Kết quả chia sẻ", summary))
        except Exception as error:
            self.after(0, lambda msg=str(error): messagebox.showerror("Lỗi chia sẻ", msg))
            self.after(0, lambda: self.lbl_status.configure(text="Chia sẻ gặp lỗi · Xem thông báo chi tiết"))
        finally:
            try:
                if driver:
                    driver.close()
            finally:
                self.current_bot = None
                self.after(0, self._finish_sharing)

    def _finish_sharing(self):
        self.mode.configure(state="normal")
        self.btn_start.configure(state="normal", text="Chia sẻ")
        self.btn_stop.configure(state="disabled")
        if self.stop_event.is_set():
            self.lbl_status.configure(text="Đã dừng", text_color=status_color("blue"))

    def select_images(self):
        file_paths = filedialog.askopenfilenames(
            title="Chọn ảnh/video để đăng",
            filetypes=[
                ("Media files", "*.png *.jpg *.jpeg *.gif *.bmp *.webp *.mp4 *.mov *.avi *.mkv *.flv *.wmv"),
                ("All files", "*.*"),
            ],
        )

        if not file_paths:
            return

        for path in file_paths:
            if path not in self.image_paths:
                self.image_paths.append(path)

        self.refresh_file_list()

    def refresh_file_list(self):
        self.listbox_files.delete(0, tk.END)
        for path in self.image_paths:
            self.listbox_files.insert(tk.END, os.path.basename(path))

    def remove_selected_file(self):
        selection = list(self.listbox_files.curselection())
        if not selection:
            return

        for index in reversed(selection):
            if 0 <= index < len(self.image_paths):
                del self.image_paths[index]

        self.refresh_file_list()

    def clear_files(self):
        self.image_paths.clear()
        self.refresh_file_list()

    def start_posting(self):
        license_require = getattr(self.controller, "license_require", None)
        if license_require is not None and not license_require("post", self):
            return
        uid = self.controller.ent_uid_shared.get().strip()
        content = self.txt_content.get("1.0", tk.END).strip()
        selected_groups = [
            g for g in getattr(self.controller, "groups_data", [])
            if g.get("checked") and g.get("id")
        ]

        if not uid or uid == self.controller.empty_uid:
            messagebox.showerror("Lỗi", "Vui lòng nhập hoặc chờ UID từ Extension trước khi đăng bài.")
            return

        if not content:
            messagebox.showerror("Lỗi", "Vui lòng nhập nội dung bài viết.")
            return

        if not selected_groups:
            messagebox.showerror("Lỗi", "Vui lòng chọn ít nhất 1 group trong danh sách Groups trước khi đăng bài.")
            return

        self.mode.configure(state="disabled")
        self.btn_start.configure(state="disabled", text="Đang đăng...")
        self._begin()
        self.btn_select_images.configure(state="disabled")
        self.lbl_status.configure(text="Trạng thái: Đang khởi chạy...", text_color=status_color("orange"))

        def reset_after_license_denied():
            self.mode.configure(state="normal")
            self.btn_start.configure(state="normal", text="Đăng bài")
            self.btn_select_images.configure(state="normal")
            self.btn_stop.configure(state="disabled")

        license_start = getattr(self.controller, "start_licensed_task", None)
        if license_start is not None:
            license_start(
                "post",
                self.run_posting,
                args=(uid, content, list(self.image_paths), selected_groups),
                on_denied=reset_after_license_denied,
            )
        else:
            thread = threading.Thread(
                target=self.run_posting,
                args=(uid, content, list(self.image_paths), selected_groups),
                daemon=True,
            )
            thread.start()

    def run_posting(self, uid, content, image_paths, selected_groups):
        driver = None
        try:
            self.after(0, lambda: self.lbl_status.configure(
                text="Trạng thái: Đang đăng nhập...",
                text_color=status_color("orange")
            ))

            driver = bot.FacebookBot(self.controller.is_demo_mode,
                                     browser_mode="analysis", stop_event=self.stop_event)
            self.current_bot = driver
            driver.user_agent = self.controller.user_agent

            success = driver.start_browser(uid, user_agent=self.controller.get_user_agent())
            if not success:
                error_message = driver.get_start_error_message()
                self.after(0, lambda msg=error_message: messagebox.showerror("Lỗi", msg))
                return

            total_groups = len(selected_groups)
            success_count = 0
            fail_count = 0

            media_dir = os.path.join(bot.APP_DIR, "bot_media_tmp")
            os.makedirs(media_dir, exist_ok=True)

            prepared_paths = []
            for src_path in image_paths:
                if not src_path or not os.path.exists(src_path):
                    continue
                dst_path = os.path.join(media_dir, os.path.basename(src_path))
                shutil.copy2(src_path, dst_path)
                prepared_paths.append(dst_path)

            for index, group in enumerate(selected_groups, start=1):
                if self.stop_event.is_set():
                    break
                group_id = group.get("id", "").strip()
                if not group_id:
                    fail_count += 1
                    continue
                group_name = group.get("name", "").strip() or group_id or f"Group {index}"

                self.after(0, lambda i=index, t=total_groups, name=group_name: self.lbl_status.configure(
                    text=f"Trạng thái: Đang đăng {i}/{t} - {name}",
                    text_color=status_color("green")
                ))

                try:
                    driver.create_post(group_id, content, prepared_paths)
                    success_count += 1
                except Exception as group_error:
                    fail_count += 1
                    print(f"[PostScreen] Failed posting to {group_name}: {group_error}")

            summary = f"{'Đã dừng' if self.stop_event.is_set() else 'Hoàn thành'}. Thành công: {success_count}, Thất bại: {fail_count}, Chưa xử lý: {total_groups - success_count - fail_count}"
            self.after(0, lambda: messagebox.showinfo("Kết quả", summary))
            self.after(0, lambda: self.lbl_status.configure(
                text=summary,
                text_color=status_color("navy")
            ))
        except Exception as e:
            self.after(0, lambda msg=str(e): messagebox.showerror("Lỗi", f"Không thể đăng bài: {msg}"))
            self.after(0, lambda: self.lbl_status.configure(
                text="Trạng thái: Có lỗi xảy ra",
                text_color=status_color("red")
            ))
        finally:
            if driver:
                try:
                    driver.close()
                except Exception:
                    pass
            self.current_bot = None
            self.after(0, lambda: self.mode.configure(state="normal"))
            self.after(0, lambda: self.btn_start.configure(state="normal", text="Đăng bài"))
            self.after(0, lambda: self.btn_select_images.configure(state="normal"))
            self.after(0, lambda: self.btn_stop.configure(state="disabled"))
