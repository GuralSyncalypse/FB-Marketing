import json
import tempfile
import threading
import unittest
from pathlib import Path
from services.browser_queue import BrowserQueue
from services.data_library import DataLibrary
from services.performance import append_json, compact_response, journal_page
from types import SimpleNamespace
from unittest.mock import patch


class PerformanceTests(unittest.TestCase):
    def test_failed_browser_start_releases_queue_slot(self):
        from bot import FacebookBot
        from services.browser_queue import browser_queue
        worker = FacebookBot(False)
        with patch.object(worker, '_start_browser', return_value=False):
            self.assertFalse(worker.start_browser('123456789'))
        self.assertNotIn('123456789', browser_queue.active)

    def test_pagination_matches_complete_deduplicated_query(self):
        with tempfile.TemporaryDirectory() as folder:
            library = DataLibrary(folder)
            with library.db:
                library.db.execute("INSERT INTO runs VALUES ('raw/posts_a.json',1,1)")
                library.db.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?)", [
                    ('raw/posts_a.json', 'Bài viết', str(i), f'Post {i:03}', '', '') for i in range(205)
                ])
            expected = library.rows('Bài viết')
            self.assertEqual(library.rows('Bài viết', count=True), 205)
            self.assertEqual(library.rows('Bài viết', limit=200) + library.rows('Bài viết', limit=200, offset=200), expected)
            library.move_to_trash('Bài viết', expected[:1])
            self.assertEqual(library.rows('Bài viết', count=True), 204)
            self.assertEqual(library.rows('Thùng rác', count=True), 1)
            library.db.close()

    def test_rotation_keeps_newest_records(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'requests.jsonl'
            for i in range(8):
                append_json(path, {'i': i}, max_bytes=12, backups=2)
            self.assertEqual(json.loads(path.read_text())['i'], 7)
            self.assertEqual(len(list(Path(folder).glob('*'))), 3)

    def test_compact_log_omits_large_payload(self):
        result = compact_response({'operation': 'test', 'response': {'data': {'large': 'x' * 10000}}, 'raw_response': 'x' * 10000})
        self.assertLess(len(json.dumps(result)), 200)
        self.assertTrue(result['has_data'])

    def test_queue_serializes_same_uid_and_cancellation(self):
        queue = BrowserQueue(2)
        self.assertTrue(queue.acquire('1', lambda: False))
        self.assertTrue(queue.acquire('2', lambda: False))
        stopped = threading.Event()
        result = []
        thread = threading.Thread(target=lambda: result.append(queue.acquire('1', stopped.is_set)))
        thread.start()
        stopped.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [False])
        queue.release('1')
        self.assertTrue(queue.acquire('1', lambda: False))
        queue.release('1')
        queue.release('2')
        self.assertEqual(queue.active, set())

    def test_checkpoint_appends_pages(self):
        with tempfile.TemporaryDirectory() as folder:
            worker = SimpleNamespace(data_dir=str(Path(folder) / 'raw'))
            journal_page(worker, 'comments', '123', 1, [{'id': 'a'}], 'next')
            journal_page(worker, 'comments', '123', 2, [{'id': 'b'}], None)
            lines = next((Path(folder) / 'checkpoints').glob('*.jsonl')).read_text().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])['next_cursor'], 'next')
