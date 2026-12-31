import threading
import unittest
from unittest import mock

from license_sdk import (
    FeatureDenied,
    LicenseApiError,
    LicenseInactive,
    OfflineReadOnly,
)
from services import license_service as ls


class FakeGate:
    def __init__(self, valid=True, deny=None, offline=False):
        self.valid = valid
        self.deny = deny
        self.offline = offline
        self.required = []
        self.claims = {"plan_code": "30-standard", "tier": "standard"}

    def require(self, feature):
        self.required.append(feature)
        if self.deny is not None:
            raise self.deny
        if self.offline:
            raise OfflineReadOnly("offline_read_only")
        return True

    def is_valid(self):
        return self.valid

    @property
    def writes_blocked(self):
        return (not self.valid) or self.offline

    @property
    def state(self):
        return "active" if self.valid else "inactive"


class FakeManager:
    def __init__(self, gate=None, billing=None, plan=None, offline=False,
                 consume_error=None):
        self.gate = gate or FakeGate()
        self.stopped = False
        self.consume_error = consume_error
        self.consumes = []
        self.last_billing = billing if billing is not None else {
            "points_remaining": 8,
            "next_billing_at": "2026-12-31T04:00:00Z",
        }
        self.last_plan = plan if plan is not None else {
            "code": "30-standard", "name": "30 Days Standard", "tier": "standard",
        }
        self.offline = offline

    def consume(self, action_code="default", units=1, idempotency_key=None):
        self.consumes.append((action_code, units, idempotency_key))
        if self.consume_error is not None:
            raise self.consume_error
        return {"ok": True}

    def stop(self):
        self.stopped = True


class LicenseServiceConfigTests(unittest.TestCase):
    def test_unconfigured_blocks_require(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        self.assertFalse(service.is_configured())
        self.assertFalse(service.require("scan_uid", silent=True))
        self.assertIn("chưa cấu hình", service.status_text())

    def _configured_service(self):
        return ls.LicenseService({
            **ls.DEFAULT_CONFIG,
            "base_url": "https://odoo.example.com",
            "api_secret": "a",
            "token_secret": "b",
        })

    def test_status_text_uses_plan_and_billing_snapshot(self):
        service = self._configured_service()
        service.manager = FakeManager()
        self.assertIn("30 Days Standard", service.status_text())
        self.assertIn("Điểm: 8", service.status_text())

        service.manager = FakeManager(billing={"points_remaining": 0})
        self.assertIn("Điểm: 0", service.status_text())

        service.manager = FakeManager(billing={})
        self.assertIn("Điểm: -", service.status_text())

        service.manager = FakeManager(offline=True)
        self.assertIn("Offline", service.status_text())

    def test_billing_info_snapshot(self):
        service = self._configured_service()
        service.manager = FakeManager(billing={
            "points_remaining": 7,
            "next_billing_at": "next",
            "billing_tz": "Asia/Ho_Chi_Minh",
        })
        info = service.billing_info()
        self.assertEqual(info["points_remaining"], 7)
        self.assertEqual(info["next_billing_at"], "next")
        self.assertEqual(info["billing_tz"], "Asia/Ho_Chi_Minh")

    def test_action_feature_mapping(self):
        service = self._configured_service()
        gate = FakeGate()
        service.manager = FakeManager(gate)
        self.assertTrue(service.require("scan_uid", silent=True))
        self.assertTrue(service.require("sms", silent=True))
        self.assertTrue(service.require("export", silent=True))
        self.assertEqual(gate.required, ["fb_scrape", "fb_scrape", "advanced_export"])

    def test_feature_denied_and_inactive(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        service.manager = FakeManager(FakeGate(deny=FeatureDenied("advanced_export")))
        with mock.patch.object(service, "_show_info") as info:
            self.assertFalse(service.require("sms", parent=object()))
        info.assert_called_once()

        service.manager = FakeManager(FakeGate(deny=LicenseInactive("expired")))
        with mock.patch.object(service, "open_dialog") as dialog:
            self.assertFalse(service.require("scan_uid", parent=object()))
        dialog.assert_called_once()

    def test_offline_blocks_write_and_warns(self):
        service = self._configured_service()
        service.manager = FakeManager(FakeGate(offline=True))
        with mock.patch.object(service, "_show_warning") as warning:
            self.assertFalse(service.require("scan_uid", parent=object()))
        warning.assert_called_once()
        # silent mode (UI tự động) không hiện popup.
        self.assertFalse(service.require("scan_uid", silent=True))

    def test_start_task_blocked_when_offline_read_only(self):
        service = self._configured_service()
        service.manager = FakeManager(FakeGate(offline=True))
        called = []
        done = threading.Event()
        with mock.patch.object(service, "_schedule", side_effect=lambda cb: cb() if cb else None):
            service.start_task(
                "scan_uid", lambda: called.append("ran"),
                on_denied=lambda: (called.append("denied"), done.set()),
            )
            self.assertTrue(done.wait(2))
        self.assertEqual(called, ["denied"])

    def test_start_task_consumes_then_runs_worker(self):
        service = self._configured_service()
        gate = FakeGate()
        manager = FakeManager(gate)
        service.manager = manager
        called = []
        done = threading.Event()
        thread = service.start_task(
            "scan_uid", lambda value: (called.append(value), done.set()), args=(5,),
        )
        self.assertIsNotNone(thread)
        self.assertTrue(done.wait(2))
        self.assertEqual(called, [5])
        self.assertEqual(len(manager.consumes), 1)
        action_code, units, key = manager.consumes[0]
        self.assertEqual((action_code, units), ("fb_scan_uid", 1))
        self.assertTrue(key)

    def test_start_task_passes_units_and_bulk_codes(self):
        service = self._configured_service()
        manager = FakeManager()
        service.manager = manager
        done = threading.Event()
        service.start_task(
            "bulk_share", lambda: done.set(), units=3,
        )
        self.assertTrue(done.wait(2))
        action_code, units, key = manager.consumes[0]
        self.assertEqual((action_code, units), ("fb_bulk_share", 3))
        self.assertTrue(key)

    def test_start_task_insufficient_points_blocks_and_warns(self):
        service = self._configured_service()
        error = LicenseApiError("not enough", code="INSUFFICIENT_POINTS", status=403)
        manager = FakeManager(consume_error=error)
        service.manager = manager
        called = []
        done = threading.Event()
        with mock.patch.object(
            service, "_schedule", side_effect=lambda cb: cb() if cb else None,
        ), mock.patch.object(service, "_show_warning") as warning:
            service.start_task(
                "export", lambda: called.append("ran"),
                on_denied=lambda: (called.append("denied"), done.set()),
            )
            self.assertTrue(done.wait(2))
        self.assertEqual(called, ["denied"])
        warning.assert_called_once()
        self.assertEqual(manager.consumes[-1][0], "data_export")

    def test_start_task_calls_on_denied_when_invalid(self):
        service = self._configured_service()
        service.manager = FakeManager(FakeGate(valid=False))
        called = []
        done = threading.Event()
        with mock.patch.object(service, "_schedule", side_effect=lambda cb: cb() if cb else None):
            service.start_task(
                "scan_uid", lambda: called.append("ran"),
                on_denied=lambda: (called.append("denied"), done.set()),
            )
            self.assertTrue(done.wait(2))
        self.assertEqual(called, ["denied"])

    def test_start_task_calls_on_denied_when_unconfigured(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        called = []
        done = threading.Event()
        with mock.patch.object(service, "_schedule", side_effect=lambda cb: cb() if cb else None):
            service.start_task(
                "scan_uid", lambda: called.append("ran"),
                on_denied=lambda: (called.append("denied"), done.set()),
            )
            self.assertTrue(done.wait(2))
        self.assertEqual(called, ["denied"])


if __name__ == "__main__":
    unittest.main()
