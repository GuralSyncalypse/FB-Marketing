import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import threading

from services.data_library import DataLibrary
from services.message_templates import render_message


class SalesFlowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.library = DataLibrary(self.folder.name)

    def tearDown(self):
        self.library.db.close()
        self.folder.cleanup()

    def test_filter_selected_comments_resolves_exact_authors_and_deduplicates(self):
        self.library.ingest("comments", [
            {"comment_id": "c1", "author_id": "1", "author_name": "An", "content": "XIN GIÁ"},
            {"comment_id": "c2", "author_id": "2", "author_name": "Bình", "content": "cần mua"},
            {"comment_id": "c3", "author_id": "3", "content": "xin giá"},
            {"comment_id": "c4", "author_id": "1", "content": "xin giá"},
            {"comment_id": "c5", "content": "xin giá"},
        ], "one", "post")
        matches = self.library.rows("Bình luận", search="xin giá, CẦN MUA")
        self.assertEqual(len(matches), 5)
        self.assertEqual(self.library.rows("Bình luận", search="xin giá, CẦN MUA", count=True), 5)
        selected = [row for row in matches if row[0] in {"c1", "c2", "c4", "c5"}]
        recipients = self.library.recipients("Bình luận", selected, "live/comments_one")
        self.assertEqual({row[0] for row in recipients}, {"1", "2"})
        self.assertEqual(dict((row[0], row[1]) for row in recipients)["1"], "An")
        self.assertEqual(self.library.rows("Bình luận", search="' OR 1=1 --"), [])

    def test_sync_backfills_authors_for_existing_collection(self):
        raw = Path(self.folder.name) / "raw"
        raw.mkdir()
        (raw / "comments_post.json").write_text(json.dumps({"comments": [
            {"comment_id": "c", "author_id": "123", "post_id": "post", "content": "xin giá"}
        ]}), encoding="utf-8")
        self.library.sync()
        with self.library.db:
            self.library.db.execute("DELETE FROM comment_authors")
        self.library.sync()
        records = self.library.rows("Bình luận")
        self.assertEqual(self.library.recipients("Bình luận", records)[0][0], "123")
        self.library.move_to_trash("Bình luận", records)
        self.assertEqual(self.library.recipients("Bình luận", records), [])

    def test_templates_persist_and_render_without_formatting_other_braces(self):
        self.library.save_template("Chào", "Chào {ten}, {uid} {giá}")
        second = DataLibrary(self.folder.name)
        try:
            content = dict(second.templates())["Chào"]
            self.assertEqual(render_message(content, {"name": "An", "user_id": "1"}), "Chào An, 1 {giá}")
            self.assertEqual(render_message("Chào {ten}", {}), "Chào bạn")
            second.delete_template("Chào")
            self.assertEqual(self.library.templates(), [])
        finally:
            second.db.close()

    def test_reaction_selection_uses_uid_and_clean_name(self):
        recipients = self.library.recipients("Reaction", [
            ("123", "An · LOVE", "https://facebook.com/123", "post1"),
            ("123", "An · LIKE", "https://facebook.com/123", "post2")])
        self.assertEqual(recipients, [("123", "An", "https://facebook.com/123", "post2")])

    def test_comment_filter_keeps_run_source_and_pagination_scope(self):
        for run, source, uid in [("one", "post1", "1"), ("two", "post2", "2")]:
            self.library.ingest("comments", [{"comment_id": "c" + uid, "author_id": uid,
                "content": "xin giá"}], run, source)
        rows = self.library.rows("Bình luận", search="xin giá, cần mua", run="live/comments_one",
                                 source="post1", limit=1)
        self.assertEqual([row[0] for row in rows], ["c1"])
        self.assertEqual(self.library.rows("Bình luận", search="xin giá", run="live/comments_one",
                                          source="post2", count=True), 0)

    def test_retry_only_definite_failures_and_rechecks_blocks_and_history(self):
        for uid, status in [("1", "failed"), ("2", "attempted"), ("3", "sending"),
                            ("4", "confirmed"), ("5", "test"), ("6", "failed"), ("7", "failed")]:
            self.library.sms_record(uid, "campaign", "account", status)
        self.library.block(["6"])
        self.library.sms_record("7", "campaign", "account", "confirmed")
        self.library.sms_record("7", "campaign", "account", "failed")
        self.assertEqual([row["user_id"] for row in self.library.retry_recipients("campaign")], ["1"])
        claim, _ = self.library.claim_sms("1", "campaign", "account")
        self.assertIsNotNone(claim)
        self.assertEqual(self.library.retry_recipients("campaign"), [])

    def test_sender_personalizes_and_continues_after_failure_without_live_browser(self):
        from views.sms_screen import SmsScreen
        screen = MagicMock()
        screen.stop_event = threading.Event()
        screen.after.side_effect = lambda _, callback: callback()
        screen.controller.is_demo_mode = True
        worker = MagicMock()
        worker.start_browser.return_value = True

        def send(uid, content, **kwargs):
            worker.last_message_status = "failed" if uid == "1" else "attempted"
            if uid == "1":
                raise RuntimeError("Cannot open chat")
            return True

        worker.send_message_via_uid.side_effect = send
        settings = dict(campaign="campaign", user_agent="", use_ai=False, api_key="", ai_note="",
                        custom_prompt=None, model_name="", image_paths="", typing_min=0,
                        typing_max=0, delay_min=0, delay_max=0)
        with patch("bot.APP_DIR", self.folder.name), patch("bot.FacebookBot", return_value=worker), \
                patch("views.sms_screen.messagebox"):
            SmsScreen.run_selenium_process_s2(screen, "account", "Chào {ten}", [
                {"user_id": "1", "name": "An"}, {"user_id": "2", "name": "Bình"}], settings)
        self.assertEqual([call.args[:2] for call in worker.send_message_via_uid.call_args_list],
                         [("1", "Chào An"), ("2", "Chào Bình")])
        history = DataLibrary(Path(self.folder.name) / "data")
        try:
            self.assertEqual({row[0]: row[1] for row in history.campaign_results("campaign")},
                             {"1": "failed", "2": "attempted"})
        finally:
            history.db.close()


if __name__ == "__main__":
    unittest.main()
