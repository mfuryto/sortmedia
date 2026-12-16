from concurrent.futures import ThreadPoolExecutor
import errno
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sortmedia import fileops
from sortmedia.cleanup import trash_live_photo_videos
from sortmedia.config import JobConfig
from sortmedia.core import run_job
from sortmedia.history import RunJournal, file_sha256, list_runs, undo_run
from sortmedia.normalize import RenamePlan, apply_filename_normalization
from sortmedia.reporting import QuietReporter


class FileOperationTests(unittest.TestCase):
    def test_copy_and_move_refuse_existing_file_directory_and_symlinks(self) -> None:
        for operation in (fileops.copy_no_replace, fileops.move_no_replace):
            for kind in ('file', 'directory', 'symlink', 'dangling'):
                with self.subTest(operation=operation.__name__, kind=kind), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    source, target, other = root / 'source', root / 'target', root / 'other'
                    source.write_bytes(b'original')
                    other.write_bytes(b'existing')
                    if kind == 'file': target.write_bytes(b'existing')
                    elif kind == 'directory': target.mkdir()
                    else: target.symlink_to(other if kind == 'symlink' else root / 'missing')
                    with self.assertRaises(FileExistsError): operation(source, target)
                    self.assertEqual(source.read_bytes(), b'original')
                    self.assertEqual(other.read_bytes(), b'existing')
                    if kind == 'file': self.assertEqual(target.read_bytes(), b'existing')
                    elif kind == 'directory': self.assertTrue(target.is_dir())
                    else: self.assertTrue(target.is_symlink())
                    self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_late_destination_during_copy_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'
            source.write_bytes(b'original')
            copy = fileops.shutil.copyfileobj
            def late_file(stream, output):
                copy(stream, output)
                target.write_bytes(b'late file')
            with patch('sortmedia.fileops.shutil.copyfileobj', side_effect=late_file):
                with self.assertRaises(FileExistsError): fileops.copy_no_replace(source, target)
            self.assertEqual(target.read_bytes(), b'late file')
            self.assertEqual(source.read_bytes(), b'original')
            self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_failed_copy_removes_only_its_partial_staging_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'
            source.write_bytes(b'original')
            def disk_full(stream, output):
                output.write(b'partial')
                raise OSError(errno.ENOSPC, 'simulated full disk')
            with patch('sortmedia.fileops.shutil.copyfileobj', side_effect=disk_full):
                with self.assertRaises(OSError): fileops.copy_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'original')
            self.assertFalse(target.exists())
            self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_cross_device_move_and_collision(self) -> None:
        for occupied in (False, True):
            with self.subTest(occupied=occupied), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'source'; target = root / 'target'
                source.write_bytes(b'original')
                rename = fileops._rename_no_replace
                def cross_device(src, dst):
                    if src == source:
                        if occupied: target.write_bytes(b'concurrent file')
                        raise OSError(errno.EXDEV, 'simulated cross-device move')
                    return rename(src, dst)
                with patch('sortmedia.fileops._rename_no_replace', side_effect=cross_device):
                    if occupied:
                        with self.assertRaises(FileExistsError): fileops.move_no_replace(source, target)
                        self.assertEqual(source.read_bytes(), b'original')
                        self.assertEqual(target.read_bytes(), b'concurrent file')
                    else:
                        fileops.move_no_replace(source, target)
                        self.assertFalse(source.exists())
                        self.assertEqual(target.read_bytes(), b'original')

    def test_cross_device_copy_failure_preserves_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'
            source.write_bytes(b'original')
            def disk_full(stream, output):
                output.write(b'partial')
                raise OSError(errno.ENOSPC, 'simulated full disk')
            with patch('sortmedia.fileops._rename_no_replace', side_effect=OSError(errno.EXDEV, 'cross-device')), patch('sortmedia.fileops.shutil.copyfileobj', side_effect=disk_full):
                with self.assertRaises(OSError): fileops.move_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'original')
            self.assertFalse(target.exists())
            self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_concurrent_moves_have_exactly_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); target = root / 'target'
            sources = [root / 'one', root / 'two']
            for source in sources: source.write_bytes(source.name.encode())
            def publish(source):
                try:
                    fileops.move_no_replace(source, target)
                    return source
                except FileExistsError:
                    return None
            with ThreadPoolExecutor(max_workers=2) as executor:
                winners = [source for source in executor.map(publish, sources) if source]
            self.assertEqual(len(winners), 1)
            self.assertEqual(target.read_bytes(), winners[0].name.encode())
            loser, = [source for source in sources if source != winners[0]]
            self.assertEqual(loser.read_bytes(), loser.name.encode())

    def test_unsupported_atomic_rename_fails_without_unsafe_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'
            source.write_bytes(b'original')
            with patch('sortmedia.fileops._renameat2', None):
                for operation in (fileops.move_no_replace, fileops.copy_no_replace):
                    with self.assertRaises(OSError): operation(source, target)
            self.assertEqual(source.read_bytes(), b'original')
            self.assertFalse(target.exists())
            self.assertFalse(list(root.glob('.sortmedia-copy-*')))


class WorkflowOverwriteTests(unittest.TestCase):
    def test_sort_refuses_late_target_in_all_duplicate_modes(self) -> None:
        for operation in ('copy', 'move'):
            for duplicates in ('hash', 'rename', 'skip'):
                with self.subTest(operation=operation, duplicates=duplicates), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory); source = root / 'incoming'; source.mkdir()
                    image = source / 'photo.jpg'; image.write_bytes(b'original')
                    class LateTarget(QuietReporter):
                        def event(self, kind, **values):
                            if kind == 'file':
                                target = Path(values['destination']); target.parent.mkdir(parents=True, exist_ok=True)
                                target.write_bytes(b'concurrent file')
                    config = JobConfig(source, root / 'archive', operation=operation, duplicates=duplicates)
                    with patch('sortmedia.core.metadata_for_files', return_value={image: {}}):
                        with self.assertRaises(FileExistsError): run_job(config, root / '.sortmedia', LateTarget())
                    self.assertEqual(image.read_bytes(), b'original')
                    self.assertEqual(next((root / 'archive').rglob('*.jpg')).read_bytes(), b'concurrent file')
                    self.assertEqual(list_runs(root / '.sortmedia')[0]['status'], 'failed')

    def test_normalization_restores_source_after_late_collision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'old.jpg'; target = root / 'new.jpg'
            source.write_bytes(b'original')
            def late_target(stage, current, total):
                if stage == 'Preparing renames': target.write_bytes(b'concurrent file')
            with self.assertRaises(FileExistsError):
                apply_filename_normalization(root, [RenamePlan(source, target, 'test')], late_target)
            self.assertEqual(source.read_bytes(), b'original')
            self.assertEqual(target.read_bytes(), b'concurrent file')
            self.assertFalse(list(root.glob('.sortmedia-rename-*')))

    def test_rollback_never_replaces_a_reoccupied_source_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'old.jpg'; target = root / 'new.jpg'
            source.write_bytes(b'original')
            def late_files(stage, current, total):
                if stage == 'Preparing renames':
                    source.write_bytes(b'new source occupant'); target.write_bytes(b'new target occupant')
            with self.assertRaises(FileExistsError):
                apply_filename_normalization(root, [RenamePlan(source, target, 'test')], late_files)
            self.assertEqual(source.read_bytes(), b'new source occupant')
            self.assertEqual(target.read_bytes(), b'new target occupant')
            staging, = root.glob('.sortmedia-rename-*')
            self.assertEqual(staging.read_bytes(), b'original')

    def test_normalization_rolls_back_completed_and_staged_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); originals = [root / 'old-one.jpg', root / 'old-two.jpg']
            targets = [root / 'new-one.jpg', root / 'new-two.jpg']
            for source in originals: source.write_bytes(source.name.encode())
            def late_target(stage, current, total):
                if stage == 'Renaming files' and current == 3:
                    targets[1].write_bytes(b'concurrent file')
            with self.assertRaises(FileExistsError):
                apply_filename_normalization(root, [RenamePlan(src, dst, 'test') for src, dst in zip(originals, targets)], late_target)
            for source in originals: self.assertEqual(source.read_bytes(), source.name.encode())
            self.assertFalse(targets[0].exists())
            self.assertEqual(targets[1].read_bytes(), b'concurrent file')
            self.assertFalse(list(root.glob('.sortmedia-rename-*')))

    def test_sort_rollback_preserves_a_late_source_occupant(self) -> None:
        from sortmedia.core import PlannedFile, _rollback_group
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'original.jpg'; target = root / 'moved.jpg'
            target.write_bytes(b'original')
            planned = PlannedFile(source, target, 'test')
            def late_source(src, dst, **kwargs):
                source.write_bytes(b'concurrent file')
                fileops.move_no_replace(src, dst, **kwargs)
            with patch('sortmedia.core.move_no_replace', side_effect=late_source):
                _rollback_group([(planned, target, file_sha256(target))], 'move')
            self.assertEqual(source.read_bytes(), b'concurrent file')
            self.assertEqual(target.read_bytes(), b'original')

    def test_undo_refuses_a_source_created_after_its_precheck(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'old.jpg'; target = root / 'new.jpg'
            target.write_bytes(b'original')
            journal = RunJournal(root / '.sortmedia', 'move')
            journal.add('move', source, target, file_sha256(target)); journal.finish()
            def late_source(src, dst, **kwargs):
                source.write_bytes(b'concurrent file')
                fileops.move_no_replace(src, dst, **kwargs)
            with patch('sortmedia.history.move_no_replace', side_effect=late_source):
                with self.assertRaises(FileExistsError): undo_run(root / '.sortmedia')
            self.assertEqual(source.read_bytes(), b'concurrent file')
            self.assertEqual(target.read_bytes(), b'original')

    def test_sort_trash_preserves_relative_paths_and_can_be_undone(self) -> None:
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'incoming'; source.mkdir(); metadata = {}; originals = {}
                for folder in ('one', 'two/deep'):
                    album = source / folder; album.mkdir(parents=True)
                    for extension in ('HEIC', 'MOV'):
                        path = album / ('IMG_1000.' + extension)
                        originals[path] = (folder + extension).encode(); path.write_bytes(originals[path])
                        metadata[path] = {'ContentIdentifier': folder, 'DateTimeOriginal': '2024:01:02 03:04:05'}
                state = root / '.sortmedia'
                config = JobConfig(source, root / 'archive', operation=operation, recursive=True, live_photo_videos='trash')
                with patch('sortmedia.core.metadata_for_files', return_value=metadata):
                    run_job(config, state, QuietReporter())
                run, = list_runs(state)
                for path, content in originals.items():
                    if path.suffix == '.MOV':
                        self.assertFalse(path.exists())
                        self.assertEqual((state / 'trash' / run['run_id'] / path.relative_to(source)).read_bytes(), content)
                self.assertEqual(len({entry['destination'] for entry in run['entries']}), len(run['entries']))
                undo_run(state)
                for path, content in originals.items(): self.assertEqual(path.read_bytes(), content)

    def test_sort_and_cleanup_trash_refuse_late_occupants(self) -> None:
        for workflow in ('sort', 'cleanup'):
            with self.subTest(workflow=workflow), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); image = root / 'IMG.HEIC'; video = root / 'IMG.MOV'
                image.write_bytes(b'image'); video.write_bytes(b'video'); targets = []
                def late_trash(source, destination, **kwargs):
                    if 'trash' in destination.parts:
                        destination.write_bytes(b'concurrent file'); targets.append(destination)
                    fileops.move_no_replace(source, destination, **kwargs)
                if workflow == 'sort':
                    metadata = {path: {'ContentIdentifier': 'pair', 'DateTimeOriginal': '2024:01:02 03:04:05'} for path in (image, video)}
                    with patch('sortmedia.core.metadata_for_files', return_value=metadata), patch('sortmedia.core.move_no_replace', side_effect=late_trash):
                        with self.assertRaises(FileExistsError):
                            run_job(JobConfig(root, root / 'archive', operation='copy', live_photo_videos='trash'), root / '.sortmedia', QuietReporter())
                else:
                    with patch('sortmedia.cleanup.move_no_replace', side_effect=late_trash):
                        with self.assertRaises(FileExistsError): trash_live_photo_videos(root, [video])
                self.assertEqual(video.read_bytes(), b'video')
                self.assertEqual(targets[0].read_bytes(), b'concurrent file')


if __name__ == '__main__':
    unittest.main()
