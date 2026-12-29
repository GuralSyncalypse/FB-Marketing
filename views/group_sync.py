import threading
import time
from queue import Queue, Empty

import bot
from services.group_sync import merge_groups, should_auto_refresh


class GroupSyncMixin:
    def init_group_sync(self):
        self._group_events = Queue()
        self._group_scan_running = False
        self._group_scan_uid = ""
        self._group_pending_uid = ""
        self._group_stop = threading.Event()
        self._group_auto_attempts = {}

    def auto_refresh_groups(self):
        recent = time.monotonic() - self._group_auto_attempts.get(self.uid, float('-inf')) < 300
        if should_auto_refresh(self.groups_data, self.auto_update_groups, recent):
            self.scan_groups(automatic=True)

    def scan_groups(self, automatic=False):
        uid = self.get_uid()
        if not uid.isdigit() or self._closing:
            return
        if self._group_scan_running:
            if uid != self._group_scan_uid:
                self._group_stop.set()
                self._group_pending_uid = uid
            return
        license_require = getattr(self, "license_require", None)
        if license_require is not None and not license_require(
            "scan_groups", self, silent=automatic
        ):
            return
        self._group_scan_running = True
        self._group_scan_uid = uid
        self._group_stop = threading.Event()
        self._group_auto_attempts[uid] = time.monotonic()
        self.group_sync_frame.pack(fill="x", padx=10, pady=(0, 4), before=self.notebook)
        self.group_sync_status.set("Đang chờ lượt Chrome để cập nhật nhóm…")
        self.group_sync_progress.pack(side="left", padx=8)
        self.group_stop_button.pack(side="right")
        self.group_sync_progress.start()
        self.group_stop_button.configure(state="normal")
        self._refresh_groups_window()
        license_start = getattr(self, "start_licensed_task", None)
        if license_start is not None:
            license_start(
                "scan_groups",
                self.run_scan_groups,
                args=(uid, self.get_user_agent(), False if automatic else self.is_demo_mode, self._group_stop),
                on_denied=self._abort_group_scan_for_license,
            )
        else:
            threading.Thread(target=self.run_scan_groups,
                args=(uid, self.get_user_agent(), False if automatic else self.is_demo_mode, self._group_stop), daemon=True).start()
        self.after(100, self._poll_group_sync)

    def _abort_group_scan_for_license(self):
        self._group_scan_running = False
        try:
            self.group_sync_progress.stop()
            self.group_sync_progress.pack_forget()
            self.group_stop_button.pack_forget()
            self.group_sync_frame.pack_forget()
            self.group_sync_status.set("")
        except Exception:
            pass

    def stop_group_sync(self):
        self._group_pending_uid = ""
        self._group_stop.set()
        self.group_sync_status.set("Đang dừng cập nhật nhóm…")
        self.group_stop_button.configure(state="disabled")
        self._refresh_groups_window()

    def run_scan_groups(self, uid, user_agent, visualize, stop):
        worker = None
        results, error = None, None
        try:
            if stop.is_set():
                return
            worker = bot.FacebookBot(visualize=visualize, stop_event=stop)
            worker.command_timeout_seconds = 20
            worker.navigation_timeout_seconds = 15
            self._group_scan_bot = worker
            worker.group_progress = lambda text: self._group_events.put(("progress", uid, text))
            if not worker.start_browser(uid, user_agent=user_agent):
                raise RuntimeError(worker.get_start_error_message())
            if stop.is_set():
                return
            worker.group_progress("Đang tải danh sách nhóm…")
            results = worker.scrape_joined_groups()
        except Exception as exc:
            error = str(exc)
        finally:
            try:
                if worker:
                    self._group_events.put(("closing", uid, "Đang đóng Chrome và giải phóng phiên nhóm…"))
                    worker.close()
            except Exception as exc:
                error = error or str(exc)
            self._group_scan_bot = None
            self._group_events.put(("done", uid, (results, error, stop.is_set())))

    def _refresh_groups_window(self):
        window = getattr(self, '_groups_window', None)
        if window is not None and window.winfo_exists():
            window.refresh()

    def _poll_group_sync(self):
        if self._closing:
            return
        try:
            while True:
                kind, uid, payload = self._group_events.get_nowait()
                if kind == 'closing':
                    if uid == self.uid:
                        self.group_sync_status.set(payload)
                    continue
                if kind == 'progress':
                    if uid == self.uid and not self._group_stop.is_set():
                        self.group_sync_status.set(payload)
                    continue
                self._group_scan_running = False
                self.group_sync_progress.stop()
                self.group_sync_progress.set(0)
                self.group_sync_progress.pack_forget()
                self.group_stop_button.pack_forget()
                self.group_stop_button.configure(state="disabled")
                if uid == self.uid:
                    results, error, stopped = payload
                    if stopped:
                        message = "Đã dừng cập nhật · Giữ danh sách nhóm hiện có"
                    elif error:
                        message = f"Cập nhật nhóm chưa thành công: {error} · Có thể thử lại trong Danh sách nhóm"
                    elif not results:
                        message = "Không tìm thấy nhóm mới · Giữ danh sách hiện có"
                    else:
                        self.groups_data = merge_groups(self.groups_data, results)
                        try:
                            self.save_data()
                            from services.data_library import DataLibrary
                            from pathlib import Path
                            library = DataLibrary(Path(bot.APP_DIR) / 'data')
                            try:
                                library.remember_groups(self.groups_data)
                            finally:
                                library.db.close()
                            message = f"Đã cập nhật {len(results)} nhóm · {time.strftime('%H:%M')}"
                        except Exception as exc:
                            message = f"Đã quét nhóm nhưng chưa lưu được: {exc}"
                        self.update_group_selection()
                        for name in ('Quét UID', 'Quét bài'):
                            self.screens[name].refresh_groups_preview()
                    self.group_sync_status.set(message)
                else:
                    self.group_sync_frame.pack_forget()
                self._refresh_groups_window()
                pending = self._group_pending_uid
                self._group_pending_uid = ""
                if pending == self.uid:
                    self.auto_refresh_groups()
                    if self._group_scan_running:
                        return
        except Empty:
            pass
        if self._group_scan_running:
            self.after(100, self._poll_group_sync)
