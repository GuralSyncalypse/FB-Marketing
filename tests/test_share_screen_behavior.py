import threading
import unittest
from unittest.mock import MagicMock, patch

from views.post_screen import PostScreen


class ShareScreenBehaviorTests(unittest.TestCase):
    def screen(self):
        screen = MagicMock()
        screen.stop_event = threading.Event()
        screen.after.side_effect = lambda delay, callback: callback()
        return screen

    @patch("views.post_screen.messagebox")
    @patch("views.post_screen.bot.FacebookBot")
    def test_demo_controls_visibility_and_still_shares(self, factory, dialogs):
        screen = self.screen()
        driver = factory.return_value
        driver.share_story_graphql.return_value = ("Thành công", None)
        PostScreen.run_sharing(screen, "123", "456", "text", {None: "Cá nhân"}, "ua", True, "group")
        factory.assert_called_once_with(True, capture_network=False, stop_event=screen.stop_event)
        driver.share_story_graphql.assert_called_once_with("123", "Group", "456", "text", None)
        driver.close.assert_called_once()

    @patch("views.post_screen.messagebox")
    @patch("views.post_screen.bot.FacebookBot")
    def test_stop_during_send_prevents_next_destination(self, factory, dialogs):
        screen = self.screen()
        driver = factory.return_value
        def send(*args):
            screen.stop_event.set()
            return "Thành công", None
        driver.share_story_graphql.side_effect = send
        PostScreen.run_sharing(screen, "123", "456", "text", {"1": "A", "2": "B"}, "ua", False, "group")
        self.assertEqual(driver.share_story_graphql.call_count, 1)
        driver.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
