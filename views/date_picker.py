"""Small calendar picker without editable date text or extra dependencies."""
import calendar
from datetime import date

import customtkinter as ctk


class DatePicker(ctk.CTkFrame):
    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color="transparent", **kwargs)
        self.value = ""
        self.popup = None
        self.button = ctk.CTkButton(self, text="Chọn ngày ▾", width=125, fg_color="#343638", hover_color="#45484b", border_width=1, border_color="#565b5e", command=self.open_calendar)
        self.button.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(self, text="×", width=24, fg_color="#343638", hover_color="#45484b", command=self.clear).pack(side="right", padx=(4, 0))

    def get(self):
        return self.value

    def delete(self, *args):
        self.clear()

    def clear(self):
        self.value = ""
        self.button.configure(text="Chọn ngày ▾")
        self.close_calendar()

    def choose(self, value):
        self.value = value.isoformat()
        self.button.configure(text=value.strftime("%d/%m/%Y"))
        self.close_calendar()

    def close_calendar(self):
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.grab_release()
            self.popup.destroy()
        self.popup = None

    def open_calendar(self):
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.lift()
            return
        selected = date.fromisoformat(self.value) if self.value else date.today()
        self.year, self.month = selected.year, selected.month
        self.popup = ctk.CTkToplevel(self)
        self.popup.title("Chọn ngày thu thập")
        self.popup.resizable(False, False)
        self.popup.transient(self.winfo_toplevel())
        self.popup.protocol("WM_DELETE_WINDOW", self.close_calendar)
        self.popup.bind("<Escape>", lambda _: self.close_calendar())
        nav = ctk.CTkFrame(self.popup, fg_color="transparent")
        nav.pack(fill="x", padx=10, pady=8)
        ctk.CTkButton(nav, text="‹", width=35, command=lambda: self.move_month(-1)).pack(side="left")
        self.title = ctk.CTkLabel(nav, width=180)
        self.title.pack(side="left", expand=True)
        ctk.CTkButton(nav, text="›", width=35, command=lambda: self.move_month(1)).pack(side="right")
        self.days = ctk.CTkFrame(self.popup, fg_color="transparent")
        self.days.pack(padx=10, pady=4)
        ctk.CTkButton(self.popup, text="Hôm nay", command=lambda: self.choose(date.today())).pack(fill="x", padx=10, pady=8)
        self.draw_month()
        self.popup.after(100, self.focus_calendar)

    def focus_calendar(self):
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.grab_set()
            self.popup.focus_set()

    def move_month(self, step):
        index = self.year * 12 + self.month - 1 + step
        year, month = index // 12, index % 12 + 1
        if 1 <= year <= 9999:
            self.year, self.month = year, month
            self.draw_month()

    def draw_month(self):
        self.title.configure(text=f"Tháng {self.month:02d} / {self.year}")
        for child in self.days.winfo_children():
            child.destroy()
        for col, label in enumerate(("T2", "T3", "T4", "T5", "T6", "T7", "CN")):
            ctk.CTkLabel(self.days, text=label, width=36).grid(row=0, column=col)
        for row, week in enumerate(calendar.monthcalendar(self.year, self.month), 1):
            for col, day in enumerate(week):
                if day:
                    value = date(self.year, self.month, day)
                    button = ctk.CTkButton(self.days, text=str(day), width=36, height=30,
                        border_width=2 if value.isoformat() == self.value else 0,
                        command=lambda chosen=value: self.choose(chosen))
                    button.grid(row=row, column=col, padx=1, pady=1)
