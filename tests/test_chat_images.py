import base64
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from PIL import Image
from bot.chat_images import image_png_base64, paste_chat_images


class ChatImagesTests(unittest.TestCase):
    def test_jpeg_converted_to_png(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image.jpg"
            Image.new("RGB", (12, 8), "red").save(path)
            with Image.open(BytesIO(base64.b64decode(image_png_base64(path)))) as image:
                self.assertEqual(image.format, "PNG")
                self.assertEqual(image.size, (12, 8))

    def test_missing_image_does_not_touch_browser(self):
        driver = MagicMock()
        with self.assertRaisesRegex(RuntimeError, "đọc ảnh: FileNotFoundError"):
            paste_chat_images(driver, MagicMock(), ["missing-image-for-test.png"])
        self.assertEqual(driver.mock_calls, [])

    def test_empty_images_does_not_touch_browser(self):
        driver = MagicMock()
        paste_chat_images(driver, MagicMock(), [])
        self.assertEqual(driver.mock_calls, [])
