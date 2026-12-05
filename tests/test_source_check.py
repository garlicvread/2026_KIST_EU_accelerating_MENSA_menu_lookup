"""원본 관찰 기록이 공개 데이터와 분리되고 실패 때 이전 성공 기록을 보존하는지 검사합니다."""

import copy
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mensa.source_check import load_source_check, record_source_check, MAX_STATE_BYTES
import test_directory_refresh as fixtures


class SourceCheckTests(unittest.TestCase):
    def test_missing_state_load_is_read_only(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(load_source_check(root/'missing/source-check.json'))
            self.assertEqual(list(root.iterdir()), [])

    def test_records_only_source_provenance_and_coverage_with_private_permissions(self):
        with fixtures.DirectoryRefreshTests().fixture() as f:
            f.state.mkdir(mode=0o700)
            before = copy.deepcopy(f.menu)
            record = record_source_check(f.config, f.menu)
            path = f.state/'source-check.json'
            self.assertEqual(record, {'schema_version': 1, 'source': f.menu['source'], 'coverage': f.menu['coverage']})
            self.assertEqual(load_source_check(path), record)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(f.menu, before)
            self.assertFalse(f.public.exists())
            f.menu['source']['fetched_at'] = '2026-09-21T11:00:00Z'
            self.assertEqual(record_source_check(f.config, f.menu)['source'], f.menu['source'])
            self.assertEqual(list(f.state.iterdir()), [path])

    def test_invalid_input_and_interrupted_replace_preserve_previous_success(self):
        with fixtures.DirectoryRefreshTests().fixture() as f:
            f.state.mkdir(mode=0o700)
            record_source_check(f.config, f.menu)
            path = f.state/'source-check.json'
            before = path.read_bytes()
            invalid = copy.deepcopy(f.menu)
            invalid['source']['fetched_at'] = '2026-09-21T11:00:00'
            with self.assertRaisesRegex(ValueError, 'aware'):
                record_source_check(f.config, invalid)
            self.assertEqual(path.read_bytes(), before)
            f.menu['source']['fetched_at'] = '2026-09-21T11:00:00Z'
            with patch('mensa.source_check.os.replace', side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    record_source_check(f.config, f.menu)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(f.state.iterdir()), [path])

    def test_symlink_public_and_oversized_states_are_rejected(self):
        with fixtures.DirectoryRefreshTests().fixture() as f:
            f.state.mkdir(mode=0o700)
            path = f.state/'source-check.json'
            outside = f.state.parent/'outside'
            outside.write_text('unchanged')
            path.symlink_to(outside)
            for action in (lambda: load_source_check(path), lambda: record_source_check(f.config, f.menu)):
                with self.assertRaisesRegex(ValueError, 'private regular'):
                    action()
            self.assertEqual(outside.read_text(), 'unchanged')
            path.unlink()
            record_source_check(f.config, f.menu)
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'private regular'):
                load_source_check(path)
            path.chmod(0o600)
            path.write_text(' ' * (MAX_STATE_BYTES + 1))
            with self.assertRaisesRegex(ValueError, 'byte limit'):
                load_source_check(path)

    def test_invalid_or_duplicate_json_fields_are_rejected(self):
        with fixtures.DirectoryRefreshTests().fixture() as f:
            f.state.mkdir(mode=0o700)
            record = record_source_check(f.config, f.menu)
            path = f.state/'source-check.json'
            for raw in (json.dumps({**record, 'coverage': {'start': '2026-09-22', 'end': '2026-09-21'}}),
                        '{"schema_version":1,"schema_version":1}', '{}'):
                with self.subTest(raw=raw):
                    path.write_text(raw)
                    with self.assertRaises(ValueError):
                        load_source_check(path)
