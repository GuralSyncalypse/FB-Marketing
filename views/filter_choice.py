import customtkinter as ctk


class FilterChoice(ctk.CTkOptionMenu):
    """Dropdown with the same value interface as other library filters."""
    def __init__(self, parent, empty_label):
        self.empty_label = empty_label
        super().__init__(parent, values=[empty_label], width=140)

    def get(self):
        value = super().get()
        return "" if value == self.empty_label else value

    def delete(self, *args):
        self.set(self.empty_label)

    def insert(self, index, value):
        self.set(value or self.empty_label)

    def update_values(self, values):
        selected = self.get()
        self.configure(values=[self.empty_label, *values])
        self.set(selected if selected in values else self.empty_label)
