import threading
import unittest

from services.license_actions import (
    action_code_for,
    feature_for_action,
    license_require_action,
    license_run_action,
)


class FakeLicensedController:
    def __init__(self, allow=True):
        self.allow = allow
        self.required = []
        self.started = []

    def license_require(self, action, parent=None, silent=False):
        self.required.append((action, silent))
        return self.allow

    def start_licensed_task(self, action, target, args=(), on_denied=None, units=1):
        self.started.append((action, target, args, on_denied, units))


class PlainController:
    pass


class LicenseActionsTests(unittest.TestCase):
    def test_feature_and_code_mapping(self):
        self.assertEqual(feature_for_action("scan_uid"), "fb_scrape")
        self.assertEqual(feature_for_action("sms"), "crm_push")
        self.assertEqual(feature_for_action("export"), "advanced_export")
        self.assertEqual(action_code_for("scan_post"), "scan_post")

    def test_require_delegates_to_controller(self):
        controller = FakeLicensedController(allow=False)
        self.assertFalse(license_require_action(controller, "sms", parent="screen"))
        self.assertEqual(controller.required, [("sms", False)])

    def test_require_passes_silent(self):
        controller = FakeLicensedController(allow=True)
        self.assertTrue(license_require_action(controller, "scan_groups", silent=True))
        self.assertEqual(controller.required, [("scan_groups", True)])

    def test_require_without_license_controller_allows(self):
        self.assertTrue(license_require_action(PlainController(), "scan_uid"))

    def test_run_action_delegates_to_controller(self):
        controller = FakeLicensedController()
        called = []
        license_run_action(controller, "scan_uid", lambda value: called.append(value), args=(1,))
        self.assertEqual(len(controller.started), 1)
        action, target, args, on_denied, units = controller.started[0]
        self.assertEqual((action, args, units), ("scan_uid", (1,), 1))

    def test_run_action_falls_back_to_plain_thread(self):
        controller = PlainController()
        done = threading.Event()
        called = []
        license_run_action(
            controller, "scan_uid", lambda value: (called.append(value), done.set()), args=(7,),
        )
        self.assertTrue(done.wait(2))
        self.assertEqual(called, [7])


if __name__ == "__main__":
    unittest.main()
