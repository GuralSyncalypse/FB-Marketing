import unittest
from unittest.mock import MagicMock, patch

from bot import FacebookBot


class SmsTestModeTests(unittest.TestCase):
    def test_test_mode_never_interacts_with_browser(self):
        worker = MagicMock()
        with patch("bot.IS_TEST", True):
            result = FacebookBot.send_message_via_uid(
                worker, "123", "Dòng 1\nDòng 2 😀", image_paths=["image.png"]
            )
        self.assertIs(result, False)
        self.assertEqual(worker.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
