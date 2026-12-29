import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services import license_service as ls
from license_sdk import FeatureDenied, LicenseInactive, NetworkError


class FakeGate:
    def __init__(self, valid=True, deny=None):
        self.valid = valid
        self.deny = deny
        self.required = []
        self.claims = {"plan_code": "standard", "plan_name": "Standard", "quota_remaining": 10}

    def require(self, feature):
        self.required.append(feature)
        if self.deny is not None:
            raise self.deny
        return True

    def is_valid(self):
        return self.valid

    @property
    def quota_remaining(self):
        return 10

    @property
    def state(self):
        return "active" if self.valid else "inactive"


class FakeManager:
    def __init__(self, gate=None, consume_error=None):
        self.gate = gate or FakeGate()
        self.consume_error = consume_error
        self.consumes = []
        self.stopped = False

    def consume(self, units=1, action_code="default", idempotency_key=None):
        if self.consume_error is not None:
            raise self.consume_error
        self.consumes.append((units, action_code, idempotency_key))
        return {"ok": True}

    def stop(self):
        self.stopped = True


class LicenseServiceConfigTests(unittest.TestCase):
    def test_unconfigured_blocks_require(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        self.assertFalse(service.is_configured())
        self.assertFalse(service.require("scan_uid", silent=True))
        self.assertIn("chưa cấu hình", service.status_text())

    def test_action_feature_mapping(self):
        service = ls.LicenseService({
            **ls.DEFAULT_CONFIG,
            "base_url": "https://odoo.example.com",
            "api_secret": "a",
            "token_secret": "b",
        })
        gate = FakeGate()
        service.manager = FakeManager(gate)
        self.assertTrue(service.require("scan_uid", silent=True))
        self.assertTrue(service.require("sms", silent=True))
        self.assertTrue(service.require("export", silent=True))
        self.assertEqual(gate.required, ["fb_scrape", "crm_push", "advanced_export"])

    def test_feature_denied_and_inactive(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        service.manager = FakeManager(FakeGate(deny=FeatureDenied("crm_push")))
        with mock.patch.object(service, "_show_info") as info:
            self.assertFalse(service.require("sms", parent=object()))
        info.assert_called_once()

        service.manager = FakeManager(FakeGate(deny=LicenseInactive("expired")))
        with mock.patch.object(service, "open_dialog") as dialog:
            self.assertFalse(service.require("scan_uid", parent=object()))
        dialog.assert_called_once()

    def test_consume_success_passes_action_code(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        manager = FakeManager()
        service.manager = manager
        with mock.patch.object(service, "_retry_pending_async"):
            self.assertTrue(service.consume_blocking("scan_post"))
        self.assertEqual(len(manager.consumes), 1)
        units, action_code, key = manager.consumes[0]
        self.assertEqual((units, action_code), (1, "scan_post"))
        self.assertTrue(key)

    def test_consume_quota_exceeded_blocks(self):
        from license_sdk import LicenseApiError
        error = LicenseApiError("hết quota", code="QUOTA_EXCEEDED", status=403)
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        service.manager = FakeManager(consume_error=error)
        with mock.patch.object(service, "_schedule") as schedule:
            self.assertFalse(service.consume_blocking("export"))
        schedule.assert_called_once()

    def test_offline_saves_pending_and_allows_grace(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        manager = FakeManager(consume_error=NetworkError("offline"))
        service.manager = manager
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "license_pending.json"
            with mock.patch.object(ls, "PENDING_FILE", pending), \
                    mock.patch.object(service, "_retry_pending_async"):
                self.assertTrue(service.consume_blocking("scan_uid"))
            entries = json.loads(pending.read_text(encoding="utf-8"))
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["action_code"], "scan_uid")
            self.assertEqual(entries[0]["units"], 1)
            self.assertTrue(entries[0]["idempotency_key"])

    def test_start_task_runs_target_after_consume(self):
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        service.manager = FakeManager()
        called = []
        done = __import__("threading").Event()
        with mock.patch.object(service, "_retry_pending_async"):
            service.start_task("scan_uid", lambda value: (called.append(value), done.set()), args=(5,))
            self.assertTrue(done.wait(2))
        self.assertEqual(called, [5])

    def test_start_task_calls_on_denied_when_blocked(self):
        from license_sdk import LicenseApiError
        error = LicenseApiError("hết quota", code="QUOTA_EXCEEDED", status=403)
        service = ls.LicenseService({**ls.DEFAULT_CONFIG})
        service.manager = FakeManager(consume_error=error)
        called = []
        done = __import__("threading").Event()
        with mock.patch.object(service, "_retry_pending_async"), \
                mock.patch.object(service, "_schedule", side_effect=lambda cb: cb() if cb else None):
            with mock.patch.object(service, "_show_warning"):
                service.start_task(
                    "scan_uid", lambda: called.append("ran"),
                    on_denied=lambda: (called.append("denied"), done.set()),
                )
                self.assertTrue(done.wait(2))
        self.assertEqual(called, ["denied"])


if __name__ == "__main__":
    unittest.main()
