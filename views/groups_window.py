import tkinter as tk
from tkinter import ttk, messagebox
import customtkinter as ctk
from services.group_sync import matches_group


class GroupsWindow(ctk.CTkToplevel):
    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.title("Danh sách nhóm")
        self.geometry("760x540")
        self.minsize(620, 380)
        self.transient(controller)
        self.account = ctk.CTkLabel(self, anchor="w")
        self.account.pack(fill="x", padx=12, pady=(8, 0))
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=12, pady=6)
        self.search = tk.StringVar()
        ctk.CTkEntry(bar, textvariable=self.search, placeholder_text="Tìm tên nhóm hoặc ID (không cần dấu)").pack(side="left", fill="x", expand=True)
        self.only_selected = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(bar, text="Chỉ nhóm đã chọn", variable=self.only_selected, command=self.refresh).pack(side="left", padx=10)
        self.scan_button = ctk.CTkButton(bar, text="Cập nhật nhóm", width=120, command=controller.scan_groups)
        self.scan_button.pack(side="right")
        self.status = ctk.CTkLabel(self, textvariable=controller.group_sync_status, anchor="w", wraplength=700)
        self.status.pack(fill="x", padx=12)
        self.progress = ctk.CTkProgressBar(self, mode="indeterminate", height=4)
        frame = ctk.CTkFrame(self)
        frame.pack(fill="both", expand=True, padx=12, pady=6)
        self.tree = ttk.Treeview(frame, columns=('checked', 'name', 'id', 'state'), show='headings', selectmode='browse')
        for column, label, width in [('checked', 'Chọn', 50), ('name', 'Tên nhóm', 300), ('id', 'ID nhóm', 145), ('state', 'Cập nhật', 160)]:
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=40, stretch=column in {'name', 'state'})
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.summary = ctk.CTkLabel(self, anchor='w')
        self.summary.pack(fill='x', padx=12)
        actions = ctk.CTkFrame(self, fg_color='transparent')
        actions.pack(fill='x', padx=12, pady=(0, 10))
        ctk.CTkButton(actions, text='Chọn kết quả lọc', command=lambda: self.set_visible(True)).pack(side='left', padx=(0, 6))
        ctk.CTkButton(actions, text='Bỏ chọn kết quả lọc', command=lambda: self.set_visible(False)).pack(side='left')
        self.stop_button = ctk.CTkButton(actions, text='Dừng cập nhật', width=115, command=controller.stop_group_sync)
        self.stop_button.pack(side='left', padx=6)
        ctk.CTkButton(actions, text='Đóng', width=75, command=self.destroy).pack(side='right')
        self.search.trace_add('write', lambda *_: self.refresh())
        self.tree.bind('<ButtonRelease-1>', self.click)
        self.tree.bind('<Double-1>', self.double_click)
        self.tree.bind('<space>', lambda _: self.toggle(self.tree.focus()))
        self.refresh()

    def refresh(self):
        if not self.winfo_exists():
            return
        uid = self.controller.get_uid()
        self.account.configure(text=f"Tài khoản: {uid} · Lựa chọn được lưu tự động")
        running = self.controller._group_scan_running
        self.stop_button.configure(state='normal' if running and not self.controller._group_stop.is_set() else 'disabled')
        if running:
            self.progress.pack(fill='x', padx=12, after=self.status)
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.pack_forget()
        self.scan_button.configure(state='disabled' if running or not uid.isdigit() else 'normal', text='Đang cập nhật…' if running else 'Cập nhật nhóm')
        groups = self.controller.groups_data
        self.visible = [g for g in groups if matches_group(g, self.search.get()) and
                        (not self.only_selected.get() or g.get('checked'))]
        self.tree.delete(*self.tree.get_children())
        for group in self.visible:
            self.tree.insert('', 'end', iid=str(group['id']), values=(
                '☑' if group.get('checked') else '☐', group.get('name') or group['id'], group['id'],
                'Chưa thấy ở lần cập nhật' if group.get('stale') else 'Đã lưu'))
        selected = sum(bool(g.get('checked')) for g in groups)
        self.summary.configure(text=f"Hiển thị {len(self.visible)}/{len(groups)} nhóm · Đã chọn {selected}" + (' · Không có nhóm phù hợp' if not self.visible else ''))

    def changed(self):
        self.controller.update_group_selection()
        for name in ('Quét UID', 'Quét bài'):
            self.controller.screens[name].refresh_groups_preview()
        try:
            self.controller.save_data()
        except Exception as error:
            messagebox.showerror('Lưu lựa chọn', str(error), parent=self)
        self.refresh()

    def toggle(self, ident):
        for group in self.controller.groups_data:
            if str(group['id']) == ident:
                group['checked'] = not group.get('checked', False)
                self.changed()
                break

    def click(self, event):
        if self.tree.identify_column(event.x) == '#1':
            self.toggle(self.tree.identify_row(event.y))

    def double_click(self, event):
        if self.tree.identify_column(event.x) != '#1':
            self.toggle(self.tree.identify_row(event.y))

    def set_visible(self, checked):
        for group in self.visible:
            group['checked'] = checked
        self.changed()
