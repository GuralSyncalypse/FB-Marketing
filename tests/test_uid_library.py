import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock
from services.data_library import DataLibrary


class UidLibraryTests(unittest.TestCase):
    def test_delete_list_preserves_uid_other_lists_and_history(self):
        self.library.ingest('members', [{'id': '123', 'name': 'A'}], 'one', 'group')
        self.library.set_list(['123'], 'Remove')
        self.library.set_list(['123'], 'Keep')
        self.library.sms_record('123', 'campaign', 'account', 'attempted')
        self.library.delete_list('Remove')
        self.library.delete_list('Remove')
        self.assertEqual(self.library.rows('Người dùng', count=True), 1)
        self.assertEqual(self.library.uid_detail('123')['lists'], ['Keep'])
        self.assertEqual(len(self.library.uid_detail('123')['history']), 1)
        self.assertIsNone(self.library.db.execute('SELECT 1 FROM recipient_lists WHERE name=?', ('Remove',)).fetchone())
        self.assertIsNone(self.library.db.execute('SELECT 1 FROM recipient_members WHERE name=?', ('Remove',)).fetchone())

    def test_named_group_counts_unique_uids_across_runs(self):
        self.library.remember_groups([{'id': '456', 'name': 'Marketing'}])
        self.library.ingest('members', [{'id': '1'}, {'id': '2'}], 'one', '456')
        self.library.ingest('members', [{'id': '1'}], 'two', '456')
        self.library.ingest('comments', [{'author_id': '3', 'comment_id': 'c'}], 'three', 'post')
        self.assertEqual(self.library.group_options(), [('456', 'Marketing', 2)])
        row = self.library.rows('Người dùng', search='1')[0]
        self.assertEqual(row[3], 'Marketing')

    def test_old_comments_use_collection_date_not_file_mtime_or_creation_date(self):
        raw = Path(self.folder.name) / 'raw'
        raw.mkdir()
        payload = {'exported_at': '2020-05-03T10:00:00', 'comments': [
            {'author_id': '123', 'comment_id': 'c', 'post_id': 'post', 'created_at': '2019-01-01'}]}
        (raw / 'comments_post.json').write_text(json.dumps(payload), encoding='utf-8')
        self.library.sync()
        filters = {'origin': 'comments', 'since': '2020-05-03', 'until': '2020-05-03'}
        self.assertEqual(self.library.rows('Người dùng', filters=filters, count=True), 1)
        self.assertEqual(self.library.rows('Người dùng', filters={'since': '2021-01-01'}, count=True), 0)
        self.assertEqual(self.library.uid_detail('123')['source_events'][0][-1], 0)

    def test_unknown_legacy_collection_date_marked_estimated(self):
        raw = Path(self.folder.name) / 'raw'
        raw.mkdir()
        (raw / 'output_456.jsonl').write_text(json.dumps({'id': '123'}) + '\n', encoding='utf-8')
        self.library.sync()
        self.assertEqual(self.library.uid_detail('123')['source_events'][0][-1], 1)

    def test_unique_sources_and_exact_source_filter(self):
        self.library.ingest('members', [{'id': '1'}, {'id': '2'}], 'one', '123')
        self.library.ingest('members', [{'id': '3'}], 'two', '1234')
        self.library.ingest('comments', [{'author_id': '1', 'comment_id': 'c'}], 'three', '123')
        self.assertEqual(self.library.unique_uid_sources(), ['123', '1234'])
        rows = self.library.rows('Người dùng', filters={'source': '123'})
        self.assertEqual({row[0] for row in rows}, {'1', '2'})
        self.library.move_to_trash('Người dùng', self.library.rows('Người dùng', filters={'source': '1234'}))
        self.assertEqual(self.library.unique_uid_sources(), ['123'])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.library = DataLibrary(self.folder.name)

    def tearDown(self):
        self.library.db.close()
        self.folder.cleanup()

    def test_sources_are_merged_without_duplicate_uid(self):
        self.library.ingest('members', [{'id': '123', 'name': 'A'}], 'one', 'group-1')
        self.library.ingest('comments', [{'author_id': '123', 'comment_id': 'c1', 'content': 'hello'}], 'two', 'post-1')
        self.library.ingest('reactions', [{'user_id': '123', 'reaction_type': 'LIKE'}], 'three', 'post-2')
        self.assertEqual(self.library.rows('Người dùng', count=True), 1)
        self.assertEqual(len(self.library.uid_detail('123')['sources']), 3)
        self.assertEqual(self.library.rows('Người dùng', filters={'source': 'group-1'}, count=True), 1)
        self.assertEqual(self.library.rows('Người dùng', filters={'origin': 'comments'}, count=True), 1)

    def test_lists_labels_and_blocks_persist(self):
        self.library.ingest('members', [{'id': '123', 'name': 'A'}], 'one')
        self.library.set_list(['123', '123'], 'List A')
        self.library.set_label(['123'], 'Interested')
        self.assertEqual(self.library.rows('Người dùng', filters={'list': 'List A', 'label': 'Interested'}, count=True), 1)
        self.library.block(['123'])
        ident, reason = self.library.claim_sms('123', 'campaign', 'account')
        self.assertIsNone(ident)
        self.assertTrue(reason)
        self.library.block(['123'], False)
        ident, reason = self.library.claim_sms('123', 'campaign', 'account')
        self.assertIsNotNone(ident)
        self.library.sms_finish(ident, 'attempted')
        self.assertIsNone(self.library.claim_sms('123', 'campaign', 'other-account')[0])
        self.assertIsNotNone(self.library.claim_sms('123', 'different-campaign', 'account')[0])

    def test_test_run_does_not_count_as_sent(self):
        ident, _ = self.library.claim_sms('123', 'campaign', 'account')
        self.library.sms_finish(ident, 'test')
        self.assertFalse(self.library.contact_reason('123', 'campaign'))

    def test_legacy_sync_is_idempotent_and_preserves_lists(self):
        raw = Path(self.folder.name) / 'raw'
        raw.mkdir()
        (raw / 'output_456.jsonl').write_text(json.dumps({'id': '123', 'name': 'A'}) + '\n', encoding='utf-8')
        self.assertEqual(self.library.sync(), [])
        self.library.set_list(['123'], 'Old list')
        self.library.sync()
        self.assertEqual(self.library.rows('Người dùng', count=True), 1)
        self.assertEqual(self.library.uid_detail('123')['lists'], ['Old list'])
        self.assertEqual(len(self.library.uid_detail('123')['sources']), 1)

    def test_reactions_on_different_posts_count_as_new(self):
        self.library.ingest('reactions', [{'user_id': '123'}], 'one', 'p1')
        result = self.library.ingest('reactions', [{'user_id': '123'}], 'two', 'p2')
        self.assertEqual(result['new'], 1)

    def test_export_uid_preserves_id_and_contact_metadata(self):
        import csv
        from services.library_export import export_snapshot
        uid = '00123456789012345'
        self.library.ingest('members', [{'id': uid, 'name': '=formula', 'bio': 'Hello'}], 'one', '456')
        self.library.set_label([uid], 'Interested')
        self.library.block([uid])
        path = Path(self.folder.name) / 'export.csv'
        export_snapshot(self.folder.name, path, 'Người dùng', self.library.rows('Người dùng'))
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[1][0], uid)
        self.assertEqual(rows[1][1], "'=formula")
        self.assertNotIn('Nhãn', rows[0])
        self.assertNotIn('Interested', rows[1])
        self.assertIn('Có', rows[1])

    def test_selection_survives_page_changes(self):
        from views.library_screen import LibraryScreen
        screen = object.__new__(LibraryScreen)
        screen.loading = screen.rendering = False
        screen.kind = MagicMock()
        screen.kind.get.return_value = 'Người dùng'
        screen.table = MagicMock()
        screen.update_actions = MagicMock()
        screen.show_uid = MagicMock()
        screen.selected_records = {}
        screen.records = [('1', 'A', '', '')]
        screen.table.selection.return_value = ('0',)
        screen.selection_changed()
        screen.records = [('2', 'B', '', '')]
        screen.selection_changed()
        self.assertEqual({row[0] for row in screen.selected_records.values()}, {'1', '2'})
        screen.table.selection.return_value = ()
        screen.selection_changed()
        self.assertEqual({row[0] for row in screen.selected_records.values()}, {'1'})
