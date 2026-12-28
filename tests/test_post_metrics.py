import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services.data_library import DataLibrary
from services.post_metrics import metric_text, metric_value
from services.graphql_post_extractor import _first_dict_with_count


class PostMetricsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.library = DataLibrary(self.folder.name)

    def tearDown(self):
        self.library.db.close()
        self.folder.cleanup()

    def test_missing_is_not_zero_and_both_formats_are_supported(self):
        self.assertEqual(metric_value({"count": 0}), 0)
        self.assertEqual(metric_value(12), 12)
        self.assertEqual(metric_value({"count": "15"}), 15)
        self.assertIsNone(metric_value(None))
        self.assertIsNone(metric_value(True))
        self.assertIsNone(metric_value(-1))
        self.assertEqual(metric_text(metric_value({"count": None, "i18n_count": "1,2K"})), "1,2K")
        self.assertEqual(metric_text(None), "Chưa rõ")
        self.assertEqual(metric_text(0), "0")

    def test_latest_counts_and_run_scope(self):
        self.library.ingest("posts", [{"post_id": "p", "comments": {"count": 0},
            "reactions": {"count": 3}, "shares": None}], "one")
        self.library.ingest("posts", [{"post_id": "p", "comments": 8, "shares": 0}], "two")
        self.assertEqual(self.library.post_counts(["p"])["p"], {"comments": 8, "reactions": None, "shares": 0})
        self.assertEqual(self.library.post_counts(["p"], "live/posts_one")["p"]["comments"], 0)
        self.assertEqual(self.library.post_counts([]), {})
        self.library.move_to_trash("Lần thu thập", [("live/posts_two", "", "", "")])
        self.assertEqual(self.library.post_counts(["p"])["p"]["comments"], 0)

    def test_old_unchanged_files_get_counts_backfilled(self):
        raw = Path(self.folder.name) / "raw"
        raw.mkdir()
        (raw / "posts_test.json").write_text(json.dumps({"posts": [
            {"post_id": "p", "comments": {"count": 0}, "reactions": {"count": 12}}
        ]}), encoding="utf-8")
        self.assertEqual(self.library.sync(), [])
        with self.library.db:
            self.library.db.execute("DELETE FROM post_metrics")
        self.assertEqual(self.library.sync(), [])
        self.assertEqual(self.library.post_counts(["p"])["p"]["reactions"], 12)
        self.assertEqual(self.library.rows("Bài viết", count=True), 1)

    def test_missing_reaction_count_does_not_reuse_share_count(self):
        story = {"feedback": {"share_count": {"count": 0}}}
        self.assertIsNone(_first_dict_with_count(story, "reaction_count"))
        self.assertEqual(_first_dict_with_count(story, "share_count"), {"count": 0})

    def test_zero_warns_before_scan_unknown_allows_scan(self):
        from views.library_screen import LibraryScreen
        screen = MagicMock()
        screen.loading = False
        screen.kind.get.return_value = "Bài viết"
        screen.run = ""
        screen.selected_records = {"p": ("p", "post", "https://facebook.com/p", "group")}
        screen.library.post_counts.return_value = {"p": {"comments": 0}}
        with patch("views.library_screen.messagebox.askyesno", return_value=False) as confirm:
            LibraryScreen.act(screen, "Quét bình luận")
            confirm.assert_called_once()
            screen.controller.open_screen.assert_not_called()
        screen.library.post_counts.return_value = {"p": {"comments": None}}
        with patch("views.library_screen.messagebox.askyesno") as confirm:
            LibraryScreen.act(screen, "Quét bình luận")
            confirm.assert_not_called()
            screen.controller.open_screen.assert_called_once_with("Quét bình luận")


if __name__ == "__main__":
    unittest.main()
