"""Tkinter license modal. Network work always runs in worker threads."""

import threading

try:
    import tkinter as tk
except Exception:  # pragma: no cover - headless environments
    tk = None


class LicenseDialog:
    """Modal dialog showing plan, expiry, points and activation controls."""

    def __init__(self, parent, manager, modal=True, on_close=None):
        if tk is None:
            raise RuntimeError('tkinter is not available in this Python environment.')
        self.parent = parent
        self.manager = manager
        self.on_close = on_close
        self._closed = False
        self._busy = False
        self._poll_after_id = None

        self.window = tk.Toplevel(parent)
        self.window.title('License Activation')
        self.window.resizable(False, False)
        if parent is not None and modal:
            try:
                self.window.transient(parent)
                self.window.grab_set()
            except tk.TclError:
                pass
        self.window.protocol('WM_DELETE_WINDOW', self.close)

        self.key_var = tk.StringVar()
        self.plan_var = tk.StringVar(value='-')
        self.status_var = tk.StringVar(value='-')
        self.expires_var = tk.StringVar(value='-')
        self.points_var = tk.StringVar(value='-')
        self.next_billing_var = tk.StringVar(value='-')
        self.message_var = tk.StringVar(value='Enter a license key to activate.')

        container = tk.Frame(self.window, padx=16, pady=12)
        container.pack(fill='both', expand=True)

        info = tk.LabelFrame(container, text='Current License', padx=10, pady=8)
        info.pack(fill='x')
        rows = [
            ('Plan:', self.plan_var),
            ('Status:', self.status_var),
            ('Expires:', self.expires_var),
            ('Points:', self.points_var),
            ('Next billing:', self.next_billing_var),
        ]
        for row_index, (label, variable) in enumerate(rows):
            tk.Label(info, text=label, anchor='w').grid(
                row=row_index, column=0, sticky='w', padx=(0, 8), pady=1,
            )
            tk.Label(info, textvariable=variable, anchor='w').grid(
                row=row_index, column=1, sticky='w', pady=1,
            )

        entry_frame = tk.LabelFrame(container, text='License Key', padx=10, pady=8)
        entry_frame.pack(fill='x', pady=(10, 0))
        self.key_entry = tk.Entry(entry_frame, textvariable=self.key_var, width=52)
        self.key_entry.pack(fill='x')

        button_frame = tk.Frame(container)
        button_frame.pack(fill='x', pady=(10, 0))
        self.activate_button = tk.Button(
            button_frame, text='Activate', command=self._on_activate, width=10,
        )
        self.activate_button.pack(side='left')
        self.refresh_button = tk.Button(
            button_frame, text='Refresh', command=self._on_refresh, width=10,
        )
        self.refresh_button.pack(side='left', padx=(6, 0))
        self.deactivate_button = tk.Button(
            button_frame, text='Deactivate', command=self._on_deactivate, width=10,
        )
        self.deactivate_button.pack(side='left', padx=(6, 0))
        tk.Button(button_frame, text='Close', command=self.close, width=10).pack(side='right')

        tk.Label(
            container, textvariable=self.message_var, anchor='w', justify='left',
            wraplength=420,
        ).pack(fill='x', pady=(10, 0))

        self.refresh_labels(keep_message=True)
        self._poll_after_id = self.window.after(200, self._poll_status)

    # ------------------------------------------------------------------
    # Background work
    # ------------------------------------------------------------------
    def _safe_after(self, callback):
        if self._closed:
            return
        try:
            self.window.after(0, callback)
        except tk.TclError:
            pass

    def _run_async(self, func, success_callback=None):
        if self._busy:
            self.message_var.set('Please wait for the current request to finish.')
            return
        self._busy = True
        self._set_buttons('disabled')
        self.message_var.set('Contacting license server...')

        def worker():
            try:
                result = func()
            except Exception as exc:
                self._safe_after(lambda error=exc: self._on_async_error(error))
            else:
                self._safe_after(lambda value=result: self._on_async_success(value, success_callback))

        threading.Thread(target=worker, name='license-dialog-worker', daemon=True).start()

    def _set_buttons(self, state):
        for button in (self.activate_button, self.refresh_button, self.deactivate_button):
            try:
                button.configure(state=state)
            except tk.TclError:
                pass

    def _on_async_success(self, result, success_callback):
        self._busy = False
        self._set_buttons('normal')
        if callable(success_callback):
            try:
                success_callback(result)
            except Exception as exc:
                self.message_var.set(str(exc))
        self.refresh_labels(keep_message=True)

    def _on_async_error(self, error):
        self._busy = False
        self._set_buttons('normal')
        code = getattr(error, 'code', None)
        text = str(error) or error.__class__.__name__
        self.message_var.set('%s: %s' % (code, text) if code else text)
        self.refresh_labels(keep_message=True)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _on_activate(self):
        key = self.key_var.get().strip()
        if not key:
            self.message_var.set('Please enter a license key.')
            return

        def activated(_data):
            self.key_var.set('')
            self.message_var.set('License activated.')

        self._run_async(lambda: self.manager.activate(key), activated)

    def _on_refresh(self):
        def refreshed(ok):
            if ok:
                self.message_var.set('License refreshed.')
            else:
                status = self.manager.gate
                if getattr(self.manager, 'offline', False):
                    self.message_var.set('Offline (read-only): writes blocked until reconnected.')
                elif status.is_valid():
                    self.message_var.set('License server rejected the request.')
                else:
                    self.message_var.set('License is not active (%s).' % (status.state,))

        self._run_async(self.manager.heartbeat_once, refreshed)

    def _on_deactivate(self):
        try:
            self.manager.deactivate()
            self.key_var.set('')
            self.message_var.set('License removed from this device.')
        except Exception as exc:
            self.message_var.set(str(exc))
        self.refresh_labels(keep_message=True)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def refresh_labels(self, keep_message=True):
        if self._closed:
            return
        gate = self.manager.gate
        claims = gate.claims or {}
        valid = gate.is_valid()
        try:
            plan = getattr(self.manager, 'last_plan', None) or {}
            plan_code = plan.get('code') or claims.get('plan_code') or '-'
            plan_name = plan.get('name') or claims.get('tier') or ''
            self.plan_var.set(
                '%s (%s)' % (plan_name, plan_code) if plan_name else str(plan_code)
            )
            status_text = 'Active' if valid else gate.state
            if getattr(self.manager, 'offline', False):
                status_text += ' (offline)'
            self.status_var.set(status_text)
            license_data = getattr(self.manager, 'last_license', None) or {}
            expires = license_data.get('expires_at') or claims.get('exp')
            self.expires_var.set(str(expires) if expires else '-')
            billing = getattr(self.manager, 'last_billing', None) or {}
            points = billing.get('points_remaining')
            self.points_var.set('-' if points is None else str(points))
            self.next_billing_var.set(str(billing.get('next_billing_at') or '-'))
            if not keep_message or not self.message_var.get():
                if valid:
                    self.message_var.set('License is active.')
                elif gate.locked_reason:
                    self.message_var.set('License is not active: %s' % gate.locked_reason)
                else:
                    self.message_var.set('Enter a license key to activate.')
        except tk.TclError:
            pass

    def _apply_status_event(self, event):
        name = event.get('event')
        if name == 'active':
            self.message_var.set('License refreshed.')
        elif name == 'offline':
            self.message_var.set('Offline (read-only): writes blocked until reconnected.')
        elif name == 'locked':
            self.message_var.set('License is %s: %s' % (
                event.get('state') or 'inactive', event.get('message') or '',
            ))
        elif name == 'deactivated':
            self.message_var.set('License removed from this device.')
        elif name == 'error':
            self.message_var.set('%s: %s' % (
                event.get('code') or 'ERROR', event.get('message') or 'License error.',
            ))
        else:
            return False
        return True

    def _poll_status(self):
        if self._closed:
            return
        try:
            updated = False
            while True:
                event = self.manager.poll_status(timeout=0)
                if event is None:
                    break
                if self._apply_status_event(event):
                    updated = True
            if updated:
                self.refresh_labels(keep_message=True)
        except Exception:
            pass
        if not self._closed:
            try:
                self._poll_after_id = self.window.after(250, self._poll_status)
            except tk.TclError:
                pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._poll_after_id is not None:
            try:
                self.window.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        if callable(self.on_close):
            try:
                self.on_close()
            except Exception:
                pass


def show_license_dialog(parent, manager, modal=True, on_close=None):
    """Create and show the license dialog. Returns the dialog instance."""
    return LicenseDialog(parent, manager, modal=modal, on_close=on_close)
