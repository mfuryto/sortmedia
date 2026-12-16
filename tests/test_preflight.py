from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.config import JobConfig
from sortmedia.core import execute_job_plan, plan_job, run_job
from sortmedia.history import list_runs, undo_run
from sortmedia.reporting import QuietReporter


class PlanEvents(QuietReporter):
    def __init__(self):
        self.files = []

    def event(self, kind, **values):
        if kind == 'file':
            self.files.append((values['source'], values['destination']))


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.files = [self.source / 'first.jpg', self.source / 'second.jpg']
        for number, path in enumerate(self.files):
            path.write_bytes(bytes([number + 1]) * 20)
        self.metadata = {
            path: {'DateTimeOriginal': f'2024:01:0{number + 1} 03:04:05'}
            for number, path in enumerate(self.files)
        }
        self.config = JobConfig(self.source, self.root / 'out', operation='move', duplicates='rename')
        self.state = self.root / '.sortmedia'
        mock = patch('sortmedia.core.metadata_for_files', return_value=self.metadata)
        mock.start()
        self.addCleanup(mock.stop)

    def plan(self, config=None):
        return plan_job(config or self.config, self.state, QuietReporter())

    def assert_untouched(self):
        self.assertEqual([p.read_bytes() for p in self.files], [b'\x01' * 20, b'\x02' * 20])
        self.assertEqual(list_runs(self.state), [])

    def test_late_invalid_layout_prevents_all_moves_and_history(self):
        from sortmedia.core import plan_group
        seen = []
        def invalid_second(paths, config, *args, **kwargs):
            seen.append(paths[0])
            if len(seen) == 2:
                config = replace(config, layout='../escape')
            return plan_group(paths, config, *args, **kwargs)
        with patch('sortmedia.core.plan_group', side_effect=invalid_second):
            with self.assertRaisesRegex(ValueError, 'Unsafe directory'):
                self.plan()
        self.assertEqual(len(seen), 2)
        self.assert_untouched()
        self.assertFalse(self.state.exists())

    def test_second_group_blocked_directory_does_not_move_first(self):
        (self.root / 'out/2024/01').mkdir(parents=True)
        (self.root / 'out/2024/01/02').write_bytes(b'blocker')
        with self.assertRaisesRegex(ValueError, 'Not a directory'):
            self.plan()
        self.assert_untouched()
        self.assertFalse((self.root / 'out/2024/01/01').exists())

    def test_space_is_aggregated_before_copying(self):
        with patch('sortmedia.core.shutil.disk_usage', return_value=SimpleNamespace(free=30)):
            with self.assertRaisesRegex(OSError, 'need 40 bytes'):
                self.plan(replace(self.config, operation='copy'))
        self.assert_untouched()
        self.assertFalse((self.root / 'out').exists())

    def test_same_filesystem_moves_do_not_require_copy_capacity(self):
        with patch('sortmedia.core.shutil.disk_usage', return_value=SimpleNamespace(free=0)):
            self.plan()
        self.assert_untouched()

    def test_cross_device_moves_require_copy_capacity(self):
        from sortmedia.core import _source_identity
        def other_device(path):
            device, inode, size, mtime = _source_identity(path)
            return device + 1, inode, size, mtime
        with patch('sortmedia.core._source_identity', side_effect=other_device), patch('sortmedia.core.shutil.disk_usage', return_value=SimpleNamespace(free=30)):
            with self.assertRaisesRegex(OSError, 'need 40 bytes'):
                self.plan()
        self.assert_untouched()

    def test_late_permission_failure_prevents_all_changes(self):
        plan = self.plan()
        for group in plan.groups:
            group.actions[0].file.destination.parent.mkdir(parents=True, exist_ok=True)
        blocked = plan.groups[-1].actions[0].file.destination.parent
        with patch('sortmedia.core.os.access', side_effect=lambda path, mode: path != blocked):
            with self.assertRaises(PermissionError):
                execute_job_plan(plan, QuietReporter())
        self.assert_untouched()

    def test_changed_last_source_rejected_before_first_move(self):
        plan = self.plan()
        self.files[1].write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Source changed'):
            execute_job_plan(plan, QuietReporter())
        self.assertTrue(self.files[0].exists())
        self.assertFalse(self.state.exists())

    def test_late_target_collision_rejected_before_first_move(self):
        plan = self.plan()
        target = plan.groups[-1].actions[0].file.destination
        target.parent.mkdir(parents=True)
        target.write_bytes(b'new occupant')
        with self.assertRaises(FileExistsError):
            execute_job_plan(plan, QuietReporter())
        self.assert_untouched()
        self.assertEqual(target.read_bytes(), b'new occupant')

    def test_redirected_target_parent_rejected_before_first_move(self):
        plan = self.plan()
        other = self.root / 'elsewhere'
        other.mkdir()
        (self.root / 'out').symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            execute_job_plan(plan, QuietReporter())
        self.assert_untouched()
        self.assertEqual(list(other.iterdir()), [])

    def test_long_filename_in_last_group_prevents_first_move(self):
        from sortmedia.core import plan_group
        def long_last(paths, config, *args, **kwargs):
            plans = plan_group(paths, config, *args, **kwargs)
            if paths[0] == self.files[1]:
                plans = [replace(p, destination=p.destination.with_name('x' * 256 + '.jpg')) for p in plans]
            return plans
        with patch('sortmedia.core.plan_group', side_effect=long_last):
            with self.assertRaises((ValueError, OSError)):
                self.plan()
        self.assert_untouched()

    def test_preview_and_apply_use_identical_reserved_names(self):
        config = replace(self.config, operation='preview', filename='fixed', layout='.')
        preview = PlanEvents()
        self.assertEqual(run_job(config, self.state, preview), (2, 0))
        self.assertFalse(self.state.exists())
        self.assertFalse((self.root / 'out').exists())
        applied = PlanEvents()
        self.assertEqual(run_job(replace(config, operation='move'), self.state, applied), (2, 0))
        self.assertEqual(preview.files, applied.files)
        self.assertEqual({Path(target).name for _, target in applied.files}, {'fixed.jpg', 'fixed_2.jpg'})
        self.assertEqual(undo_run(self.state)[1], 2)
        self.assertEqual([p.read_bytes() for p in self.files], [b'\x01' * 20, b'\x02' * 20])

    def test_planned_file_directory_conflict_is_rejected(self):
        plan = self.plan()
        first, second = [group.actions[0] for group in plan.groups]
        second = replace(second, file=replace(second.file, destination=first.file.destination / 'nested.jpg'))
        plan = replace(plan, groups=(plan.groups[0], replace(plan.groups[1], actions=(second,))))
        with self.assertRaisesRegex(ValueError, 'also needed as a directory'):
            execute_job_plan(plan, QuietReporter())
        self.assert_untouched()

    def test_missing_trash_history_in_last_group_prevents_first_move(self):
        video = self.source / 'second.mov'
        video.write_bytes(b'video')
        self.metadata[self.files[1]]['ContentIdentifier'] = 'paired'
        self.metadata[video] = {'ContentIdentifier': 'paired'}
        with self.assertRaisesRegex(ValueError, 'requires run history'):
            plan_job(replace(self.config, live_photo_videos='trash'), None, QuietReporter())
        self.assert_untouched()
        self.assertEqual(video.read_bytes(), b'video')

    def test_history_path_blocked_before_any_media_changes(self):
        self.state.mkdir()
        (self.state / 'history').write_bytes(b'blocker')
        with self.assertRaisesRegex(ValueError, 'Not a directory'):
            self.plan()
        self.assertTrue(all(path.exists() for path in self.files))
        self.assertFalse((self.root / 'out').exists())

    def test_perceptual_decisions_match_in_preview_and_apply(self):
        config = replace(self.config, operation='preview', perceptual_duplicates=True)
        with patch('sortmedia.core._image_fingerprint', return_value=(0, 0, (1, 2, 3))):
            preview = PlanEvents()
            self.assertEqual(run_job(config, self.state, preview), (1, 1))
            applied = PlanEvents()
            self.assertEqual(run_job(replace(config, operation='copy'), self.state, applied), (1, 1))
        self.assertEqual(preview.files, applied.files)

    def test_reusing_run_id_cannot_replace_existing_history(self):
        from sortmedia.history import RunJournal
        journal = RunJournal(self.state, 'copy', run_id='existing')
        journal.finish()
        original = journal.path.read_bytes()
        with self.assertRaises(FileExistsError):
            RunJournal(self.state, 'move', run_id='existing')
        self.assertEqual(journal.path.read_bytes(), original)
