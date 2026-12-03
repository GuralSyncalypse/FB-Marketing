import unittest
from unittest.mock import MagicMock, patch
import threading
from services.group_sync import should_auto_refresh, merge_groups, matches_group
from views.group_sync import GroupSyncMixin


class GroupSyncTests(unittest.TestCase):
    @patch('views.group_sync.bot.FacebookBot')
    def test_stop_during_browser_start_skips_scan_and_closes(self, factory):
        host = MagicMock()
        GroupSyncMixin.init_group_sync(host)
        stop = threading.Event()
        worker = factory.return_value
        def started(*args, **kwargs):
            stop.set()
            return True
        worker.start_browser.side_effect = started
        GroupSyncMixin.run_scan_groups(host, '1', '', False, stop)
        worker.scrape_joined_groups.assert_not_called()
        worker.close.assert_called_once()
        events = []
        while not host._group_events.empty():
            events.append(host._group_events.get_nowait())
        self.assertEqual(events[-1][0], 'done')
        self.assertTrue(events[-1][2][2])

    @patch('views.group_sync.bot.FacebookBot')
    def test_stop_before_start_never_creates_browser(self, factory):
        host = MagicMock()
        GroupSyncMixin.init_group_sync(host)
        stop = threading.Event()
        stop.set()
        GroupSyncMixin.run_scan_groups(host, '1', '', False, stop)
        factory.assert_not_called()
        self.assertEqual(host._group_events.get_nowait()[0], 'done')

    def test_empty_groups_always_scanned_and_existing_respects_setting(self):
        self.assertTrue(should_auto_refresh([], False))
        self.assertTrue(should_auto_refresh([{'id': '1'}], True))
        self.assertFalse(should_auto_refresh([{'id': '1'}], False))
        self.assertFalse(should_auto_refresh([], True, recently_attempted=True))

    def test_merge_preserves_selection_and_marks_missing_groups(self):
        result = merge_groups([{'id': '1', 'name': 'Old', 'checked': True}, {'id': '2', 'name': 'Missing', 'checked': True}],
            [{'group_id': '1', 'group_name': 'New'}, {'group_id': '3', 'group_name': 'Added'}, {'group_id': '3', 'group_name': 'Added'}])
        result = {g['id']: g for g in result}
        self.assertEqual(len(result), 3)
        self.assertEqual(result['1']['name'], 'New')
        self.assertTrue(result['1']['checked'])
        self.assertFalse(result['1']['stale'])
        self.assertTrue(result['2']['stale'])
        self.assertTrue(result['2']['checked'])
        self.assertFalse(result['3']['checked'])

    def test_search_by_id_or_unaccented_name(self):
        group = {'id': '12345', 'name': 'Cộng đồng Đà Nẵng'}
        self.assertTrue(matches_group(group, 'cong dong da nang'))
        self.assertTrue(matches_group(group, '234'))
        self.assertFalse(matches_group(group, 'Sai Gon'))

    def test_result_from_old_account_never_applied(self):
        host = MagicMock()
        GroupSyncMixin.init_group_sync(host)
        host._closing = False
        host.uid = '2'
        host.groups_data = [{'id': 'keep'}]
        host._group_events.put(('done', '1', ([{'group_id': 'old'}], None, False)))
        GroupSyncMixin._poll_group_sync(host)
        self.assertEqual(host.groups_data, [{'id': 'keep'}])
        host.save_data.assert_not_called()

    def test_failure_preserves_cached_groups(self):
        host = MagicMock()
        GroupSyncMixin.init_group_sync(host)
        host._closing = False
        host.uid = '1'
        host.groups_data = [{'id': 'keep', 'checked': True}]
        host._group_events.put(('done', '1', (None, 'timeout', False)))
        GroupSyncMixin._poll_group_sync(host)
        self.assertEqual(host.groups_data, [{'id': 'keep', 'checked': True}])
        host.save_data.assert_not_called()


if __name__ == '__main__':
    unittest.main()
