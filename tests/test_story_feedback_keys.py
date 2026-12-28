import base64
import json
import unittest
from unittest.mock import MagicMock

from bot.comments import CommentMixin, _story_feedback_keys


POST_ID = "2846083315803611"
POST_KEY = "pfbid0hnW72TRn6qMvLf99SuPwBX1wdB9GZXyu13kmxquDjW6JubkNRWF2b3WzwyL5cLqgl"


def feedback(key):
    return {"id": base64.b64encode(f"feedback:{key}".encode()).decode()}


def html(value):
    return '<script type="application/json">' + json.dumps(value) + '</script>'


class StoryFeedbackKeysTests(unittest.TestCase):
    def test_untyped_top_level_comments_do_not_inherit_post_id(self):
        story = {"__typename": "Story", "post_id": POST_ID, "feedback": feedback(POST_KEY),
                 "comet_sections": {"feedback": {"story": {"story_ufi_container": {"story": {
                     "feedback_context": {"feedback_target_with_context": {
                         "top_level_comments": {"edges": [
                             {"node": {"feedback": feedback("pfbidComment1")}},
                             {"node": {"feedback": feedback("pfbidComment2")}},
                         ]},
                         "comment_list_renderer": {"feedback": feedback(POST_KEY)},
                     }}}}}}}}
        self.assertEqual(_story_feedback_keys(html(story), POST_ID), {POST_KEY})

    def test_no_post_feedback_is_inferred_from_comments_alone(self):
        story = {"post_id": POST_ID, "top_level_comments": {
            "edges": [{"node": {"feedback": feedback("pfbidComment")}}]}}
        self.assertEqual(_story_feedback_keys(html(story), POST_ID), set())

    def test_direct_owner_takes_priority_over_inherited_renderer(self):
        story = {"post_id": POST_ID, "feedback": feedback(POST_KEY),
                 "renderer": {"feedback": feedback("pfbidOther")}}
        self.assertEqual(_story_feedback_keys(html(story), POST_ID), {POST_KEY})

    def test_fallback_renderer_works_without_direct_feedback(self):
        story = {"post_id": POST_ID, "renderer": {"feedback": feedback(POST_KEY)},
                 "replies_connection": {"edges": [{"node": {"feedback": feedback("pfbidReply")}}]}}
        self.assertEqual(_story_feedback_keys(html(story), POST_ID), {POST_KEY})

    def test_feedback_section_wrapper_is_not_mistaken_for_feedback_object(self):
        story = {"post_id": POST_ID, "comet_sections": {"feedback": {"story": {
            "post_id": POST_ID, "feedback": feedback(POST_KEY)}}}}
        self.assertEqual(_story_feedback_keys(html(story), POST_ID), {POST_KEY})

    def test_other_stories_and_typed_comments_are_excluded(self):
        value = {"stories": [{"post_id": POST_ID, "feedback": feedback(POST_KEY)},
                            {"post_id": "other", "feedback": feedback("pfbidOther")},
                            {"__typename": "Comment", "post_id": POST_ID, "feedback": feedback("pfbidComment")}]}
        self.assertEqual(_story_feedback_keys(html(value), POST_ID), {POST_KEY})

    def test_real_conflicting_direct_feedback_still_stops_scan(self):
        source = html([{"post_id": POST_ID, "feedback": feedback(POST_KEY)},
                       {"post_id": POST_ID, "feedback": feedback("pfbidConflict")}])
        worker = MagicMock()
        worker.resolve_post_feedback_id.return_value = POST_ID
        worker.driver.current_url = f"https://www.facebook.com/groups/1/posts/{POST_ID}/"
        worker.driver.page_source = source
        with self.assertRaisesRegex(ValueError, "nhiều feedback ID"):
            CommentMixin.scan_post_comments_from_url(worker, worker.driver.current_url)
        worker.scan_post_comments.assert_not_called()

    def test_scan_uses_post_key_without_calling_live_facebook(self):
        source = html({"post_id": POST_ID, "feedback": feedback(POST_KEY),
                       "top_level_comments": {"edges": [{"node": {"feedback": feedback("pfbidComment")}}]}})
        worker = MagicMock()
        worker.resolve_post_feedback_id.return_value = POST_ID
        worker.driver.current_url = f"https://www.facebook.com/groups/1/posts/{POST_ID}/"
        worker.driver.page_source = source
        worker.scan_post_comments.return_value = {"comments": []}
        CommentMixin.scan_post_comments_from_url(worker, worker.driver.current_url, save=False)
        self.assertEqual(worker.scan_post_comments.call_args.kwargs["feedback_key"], POST_KEY)


if __name__ == "__main__":
    unittest.main()
