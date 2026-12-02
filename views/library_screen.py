from pathlib import Path
import csv
import threading
from queue import Queue, Empty
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk

import bot
from services.data_library import DataLibrary


class LibraryScreen:
    def __init__(self, parent, controller):
        self.controller = controller
        self.parent = parent
        self.loading = False
        self.page = 0
        self.page_size = 200
        self.library = DataLibrary(Path(bot.APP_DIR) / "data")
        self.run = self.source = ""
        bar = ctk.CTkFrame(parent)
        bar.pack(fill="x")
        self.kind = ctk.CTkOptionMenu(bar, values=["Bài viết", "Người dùng", "Bình luận", "Reaction", "Lần thu thập", "Thùng rác"],
                                      command=lambda _: self.clear())
        self.kind.pack(side="left")
        self.search = ctk.CTkEntry(bar, placeholder_text="Tìm theo ID, nội dung, tên hoặc nguồn")
        self.search.pack(side="left", expand=True, fill="x", padx=6)
        self.search.bind("<Return>", lambda _: self.show())
        for title, action in [("Tìm", self.show), ("Bỏ lọc", self.clear), ("Làm mới", self.refresh)]:
            ctk.CTkButton(bar, text=title, width=75, command=action).pack(side="left", padx=2)
        frame = ctk.CTkFrame(parent)
        frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(frame, columns=("id", "title", "source"), show="headings")
        scroll = ttk.Scrollbar(frame, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        self.actions = ctk.CTkFrame(parent)
        self.actions.pack(fill="x")
        self.status = ctk.CTkLabel(parent, text="")
        self.status.pack(anchor="w")
        self.records = []
        self.table.bind("<Double-1>", self.details)
        self.table.bind("<<TreeviewSelect>>", lambda _: self.update_actions())
        pager = ctk.CTkFrame(parent, fg_color="transparent")
        pager.pack(fill="x")
        ctk.CTkButton(pager, text="← Trước", width=90, command=lambda: self.turn_page(-1)).pack(side="left")
        ctk.CTkButton(pager, text="Sau →", width=90, command=lambda: self.turn_page(1)).pack(side="left", padx=4)
        self.action_buttons = {}

    def refresh(self):
        if self.loading:
            return
        self.loading = True
        self.status.configure(text="Đang cập nhật kho dữ liệu…")
        queue = Queue()
        def sync():
            library = None
            try:
                library = DataLibrary(self.library.root)
                queue.put(library.sync())
            except Exception as error:
                queue.put([str(error)])
            finally:
                if library:
                    library.db.close()
        def poll():
            try:
                errors = queue.get_nowait()
            except Empty:
                self.parent.after(100, poll)
                return
            self.loading = False
            self.show()
            if errors:
                messagebox.showwarning("Tệp chưa nhập được", "\n".join(errors[:8]))
        threading.Thread(target=sync, daemon=True).start()
        self.parent.after(100, poll)

    def turn_page(self, step):
        self.page = max(0, min(self.page + step, max(0, (len(self.records) - 1) // self.page_size)))
        self.show(reset_page=False)

    def update_actions(self):
        count = len(self.table.selection())
        for label, button in self.action_buttons.items():
            enabled = count > 0 if label in {"Xuất", "Xóa khỏi kho", "Khôi phục", "Dùng làm người nhận"} else count == 1
            button.configure(state="normal" if enabled and not self.loading else "disabled")

    def clear(self):
        self.run = self.source = ""
        self.search.delete(0, "end")
        self.show()

    def show(self, reset_page=True):
        if self.loading:
            return
        if reset_page:
            self.page = 0
        kind = self.kind.get()
        runs = kind == "Lần thu thập"
        self.records = self.library.rows(kind, self.search.get().strip(), self.run, self.source)
        self.table.delete(*self.table.get_children())
        headings = ("Tệp kết quả", "Cập nhật", "Số bản ghi") if runs else ("ID", "Nội dung / tên", "Nguồn")
        if kind == "Thùng rác":
            headings = ("ID / tệp", "Nội dung / tên", "Loại")
        for column, heading in zip(self.table["columns"], headings):
            self.table.heading(column, text=heading)
        start = self.page * self.page_size
        for index, (ident, title, _, source) in enumerate(self.records[start:start + self.page_size], start):
            self.table.insert("", "end", iid=str(index), values=(ident, " ".join(title.split())[:220], source))
        for child in self.actions.winfo_children():
            child.destroy()
        actions = {
            "Bài viết": ["Chia sẻ", "Xem bình luận", "Xem reaction", "Quét bình luận", "Quét reaction"],
            "Người dùng": ["Dùng làm người nhận"],
            "Lần thu thập": ["Mở kết quả"],
        }
        self.action_buttons = {}
        for i, label in enumerate(actions.get(kind, []) + (["Khôi phục"] if kind == "Thùng rác" else ["Xuất", "Xóa khỏi kho"])):
            button = ctk.CTkButton(self.actions, text=label, width=110, command=lambda value=label: self.act(value))
            button.grid(row=i // 4, column=i % 4, sticky="ew", padx=2, pady=2)
            self.actions.columnconfigure(i % 4, weight=1)
            self.action_buttons[label] = button
        self.update_actions()
        filters = " · ".join(filter(None, (self.run, self.source))) if not runs and kind != "Thùng rác" else ""
        self.status.configure(text=f"{len(self.records)} kết quả · Trang {self.page + 1}/{max(1, (len(self.records) + self.page_size - 1) // self.page_size)}   {filters}")

    def act(self, action):
        if self.loading:
            return
        selected = [self.records[int(i)] for i in self.table.selection()]
        if action in {"Xóa khỏi kho", "Khôi phục", "Xuất"}:
            if not selected:
                messagebox.showinfo("Kho dữ liệu", "Hãy chọn ít nhất một dòng.")
                return
            kind = self.kind.get()
            if action == "Xuất":
                self.export(kind, selected)
                return
            if action == "Khôi phục":
                self.library.restore(selected)
            elif messagebox.askyesno("Xóa khỏi kho", f"Chuyển {len(selected)} mục ({kind}) vào Thùng rác?"):
                self.library.move_to_trash(kind, selected)
            self.show()
            return
        if not selected or (action != "Dùng làm người nhận" and len(selected) != 1):
            messagebox.showinfo("Kho dữ liệu", "Chọn người nhận trong bảng." if action == "Dùng làm người nhận" else "Chọn một dòng trong bảng.")
            return
        ident, _, url, _ = selected[0]
        if action == "Dùng làm người nhận":
            screen = self.controller.open_screen("Bắn SMS")
            known = {str(user["user_id"]) for user in screen.user_list}
            added = 0
            for uid, name, link, _ in selected:
                if uid not in known:
                    screen.user_list.append(dict(user_id=uid, name=name or "bạn", url=link or f"https://facebook.com/profile.php?id={uid}"))
                    screen.listbox_uids.insert("end", f"{uid} - {name}")
                    known.add(uid)
                    added += 1
            messagebox.showinfo("Người nhận", f"Đã thêm {added} người nhận · Bỏ qua {len(selected) - added} mục trùng.")
            return
        if action == "Mở kết quả":
            self.run, self.source = ident, ""
            self.kind.set("Bài viết" if Path(ident).name.startswith("posts_") else
                          "Bình luận" if Path(ident).name.startswith("comments_") else
                          "Reaction" if Path(ident).name.startswith("reactions_") else "Người dùng")
        elif action.startswith("Xem"):
            self.run, self.source = "", ident
            self.kind.set("Bình luận" if action == "Xem bình luận" else "Reaction")
        elif action == "Chia sẻ":
            if not url:
                messagebox.showinfo("Kho dữ liệu", "Bài này chưa có permalink.")
                return
            screen = self.controller.open_screen("Đăng bài")
            if screen.btn_start.cget("state") == "disabled":
                messagebox.showinfo("Kho dữ liệu", "Đang có tác vụ đăng hoặc chia sẻ.")
                return
            screen.mode.set("Chia sẻ")
            screen._set_mode("Chia sẻ")
            screen.share_id.delete(0, "end")
            screen.share_id.insert(0, url)
            return
        else:
            screen = self.controller.open_screen(action)
            screen.ent_target.delete(0, "end")
            screen.ent_target.insert(0, url or ident)
            return
        self.search.delete(0, "end")
        self.show()

    def details(self, event):
        index = self.table.identify_row(event.y)
        if not index:
            return
        ident, title, url, source = self.records[int(index)]
        kind = self.kind.get()
        if kind == "Thùng rác":
            info = f"{source}\n{ident}\n{title}\n{url}"
        elif kind == "Lần thu thập":
            info = f"{ident}\nCập nhật: {title}\nSố bản ghi: {source}"
        else:
            paths = self.library.origins(kind, ident, source)
            info = f"ID: {ident}\nNguồn: {source}\n{url}\n\n{title}\n\nLần thu thập:\n" + "\n".join(paths)
        window = ctk.CTkToplevel(self.table)
        window.title("Chi tiết")
        box = ctk.CTkTextbox(window, width=600, height=400, wrap="word")
        box.pack(fill="both", expand=True)
        box.insert("1.0", info)
        box.configure(state="disabled")

    def export(self, kind, records):
        filename = filedialog.asksaveasfilename(defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx"), ("CSV", "*.csv")])
        if not filename:
            return
        headers = ("ID", "Nội dung / tên", "URL", "Nguồn")
        if kind == "Lần thu thập":
            headers = ("Tệp", "Cập nhật", "Số bản ghi")
            records = [(path, stamp, count) for path, stamp, _, count in records]
        try:
            if Path(filename).suffix.lower() == ".csv":
                with open(filename, "w", encoding="utf-8-sig", newline="") as file:
                    writer = csv.writer(file)
                    writer.writerow(headers)
                    for row in records:
                        writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v for v in row])
            else:
                from openpyxl import Workbook
                book = Workbook()
                sheet = book.active
                sheet.append(headers)
                for row in records:
                    sheet.append(row)
                    for cell in sheet[sheet.max_row]:
                        if isinstance(cell.value, str):
                            cell.data_type = "s"
                book.save(filename)
        except (OSError, ValueError) as error:
            messagebox.showerror("Xuất dữ liệu", str(error))
            return
        self.status.configure(text=f"Đã xuất {len(records)} dòng · {filename}")
