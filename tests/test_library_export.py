import tempfile
import unittest
from pathlib import Path
from openpyxl import load_workbook
from services.data_library import DataLibrary
from services.library_export import normalize_uid_row, UID_HEADERS, export_snapshot


class LibraryExportTests(unittest.TestCase):
    def test_profile_is_flat_and_preserves_unknowns(self):
        result = dict(zip(UID_HEADERS, normalize_uid_row(('00123', 'AThư NT', '', 'Group'), {
            'profile': {'follower_count': 332, 'is_verified': False,
                        'membership_id': '122111735793532266', 'subscribe_status': 'CAN_SUBSCRIBE',
                        'join_status_text': 'Joined about 3 weeks ago'}})))
        self.assertEqual(result['UID'], '00123')
        self.assertEqual(result['Số người theo dõi'], 332)
        self.assertEqual(result['Đã xác minh'], 'Không')
        self.assertEqual(result['Trạng thái theo dõi'], 'Có thể theo dõi')
        self.assertEqual(result['Thông tin tham gia nhóm'], 'Joined about 3 weeks ago')
        self.assertEqual(result['Số bạn chung'], '')
        self.assertNotIn('Thông tin thu thập', result)

    def test_excel_ids_are_text_and_counts_are_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            library = DataLibrary(folder)
            library.ingest('members', [{'id': '00123456789012345', 'name': '=name',
                'follower_count': 332, 'membership_id': '122111735793532266'}], 'one')
            rows = library.rows('Người dùng')
            library.db.close()
            path = Path(folder) / 'export.xlsx'
            export_snapshot(folder, path, 'Người dùng', rows)
            book = load_workbook(path)
            cells = dict(zip(UID_HEADERS, book.active[2]))
            self.assertEqual(cells['UID'].value, '00123456789012345')
            self.assertEqual(cells['UID'].data_type, 's')
            self.assertEqual(cells['ID thành viên nhóm'].data_type, 's')
            self.assertEqual(cells['Họ tên'].data_type, 's')
            self.assertEqual(cells['Số người theo dõi'].value, 332)
            book.close()
