"""Exercise contention and process-exit release using actual flock locks."""
from dataclasses import replace
import contextlib
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.cleanup import purge_trash, scan_live_photo_videos, trash_live_photo_videos
from sortmedia.cli import main
from sortmedia.config import JobConfig
from sortmedia.core import execute_job_plan, plan_job, run_job
from sortmedia.fileops import copy_no_replace
from sortmedia.history import RunJournal, file_sha256, undo_run
from sortmedia.locking import DirectoryBusyError, lock_directories
from sortmedia.normalize import apply_filename_normalization, plan_filename_normalization
from sortmedia.reporting import QuietReporter


HOLD = '''
import json, sys
from pathlib import Path
from sortmedia.locking import lock_directories
with lock_directories([Path(p) for p in json.loads(sys.argv[1])]):
    print('ready', flush=True)
    sys.stdin.read(1)
'''
JOB = '''
import sys
from pathlib import Path
from sortmedia import core
from sortmedia.config import JobConfig
from sortmedia.reporting import QuietReporter
root = Path(sys.argv[1])
phase = sys.argv[2]
def pause():
    print('ready', flush=True)
    sys.stdin.read(1)
def metadata(paths):
    if phase == 'metadata': pause()
    return {p: {'DateTimeOriginal': '2024:01:02 03:04:05'} for p in paths}
core.metadata_for_files = metadata
copy = core.copy_no_replace
def transfer(*args, **kwargs):
    if phase == 'transfer': pause()
    if phase == 'rollback' and args[0].suffix == '.xmp':
        raise OSError('second companion failed')
    return copy(*args, **kwargs)
core.copy_no_replace = transfer
rollback = core._rollback_group
def rollback_group(*args, **kwargs):
    pause()
    return rollback(*args, **kwargs)
if phase == 'rollback': core._rollback_group = rollback_group
try:
    core.run_job(JobConfig(root/'first', root/'archive', operation='copy'), reporter=QuietReporter())
except OSError:
    if phase != 'rollback': raise
'''


class DirectoryLockingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'second'
        self.source.mkdir()
        self.photo = self.source / 'second.jpg'
        self.photo.write_bytes(b'second image')
        first = self.root / 'first'
        first.mkdir()
        (first / 'first.jpg').write_bytes(b'first image')
        self.target = self.root / 'archive'
        self.state = self.root / 'second-state/.sortmedia'
        self.config = JobConfig(self.source, self.target, operation='copy')

    def child(self, script, *args):
        environment = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
        process = subprocess.Popen([sys.executable, '-u', '-c', script, *map(str, args)],
                                   env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        def cleanup():
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)
        self.addCleanup(cleanup)
        ready, _, _ = select.select([process.stdout], [], [], 10)
        self.assertTrue(ready, 'Child did not reach its lock barrier')
        line = process.stdout.readline()
        if line != 'ready\n':
            _, error = process.communicate(timeout=10)
            self.fail(f'Child failed before barrier: {line} {error}')
        return process

    def holder(self, *roots):
        return self.child(HOLD, json.dumps([str(p) for p in roots]))

    def finish(self, process):
        _, error = process.communicate('x', timeout=10)
        self.assertEqual(process.returncode, 0, error)

    def metadata(self, paths):
        return {p: {'DateTimeOriginal': '2024:01:02 03:04:05'} for p in paths}

    def test_actual_job_blocks_same_target_before_metadata_for_all_modes(self):
        process = self.child(JOB, self.root, 'metadata')
        for operation in ('preview', 'copy', 'move'):
            with self.subTest(operation=operation), patch('sortmedia.core.metadata_for_files') as reader:
                with self.assertRaisesRegex(DirectoryBusyError, 'Another Sortmedia job'):
                    run_job(replace(self.config, operation=operation), self.state, QuietReporter())
                reader.assert_not_called()
        self.assertEqual(self.photo.read_bytes(), b'second image')
        self.assertFalse(self.target.exists())
        self.assertFalse(self.state.exists())
        self.finish(process)
        # The completed first job releases its lock and the second can proceed.
        with patch('sortmedia.core.metadata_for_files', side_effect=self.metadata):
            self.assertEqual(run_job(self.config, self.state, QuietReporter()), (1, 0))
        self.assertEqual(len(list(self.target.rglob('*.jpg'))), 2)

    def test_actual_job_keeps_lock_during_transfer(self):
        process = self.child(JOB, self.root, 'transfer')
        with self.assertRaises(DirectoryBusyError):
            with lock_directories([self.target]):
                self.fail('Transfer did not hold the target lock')
        self.assertFalse(self.state.exists())
        self.finish(process)
        with lock_directories([self.target]):
            pass

    def test_symlink_aliases_and_missing_parent_child_targets_conflict(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        process = self.holder(self.target)
        for target in (alias/'archive', self.target/'not-created', self.root):
            with self.subTest(target=target), self.assertRaises(DirectoryBusyError):
                with lock_directories([target]):
                    pass
        self.assertFalse(self.target.exists())
        self.finish(process)
        process = self.holder(self.target/'not-created')
        with self.assertRaises(DirectoryBusyError):
            with lock_directories([self.target]):
                pass
        self.finish(process)

    def test_sibling_targets_can_run_concurrently(self):
        process = self.holder(self.target/'one')
        with lock_directories([self.target/'two']):
            self.assertFalse(self.target.exists())
        self.finish(process)

    def test_killed_job_releases_lock_without_stale_lock_cleanup(self):
        process = self.child(JOB, self.root, 'metadata')
        process.kill()
        process.communicate(timeout=10)
        self.assertFalse(self.target.exists())
        with patch('sortmedia.core.metadata_for_files', side_effect=self.metadata):
            self.assertEqual(run_job(self.config, self.state, QuietReporter()), (1, 0))

    def test_metadata_and_transfer_errors_release_all_job_locks(self):
        with patch('sortmedia.core.metadata_for_files', side_effect=RuntimeError('metadata failure')):
            with self.assertRaisesRegex(RuntimeError, 'metadata failure'):
                run_job(self.config, self.state, QuietReporter())
        with lock_directories([self.target]):
            pass
        with patch('sortmedia.core.metadata_for_files', side_effect=self.metadata), patch('sortmedia.core.copy_no_replace', side_effect=OSError('transfer failure')):
            with self.assertRaisesRegex(OSError, 'transfer failure'):
                run_job(self.config, self.state, QuietReporter())
        with lock_directories([self.target]):
            pass
        self.assertTrue(self.photo.exists())

    def test_standalone_planning_and_execution_cannot_bypass_lock(self):
        with patch('sortmedia.core.metadata_for_files', side_effect=self.metadata):
            plan = plan_job(self.config, self.state, QuietReporter())
        process = self.holder(self.target)
        with patch('sortmedia.core.validate_job_plan') as validate:
            with self.assertRaises(DirectoryBusyError):
                execute_job_plan(plan, QuietReporter())
            validate.assert_not_called()
        with patch('sortmedia.core.metadata_for_files') as reader:
            with self.assertRaises(DirectoryBusyError):
                plan_job(self.config, self.state, QuietReporter())
            reader.assert_not_called()
        self.assertFalse(self.state.exists())
        self.finish(process)

    def test_maintenance_and_trash_purge_respect_target_lock(self):
        trash = self.target / '.sortmedia/trash/old/video.mov'
        trash.parent.mkdir(parents=True)
        trash.write_bytes(b'keep trash')
        process = self.holder(self.target)
        operations = (
            lambda: plan_filename_normalization(self.target, self.config),
            lambda: apply_filename_normalization(self.target, []),
            lambda: scan_live_photo_videos(self.target),
            lambda: trash_live_photo_videos(self.target, []),
            lambda: purge_trash(self.target),
        )
        for operation in operations:
            with self.subTest(operation=operation), self.assertRaises(DirectoryBusyError):
                operation()
        self.assertEqual(trash.read_bytes(), b'keep trash')
        self.assertFalse((self.target / '.sortmedia/history').exists())
        self.finish(process)

    def test_undo_respects_directory_lock_in_addition_to_run_lock(self):
        self.target.mkdir()
        destination = self.target / 'copied.jpg'
        copy_no_replace(self.photo, destination)
        journal = RunJournal(self.state, 'copy')
        journal.add('copy', self.photo, destination, file_sha256(self.photo))
        journal.finish()
        original_history = journal.path.read_bytes()
        process = self.holder(self.target)
        with self.assertRaises(DirectoryBusyError):
            undo_run(self.state)
        self.assertEqual(journal.path.read_bytes(), original_history)
        self.assertEqual(destination.read_bytes(), b'second image')
        self.finish(process)
        self.assertEqual(undo_run(self.state)[1], 1)

    def test_cli_reports_contention_in_quiet_and_json_modes(self):
        process = self.holder(self.target)
        for mode in ('--quiet', '--json'):
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                result = main(['--folder', str(self.source), '--destination', str(self.target), '--copy', mode])
            self.assertEqual(result, 1)
            if mode == '--json':
                events = [json.loads(line) for line in output.getvalue().splitlines()]
                self.assertEqual([event['event'] for event in events], ['error'])
                self.assertIn('Another Sortmedia job', events[0]['message'])
            else:
                self.assertIn('Another Sortmedia job', errors.getvalue())
        self.assertFalse(self.target.exists())
        self.assertFalse((self.source / '.sortmedia').exists())
        self.finish(process)

    def test_partial_multi_root_acquisition_is_released_on_contention(self):
        process = self.holder(self.root/'z-busy')
        with self.assertRaises(DirectoryBusyError):
            with lock_directories([self.root/'a-free', self.root/'z-busy']):
                pass
        with lock_directories([self.root/'a-free']):
            pass
        self.finish(process)

    def test_failed_group_keeps_lock_until_rollback_finishes(self):
        (self.root / 'first/first.xmp').write_bytes(b'edit')
        process = self.child(JOB, self.root, 'rollback')
        with self.assertRaises(DirectoryBusyError):
            with lock_directories([self.target]):
                pass
        self.finish(process)
        self.assertFalse(list(self.target.rglob('*.jpg')))
        self.assertEqual((self.root / 'first/first.jpg').read_bytes(), b'first image')
        with lock_directories([self.target]):
            pass

    def test_move_source_and_live_photo_trash_are_also_locked(self):
        for config, busy in (
            (replace(self.config, operation='move'), self.source),
            (replace(self.config, live_photo_videos='trash'), self.state/'trash'),
        ):
            process = self.holder(busy)
            with self.subTest(busy=busy), patch('sortmedia.core.metadata_for_files') as reader:
                with self.assertRaises(DirectoryBusyError):
                    run_job(config, self.state, QuietReporter())
                reader.assert_not_called()
            self.finish(process)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.state.exists())

    def test_lock_registry_cannot_be_redirected_through_symlinks(self):
        registry = self.root / 'registry-alias'
        registry.symlink_to(self.source, target_is_directory=True)
        with patch('sortmedia.locking.LOCK_DIRECTORY', registry):
            with self.assertRaises(OSError):
                with lock_directories([self.target]):
                    pass
        self.assertEqual(list(self.source.iterdir()), [self.photo])
        self.assertFalse(self.target.exists())
