from pathlib import Path
import csv
import threading
from queue import Queue, Empty
from tkinter import filedialog, messagebox, ttk, simpledialog

import customtkinter as ctk

import bot
from services.data_library import DataLibrary
from services.post_metrics import METRICS, metric_text
from views.date_picker import DatePicker
from views.filter_choice import FilterChoice


class LibraryScreen:
    def __init__(self, parent, controller):
        self.controller = controller
        self.parent = parent
        self.loading = False
        self.page = 0
        self.page_size = 200
        self.total = 0
        self.query_generation = 0
        self.selected_records = {}
        self.selection_query = None
        self.rendering = False
        self.filters_open = False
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
        for title, action in [("Bỏ lọc", self.clear), ("Làm mới", self.refresh)]:
            ctk.CTkButton(bar, text=title, width=75, fg_color="#343638", hover_color="#45484b", command=action).pack(side="left", padx=2)
        self.filter_button = ctk.CTkButton(bar, text="Bộ lọc", width=90, fg_color="#343638", hover_color="#45484b", command=self.toggle_filters)
        self.uid_filters = ctk.CTkFrame(parent)
        self.filter_entries = {}
        self.filter_fields = {}
        self.group_ids = {}
        for i, (key, title) in enumerate([("source", "Tên nhóm"),
                    ("list", "Tên danh sách"), ("since", "Thu thập từ ngày"), ("until", "Đến ngày")]):
            field = ctk.CTkFrame(self.uid_filters, fg_color="transparent")
            self.filter_fields[key] = field
            field.grid(row=1 + i // 3, column=i % 3, sticky="ew", padx=6, pady=3)
            ctk.CTkLabel(field, text=title, anchor="w").pack(fill="x")
            if key == "source":
                self.group_field = field
                self.source_filter = ctk.CTkOptionMenu(field, values=["Tất cả nhóm"],
                                                     command=lambda _: self.show())
                self.source_filter.pack(fill="x")
                self.uid_filters.columnconfigure(i % 3, weight=1)
                continue
            entry = DatePicker(field) if key in {"since", "until"} else FilterChoice(field, "Tất cả danh sách")
            entry.pack(fill="x")
            entry.bind("<Return>", lambda _: self.show())
            self.filter_entries[key] = entry
            self.uid_filters.columnconfigure(i % 3, weight=1)
        for key, title in [("origin", "Nguồn thu thập"), ("contact", "Trạng thái liên hệ"), ("reaction", "Loại cảm xúc")]:
            field = ctk.CTkFrame(self.uid_filters, fg_color="transparent")
            self.filter_fields[key] = field
            ctk.CTkLabel(field, text=title, anchor="w").pack(fill="x")
        self.origin_filter = ctk.CTkOptionMenu(self.filter_fields['origin'], values=["Mọi nguồn", "Thành viên nhóm", "Bình luận", "Reaction"], command=self.change_origin)
        self.origin_filter.pack(fill="x")
        self.contact_filter = ctk.CTkOptionMenu(self.filter_fields['contact'], values=["Mọi trạng thái", "Được liên hệ", "Không liên hệ", "Đã gửi", "Chưa gửi"])
        self.contact_filter.pack(fill="x")
        self.reaction_filter = ctk.CTkOptionMenu(self.filter_fields['reaction'], values=["Mọi reaction", "LIKE", "LOVE", "CARE", "HAHA", "WOW", "SAD", "ANGRY"])
        self.reaction_filter.pack(fill="x")
        self.filter_actions = ctk.CTkFrame(self.uid_filters, fg_color="transparent")
        ctk.CTkButton(self.filter_actions, text="Áp dụng", width=90, command=self.show).pack(side="right", padx=3)
        self.manage_lists_button = ctk.CTkButton(self.uid_filters, text="Quản lý danh sách", width=150, height=30,
            fg_color="#343638", hover_color="#45484b", border_width=1, border_color="#73797d", command=self.show_lists)
        frame = ctk.CTkFrame(parent)
        frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(frame, columns=("id", "title", "source", *METRICS),
                                  displaycolumns=("id", "title", "source"), show="headings")
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=self.table.xview)
        horizontal.pack(side="bottom", fill="x")
        self.table.configure(xscrollcommand=horizontal.set)
        scroll = ttk.Scrollbar(frame, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        self.detail_box = ctk.CTkTextbox(frame, width=310, wrap="word")
        self.actions = ctk.CTkFrame(parent)
        self.actions.pack(fill="x")
        self.status = ctk.CTkLabel(parent, text="")
        self.status.pack(anchor="w")
        self.records = []
        self.table.bind("<Double-1>", self.details)
        self.table.bind("<<TreeviewSelect>>", self.selection_changed)
        pager = ctk.CTkFrame(parent, fg_color="transparent")
        pager.pack(fill="x")
        ctk.CTkButton(pager, text="← Trước", width=90, command=lambda: self.turn_page(-1)).pack(side="left")
        ctk.CTkButton(pager, text="Sau →", width=90, command=lambda: self.turn_page(1)).pack(side="left", padx=4)
        self.action_buttons = {}
        for title, command in [("Chọn trang", self.select_page), ("Chọn tất cả kết quả", self.select_all), ("Bỏ chọn", self.clear_selection)]:
            ctk.CTkButton(pager, text=title, width=130, command=command).pack(side="left", padx=3)
        self.selection_status = ctk.CTkLabel(parent, text="Chưa chọn dữ liệu")
        self.selection_status.pack(anchor="w")

    def toggle_filters(self):
        self.filters_open = not self.filters_open
        self.update_filter_layout()

    def change_origin(self, _=None):
        self.source_filter.set("Tất cả nhóm")
        if hasattr(self, "reaction_filter"):
            self.reaction_filter.set("Mọi reaction")
        self.update_filter_layout()

    def update_filter_layout(self):
        for field in self.filter_fields.values():
            field.grid_forget()
        for column, key in enumerate(('origin', 'since', 'until', 'contact')):
            self.uid_filters.columnconfigure(column, weight=1, uniform="filters")
            self.filter_fields[key].grid(row=0, column=column, sticky="new", padx=6, pady=3)
        second = ['list']
        conditional = {'Thành viên nhóm': 'source', 'Reaction': 'reaction'}.get(self.origin_filter.get())
        if conditional:
            second.insert(0, conditional)
        for column, key in enumerate(second):
            self.filter_fields[key].grid(row=1, column=column, sticky="new", padx=6, pady=3)
        self.manage_lists_button.grid(row=1, column=len(second), sticky="sew", padx=6, pady=3)
        self.filter_actions.grid(row=1, column=3, sticky="sew", padx=3, pady=3)
        users = self.kind.get() == "Người dùng"
        self.search.configure(placeholder_text="Từ khóa bình luận, cách nhau bằng dấu phẩy (khớp một từ khóa)" if self.kind.get() == "Bình luận" else
                              "Tìm UID hoặc tên người dùng" if users else "Tìm theo ID, nội dung, tên hoặc nguồn")
        if users:
            self.filter_button.pack(side="left", padx=2)
            count = sum(bool(value) for value in self.filters().values())
            self.filter_button.configure(text=f"{'Ẩn lọc' if self.filters_open else 'Bộ lọc'}" + (f" ({count})" if count else ""))
        else:
            self.filter_button.pack_forget()
            self.detail_box.pack_forget()
        if users and self.filters_open:
            self.uid_filters.pack(fill="x", before=self.table.master)
        else:
            self.uid_filters.pack_forget()

    def filters(self):
        if self.kind.get() != "Người dùng":
            return {}
        result = {key: entry.get().strip() for key, entry in self.filter_entries.items()}
        result["source"] = self.group_ids.get(self.source_filter.get(), "") if self.origin_filter.get() == "Thành viên nhóm" else ""
        result["origin"] = {"Thành viên nhóm": "members", "Bình luận": "comments", "Reaction": "reactions"}.get(self.origin_filter.get(), "")
        result["contact"] = {"Được liên hệ": "available", "Không liên hệ": "blocked", "Đã gửi": "contacted", "Chưa gửi": "new"}.get(self.contact_filter.get(), "")
        result["reaction"] = self.reaction_filter.get() if self.origin_filter.get() == "Reaction" and self.reaction_filter.get() != "Mọi reaction" else ""
        return result

    def record_key(self, row):
        return (self.kind.get(), row[0], row[3] if self.kind.get() in {"Reaction", "Thùng rác"} else "", row[2] if self.kind.get() == "Thùng rác" else "")

    def selection_changed(self, event=None):
        if self.loading or self.rendering:
            return
        for row in self.records:
            self.selected_records.pop(self.record_key(row), None)
        for index in self.table.selection():
            row = self.records[int(index)]
            self.selected_records[self.record_key(row)] = row
        self.update_actions()
        if len(self.table.selection()) == 1 and self.kind.get() == "Người dùng":
            row = self.records[int(self.table.selection()[0])]
            self.show_uid(row[0], row[1])

    def select_page(self):
        if not self.loading:
            self.table.selection_set(self.table.get_children())
            self.selection_changed()

    def clear_selection(self):
        self.selected_records.clear()
        self.table.selection_remove(self.table.selection())
        self.update_actions()

    def select_all(self):
        if self.loading:
            return
        args = (self.kind.get(), self.search.get().strip(), self.run, self.source)
        filters = self.filters()
        self.loading = True
        self.update_actions()
        queue = Queue()
        def work():
            library = DataLibrary(self.library.root)
            try:
                queue.put((library.rows(*args, filters=filters), None))
            except Exception as error:
                queue.put(([], str(error)))
            finally:
                library.db.close()
        def poll():
            try:
                rows, error = queue.get_nowait()
            except Empty:
                self.parent.after(50, poll)
                return
            self.loading = False
            if args != (self.kind.get(), self.search.get().strip(), self.run, self.source) or filters != self.filters():
                self.show()
                return
            if error:
                messagebox.showerror("Chọn dữ liệu", error)
            else:
                self.selected_records = {self.record_key(row): row for row in rows}
                self.table.selection_set(self.table.get_children())
            self.update_actions()
        threading.Thread(target=work, daemon=True).start()
        self.parent.after(50, poll)

    def show_lists(self):
        window = ctk.CTkToplevel(self.parent)
        window.title("Danh sách người nhận")
        window.geometry("420x420")
        panel = ctk.CTkScrollableFrame(window)
        panel.pack(fill="both", expand=True, padx=10, pady=10)
        def select(name):
            self.filter_entries['list'].delete(0, "end")
            self.filter_entries['list'].insert(0, name)
            window.destroy()
            self.show()
        def delete(name):
            if not messagebox.askyesno("Xóa danh sách", f'Xóa danh sách “{name}”?\nUID trong kho và lịch sử gửi vẫn được giữ lại.', parent=window):
                return
            try:
                self.library.delete_list(name)
            except Exception as error:
                messagebox.showerror("Xóa danh sách", str(error), parent=window)
                return
            if self.filter_entries['list'].get() == name:
                self.filter_entries['list'].delete(0, "end")
            names = [row[0] for row in self.library.db.execute("SELECT name FROM recipient_lists ORDER BY name")]
            self.filter_entries['list'].update_values(names)
            render()
            self.show()

        def render():
            for child in panel.winfo_children():
                child.destroy()
            lists = self.library.db.execute("SELECT l.name,count(m.uid) FROM recipient_lists l LEFT JOIN recipient_members m USING(name) GROUP BY l.name ORDER BY l.name").fetchall()
            if not lists:
                ctk.CTkLabel(panel, text="Chưa có danh sách nào.").pack(pady=20)
            for name, count in lists:
                row = ctk.CTkFrame(panel, fg_color="transparent")
                row.pack(fill="x", pady=3)
                ctk.CTkButton(row, text=f"{name} · {count} UID", command=lambda value=name: select(value)).pack(side="left", fill="x", expand=True)
                ctk.CTkButton(row, text="Xóa", width=55, fg_color="#913b3b", hover_color="#b24a4a", command=lambda value=name: delete(value)).pack(side="right", padx=(6, 0))
        render()
        def create():
            name = simpledialog.askstring("Tạo danh sách", "Tên danh sách:", parent=window)
            if name and name.strip():
                self.library.set_list([], name)
                select(name.strip())
        ctk.CTkButton(window, text="Tạo danh sách", command=create).pack(fill="x", padx=10, pady=10)

    def show_uid(self, uid, name):
        if not self.detail_box.winfo_manager():
            self.detail_box.pack(side="right", fill="y", before=self.table)
        info = self.library.uid_detail(uid)
        status_labels = {"test": "Chạy thử", "sending": "Đang gửi / chưa có kết quả", "attempted": "Đã thao tác gửi", "confirmed": "Đã xác nhận", "failed": "Lỗi", "skipped": "Bỏ qua"}
        text = f"{name}\nUID: {uid}\n{'Không liên hệ' if info['blocked'] else 'Được liên hệ'}\n\nDanh sách: {', '.join(info['lists'])}\n\nNguồn và tương tác:\n"
        text += "\n".join(
            f"{name or 'Nhóm chưa có tên' if kind == 'members' else 'Bình luận' if kind == 'comments' else 'Reaction'}"
            f" · {stamp}{' (ước tính)' if estimated else ''}\nID nguồn: {source}\n{detail}"
            for kind, source, name, detail, stamp, estimated in info['source_events'])
        text += "\n\nLịch sử SMS:\n" + "\n".join(f"{stamp} · {campaign}\n{status_labels.get(status, status)} · {detail}" for campaign, status, detail, stamp in info['history'])
        text += "\n\nThông tin đã thu thập:\n" + "\n".join(f"{key}: {value}" for key, value in info['profile'].items())
        self.detail_box.configure(state="normal")
        self.detail_box.delete("1.0", "end")
        self.detail_box.insert("1.0", text)
        self.detail_box.configure(state="disabled")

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
        if self.loading:
            return
        self.page = max(0, min(self.page + step, max(0, (self.total - 1) // self.page_size)))
        self.show(reset_page=False)

    def update_actions(self):
        count = len(self.selected_records)
        self.selection_status.configure(text=f"Đã chọn {count} mục (giữ khi chuyển trang)")
        for label, button in self.action_buttons.items():
            enabled = count == 1 if label in {"Chia sẻ", "Xem bình luận", "Xem reaction", "Quét bình luận", "Quét reaction", "Mở kết quả"} else count > 0
            button.configure(state="normal" if enabled and not self.loading else "disabled")

    def clear(self):
        self.run = self.source = ""
        self.search.delete(0, "end")
        self.source_filter.set("Tất cả nhóm")
        for entry in self.filter_entries.values():
            entry.delete(0, "end")
        self.origin_filter.set("Mọi nguồn")
        self.contact_filter.set("Mọi trạng thái")
        self.reaction_filter.set("Mọi reaction")
        self.clear_selection()
        self.show()

    def show(self, reset_page=True):
        if self.loading:
            return
        if reset_page:
            self.page = 0
        kind = self.kind.get()
        args = (kind, self.search.get().strip(), self.run, self.source)
        filters = self.filters()
        selection_query = (args, filters)
        known_groups = [dict(group) for group in getattr(self.controller, "groups_data", [])]
        try:
            from datetime import date
            for key in ("since", "until"):
                if filters.get(key):
                    date.fromisoformat(filters[key])
            if filters.get("since") and filters.get("until") and filters["since"] > filters["until"]:
                raise ValueError
        except ValueError:
            messagebox.showerror("Khoảng ngày", "Ngày bắt đầu không được sau ngày kết thúc. Vui lòng chọn lại trên lịch.")
            return
        if self.selection_query != selection_query:
            self.selected_records.clear()
            self.selection_query = selection_query
        self.update_filter_layout()
        self.query_generation += 1
        generation = self.query_generation
        page = self.page
        self.loading = True
        self.update_actions()
        self.status.configure(text="Đang đọc dữ liệu…")
        queue = Queue()
        def query():
            library = None
            try:
                library = DataLibrary(self.library.root)
                total = library.rows(*args, count=True, filters=filters)
                actual_page = min(page, max(0, (total - 1) // self.page_size))
                rows = library.rows(*args, limit=self.page_size, offset=actual_page * self.page_size, filters=filters)
                if kind == "Người dùng":
                    library.remember_groups(known_groups)
                sources = (library.group_options(),
                           [row[0] for row in library.db.execute("SELECT name FROM recipient_lists ORDER BY name")]) if kind == "Người dùng" else []
                queue.put((total, actual_page, rows, sources, None))
            except Exception as error:
                queue.put((0, 0, [], [], str(error)))
            finally:
                if library:
                    library.db.close()
        def poll():
            try:
                total, actual_page, rows, sources, error = queue.get_nowait()
            except Empty:
                self.parent.after(50, poll)
                return
            if generation != self.query_generation:
                return
            self.loading = False
            # Filters may have changed while the worker was reading.
            if args != (self.kind.get(), self.search.get().strip(), self.run, self.source) or filters != self.filters():
                self.show()
                return
            self.total, self.page, self.records = total, actual_page, rows
            if kind == "Người dùng" and not error:
                sources, lists = sources
                self.filter_entries['list'].update_values(lists)
                selected_source = self.group_ids.get(self.source_filter.get(), "")
                names = [name for _, name, _ in sources]
                self.group_ids = {}
                for ident, name, count in sources:
                    label = name or f"Nhóm chưa có tên · {ident}"
                    if name and names.count(name) > 1:
                        label += f" · {ident}"
                    self.group_ids[f"{label} · {count:,} UID"] = ident
                self.source_filter.configure(values=["Tất cả nhóm", *self.group_ids])
                selected_label = next((label for label, ident in self.group_ids.items() if ident == selected_source), "Tất cả nhóm")
                self.source_filter.set(selected_label)
                if selected_source and selected_source not in self.group_ids.values():
                    self.show()
                    return
                if filters != self.filters():
                    self.show()
                    return
            self._render_page(kind)
            if error:
                self.status.configure(text=f"Không đọc được kho: {error}")
        threading.Thread(target=query, daemon=True).start()
        self.parent.after(50, poll)

    def _render_page(self, kind):
        self.rendering = True
        runs = kind == "Lần thu thập"
        self.table.delete(*self.table.get_children())
        headings = ("Lần thu thập", "Cập nhật", "Số bản ghi") if runs else ("ID", "Nội dung / tên", "Nguồn")
        if kind == "Thùng rác":
            headings = ("ID / tệp", "Nội dung / tên", "Loại")
        posts = kind == "Bài viết"
        self.table.configure(displaycolumns=("id", "title", "source", *METRICS) if posts else ("id", "title", "source"))
        if posts:
            headings += ("Bình luận", "Reaction", "Chia sẻ")
        counts = self.library.post_counts([row[0] for row in self.records], self.run) if posts else {}
        for column, heading in zip(self.table["columns"], headings):
            self.table.heading(column, text=heading)
            self.table.column(column, width=95 if column in METRICS else 240 if column == "title" else 160,
                              minwidth=75, stretch=column == "title")
        for index, (ident, title, _, source) in enumerate(self.records):
            display_id = ("Quét bình luận" if "comments_" in ident else "Quét reaction" if "reactions_" in ident else
                          "Quét bài viết" if "posts_" in ident else "Quét UID") if runs else ident
            values = (display_id, " ".join(title.split())[:220], source)
            if posts:
                values += tuple(metric_text(counts.get(ident, {}).get(key)) for key in METRICS)
            self.table.insert("", "end", iid=str(index), values=values)
        self.table.selection_set([str(i) for i, row in enumerate(self.records) if self.record_key(row) in self.selected_records])
        self.parent.after_idle(lambda: setattr(self, "rendering", False))
        for child in self.actions.winfo_children():
            child.destroy()
        actions = {
            "Bài viết": ["Chia sẻ", "Xem bình luận", "Xem reaction", "Quét bình luận", "Quét reaction"],
            "Người dùng": ["Dùng làm người nhận", "Thêm danh sách", "Bỏ khỏi danh sách", "Không liên hệ", "Cho phép liên hệ"],
            "Bình luận": ["Dùng làm người nhận"],
            "Reaction": ["Dùng làm người nhận"],
            "Lần thu thập": ["Mở kết quả"],
        }
        self.action_buttons = {}
        labels = actions.get(kind, []) + (["Khôi phục"] if kind == "Thùng rác" else ["Xuất", "Xóa khỏi kho"])
        if kind == "Người dùng":
            labels = ["Dùng làm người nhận", "Xuất", "Xóa khỏi kho"]
        for i, label in enumerate(labels):
            style = {} if label == "Dùng làm người nhận" else {"fg_color": "#343638", "hover_color": "#45484b"}
            button = ctk.CTkButton(self.actions, text=label, width=110, command=lambda value=label: self.act(value), **style)
            button.grid(row=i // 4, column=i % 4, sticky="ew", padx=2, pady=2)
            self.actions.columnconfigure(i % 4, weight=1)
            self.action_buttons[label] = button
        if kind == "Người dùng":
            more = ctk.CTkOptionMenu(self.actions, values=actions[kind][1:], fg_color="#343638", button_color="#343638")
            def choose_action(value):
                more.set("Thao tác khác")
                self.act(value)
            more.configure(command=choose_action)
            more.set("Thao tác khác")
            more.grid(row=0, column=3, sticky="ew", padx=2, pady=2)
            self.actions.columnconfigure(3, weight=1)
            self.action_buttons["Thao tác khác"] = more
        self.update_actions()
        filters = " · ".join(filter(None, ("Đang lọc theo lần thu thập" if self.run else "", self.source))) if not runs and kind != "Thùng rác" else ""
        self.status.configure(text=f"{self.total} kết quả · Trang {self.page + 1}/{max(1, (self.total + self.page_size - 1) // self.page_size)}   {filters}")

    def act(self, action):
        if self.loading:
            return
        selected = list(self.selected_records.values())
        if action in {"Thêm danh sách", "Bỏ khỏi danh sách", "Không liên hệ", "Cho phép liên hệ"}:
            uids = [row[0] for row in selected]
            if action in {"Thêm danh sách", "Bỏ khỏi danh sách"}:
                value = simpledialog.askstring(action, "Tên danh sách:", initialvalue=self.filter_entries['list'].get(), parent=self.parent)
                if value:
                    self.library.set_list(uids, value, remove=action == "Bỏ khỏi danh sách")
            else:
                self.library.block(uids, blocked=action == "Không liên hệ")
            self.status.configure(text=f"Đã cập nhật {len(uids)} UID")
            self.show(reset_page=False)
            return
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
            self.selected_records.clear()
            self.show()
            return
        if not selected or (action != "Dùng làm người nhận" and len(selected) != 1):
            messagebox.showinfo("Kho dữ liệu", "Chọn người nhận trong bảng." if action == "Dùng làm người nhận" else "Chọn một dòng trong bảng.")
            return
        ident, _, url, _ = selected[0]
        if action in {"Quét bình luận", "Quét reaction"} and self.kind.get() == "Bài viết":
            key = "comments" if action == "Quét bình luận" else "reactions"
            count = self.library.post_counts([ident], self.run).get(ident, {}).get(key)
            if count == 0 and not messagebox.askyesno(action,
                    f"Bài này có 0 {'bình luận' if key == 'comments' else 'reaction'} tại lần thu thập.\n"
                    "Có thể chưa có dữ liệu để quét. Bạn vẫn muốn mở chức năng quét để kiểm tra lại?"):
                return
        if action == "Dùng làm người nhận":
            screen = self.controller.open_screen("Bắn SMS")
            if screen.btn_start.cget("state") == "disabled":
                messagebox.showinfo("Người nhận", "Hãy đợi tác vụ gửi hiện tại kết thúc.")
                return
            recipients = self.library.recipients(self.kind.get(), selected, self.run)
            known = {str(user["user_id"]) for user in screen.user_list}
            added = 0
            blocked = 0
            for uid, name, link, _ in recipients:
                if self.library.contact_reason(uid):
                    blocked += 1
                    continue
                if uid not in known:
                    screen.user_list.append(dict(user_id=uid, name=name or "bạn", url=link or f"https://facebook.com/profile.php?id={uid}"))
                    screen.listbox_uids.insert("end", f"{uid} - {name}")
                    known.add(uid)
                    added += 1
            messagebox.showinfo("Người nhận", f"Đã thêm {added} người nhận · {blocked} không liên hệ · {len(recipients) - added - blocked} trùng.\n"
                                "Bình luận chưa xác định được tác giả sẽ không được thêm.")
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
        if self.loading:
            return
        index = self.table.identify_row(event.y)
        if not index:
            return
        ident, title, url, source = self.records[int(index)]
        kind = self.kind.get()
        if kind == "Người dùng":
            self.show_uid(ident, title)
            return
        if kind == "Thùng rác":
            info = f"{source}\n{ident}\n{title}\n{url}"
        elif kind == "Lần thu thập":
            info = f"Lần thu thập\nCập nhật: {title}\nSố bản ghi: {source}"
        else:
            paths = self.library.origins(kind, ident, source)
            info = f"ID: {ident}\nNguồn: {source}\n{url}\n\n{title}\n\nCó trong {len(paths)} lần thu thập"
            if kind == "Bài viết":
                counts = self.library.post_counts([ident], self.run).get(ident, {})
                info += "\n\nSố liệu tại lần thu thập:\n" + " · ".join(
                    f"{label}: {metric_text(counts.get(key))}" for key, label in
                    zip(METRICS, ("Bình luận", "Reaction", "Chia sẻ")))
        window = ctk.CTkToplevel(self.table)
        window.title("Chi tiết")
        box = ctk.CTkTextbox(window, width=600, height=400, wrap="word")
        box.pack(fill="both", expand=True)
        box.insert("1.0", info)
        box.configure(state="disabled")

    def export(self, kind, records):
        license_require = getattr(self.controller, "license_require", None)
        if license_require is not None and not license_require("export", self):
            return
        filename = filedialog.asksaveasfilename(defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx"), ("CSV", "*.csv")])
        if not filename:
            return
        from services.library_export import export_snapshot
        self.status.configure(text=f"Đang xuất {len(records)} mục…")
        queue = Queue()
        snapshot = list(records)
        def work():
            try:
                export_snapshot(self.library.root, filename, kind, snapshot)
                queue.put(None)
            except Exception as error:
                queue.put(str(error))
        def poll():
            try:
                error = queue.get_nowait()
            except Empty:
                self.parent.after(100, poll)
                return
            if error:
                messagebox.showerror("Xuất dữ liệu", error)
            else:
                self.status.configure(text=f"Đã xuất {len(snapshot)} mục · {filename}")
        license_start = getattr(self.controller, "start_licensed_task", None)
        if license_start is not None:
            license_start(
                "export",
                work,
                on_denied=lambda: queue.put("License không cho phép xuất dữ liệu lúc này."),
            )
        else:
            threading.Thread(target=work, daemon=True).start()
        self.parent.after(100, poll)
