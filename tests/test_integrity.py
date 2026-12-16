from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from sortmedia import fileops
from sortmedia.config import JobConfig
from sortmedia.core import run_job
from sortmedia.history import RunJournal, file_sha256, list_runs, undo_run
from sortmedia.reporting import QuietReporter


@contextmanager
def cross_device(source):
    rename = fileops._rename_no_replace
    def rename_or_exdev(src, dst):
        if src == source:
            raise OSError(errno.EXDEV, 'simulated different disks')
        return rename(src, dst)
    with patch('sortmedia.fileops._rename_no_replace', side_effect=rename_or_exdev):
        yield


class IntegrityTests(unittest.TestCase):
    def test_verified_copy_preserves_bytes_and_metadata(self) -> None:
        for data in (b'', b'original metadata bytes', b'long' * (1024 * 1024 + 1)):
            with self.subTest(size=len(data)), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'bilde-æ.jpg'; target = root / 'target.jpg'
                source.write_bytes(data); source.chmod(0o440)
                os.utime(source, ns=(1_600_000_000_000_000_000, 1_600_000_000_123_456_789))
                signature = source.stat()
                expected = hashlib.sha256(data).hexdigest()
                result = fileops.copy_no_replace(source, target, expected_digest=expected)
                self.assertEqual(result.digest, expected)
                self.assertEqual(source.read_bytes(), data); self.assertEqual(target.read_bytes(), data)
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o440)
                self.assertEqual(target.stat().st_mtime_ns, signature.st_mtime_ns)
                self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_silent_corruption_and_truncation_are_not_published(self) -> None:
        for payload in (b'xxxxxxxx', b'short', b''):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'source'; target = root / 'target'
                source.write_bytes(b'original')
                with patch('sortmedia.fileops.shutil.copyfileobj', side_effect=lambda src, dst: dst.write(payload)):
                    with self.assertRaisesRegex(fileops.IntegrityError, 'SHA-256 mismatch'):
                        fileops.copy_no_replace(source, target)
                self.assertEqual(source.read_bytes(), b'original'); self.assertFalse(target.exists())
                self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_nonregular_and_symlink_sources_are_rejected(self) -> None:
        for kind in ('fifo', 'symlink'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);source=root/'source';target=root/'target'
                if kind=='fifo':os.mkfifo(source)
                else:
                    actual=root/'actual';actual.write_bytes(b'original');source.symlink_to(actual)
                with self.assertRaises(fileops.IntegrityError):fileops.copy_no_replace(source,target)
                self.assertTrue(os.path.lexists(source));self.assertFalse(target.exists())
                self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_known_hash_mismatch_prevents_publication(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'
            source.write_bytes(b'new version')
            with self.assertRaises(fileops.IntegrityError):
                fileops.copy_no_replace(source, target, expected_digest=hashlib.sha256(b'old version').hexdigest())
            self.assertEqual(source.read_bytes(), b'new version'); self.assertFalse(target.exists())

    def test_same_size_edits_with_coarse_timestamps_still_fail_hash_verification(self) -> None:
        for changed_path in ('source', 'staging'):
            with self.subTest(changed_path=changed_path), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
                signature=fileops._signature;copy=fileops.shutil.copyfileobj
                def coarse(info):
                    value=signature(info)
                    return (*value[:3],0,0)
                def change_source(stream,output):
                    copy(stream,output)
                    if changed_path=='source':source.write_bytes(b'modified')
                def change_staging(staged):
                    if changed_path=='staging':staged.write_bytes(b'corrupt!')
                with patch('sortmedia.fileops._signature',side_effect=coarse),patch('sortmedia.fileops.shutil.copyfileobj',side_effect=change_source):
                    with self.assertRaisesRegex(fileops.IntegrityError,'SHA-256 mismatch'):
                        fileops.copy_no_replace(source,target,before_publish=change_staging)
                self.assertFalse(target.exists())
                self.assertEqual(source.read_bytes(),b'modified' if changed_path=='source' else b'original')

    def test_source_edits_and_identical_replacements_abort_copy(self) -> None:
        for replacement in (False, True):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
                copy = fileops.shutil.copyfileobj
                def changing(stream, output):
                    copy(stream, output)
                    if replacement:
                        changed = root / 'new-source'; changed.write_bytes(b'original'); changed.replace(source)
                    else:
                        source.write_bytes(b'modified')
                with patch('sortmedia.fileops.shutil.copyfileobj', side_effect=changing):
                    with self.assertRaises(fileops.IntegrityError): fileops.copy_no_replace(source, target)
                self.assertEqual(source.read_bytes(), b'original' if replacement else b'modified')
                self.assertFalse(target.exists()); self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_verification_read_failure_keeps_source_and_cleans_staging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            digest = fileops._digest
            def unreadable(stream):
                if stream.writable(): raise OSError(errno.EIO, 'simulated read failure')
                return digest(stream)
            with patch('sortmedia.fileops._digest', side_effect=unreadable):
                with self.assertRaises(OSError): fileops.copy_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'original'); self.assertFalse(target.exists())
            self.assertFalse(list(root.glob('.sortmedia-copy-*')))

    def test_copy_changed_by_publication_callback_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            with self.assertRaises(fileops.IntegrityError):
                fileops.copy_no_replace(source, target, before_publish=lambda staged: staged.write_bytes(b'corrupt!'))
            self.assertEqual(source.read_bytes(), b'original'); self.assertFalse(target.exists())

    def test_post_publication_corruption_is_detected_and_source_retained(self) -> None:
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
                rename = fileops._rename_no_replace
                def corrupt_after_publish(src, dst):
                    if src == source and operation == 'move': raise OSError(errno.EXDEV, 'cross-device')
                    rename(src, dst)
                    if dst == target: target.write_bytes(b'corrupt!')
                action = fileops.copy_no_replace if operation == 'copy' else fileops.move_no_replace
                with patch('sortmedia.fileops._rename_no_replace', side_effect=corrupt_after_publish):
                    with self.assertRaises(fileops.IntegrityError): action(source, target)
                self.assertEqual(source.read_bytes(), b'original'); self.assertEqual(target.read_bytes(), b'corrupt!')

    def test_identical_target_replacement_after_publication_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            rename = fileops._rename_no_replace
            def replace_after_publish(src, dst):
                rename(src, dst)
                replacement = root / 'replacement'; replacement.write_bytes(b'original'); replacement.replace(target)
            with patch('sortmedia.fileops._rename_no_replace', side_effect=replace_after_publish):
                with self.assertRaises(fileops.IntegrityError): fileops.copy_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'original'); self.assertEqual(target.read_bytes(), b'original')

    def test_cross_device_move_never_deletes_source_after_corrupt_transfer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            with cross_device(source), patch('sortmedia.fileops.shutil.copyfileobj', side_effect=lambda src, dst: dst.write(b'bad data')):
                with self.assertRaises(fileops.IntegrityError): fileops.move_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'original'); self.assertFalse(target.exists())

    def test_source_changed_after_verified_publication_is_retained(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            copy = fileops.copy_no_replace
            def modify_after_copy(*args, **kwargs):
                result = copy(*args, **kwargs)
                replacement = root / 'replacement'; replacement.write_bytes(b'new user file'); replacement.replace(source)
                return result
            with cross_device(source), patch('sortmedia.fileops.copy_no_replace', side_effect=modify_after_copy):
                with self.assertRaises(fileops.IntegrityError): fileops.move_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'new user file'); self.assertEqual(target.read_bytes(), b'original')

    def test_final_destination_read_failure_keeps_both_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            verify = fileops._verify_file
            def unreadable(path, *args):
                if path == target: raise PermissionError('destination verification became unreadable')
                return verify(path, *args)
            with cross_device(source), patch('sortmedia.fileops._verify_file', side_effect=unreadable):
                with self.assertRaises(PermissionError): fileops.move_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'original'); self.assertEqual(target.read_bytes(), b'original')

    def test_source_change_during_final_destination_read_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            verify = fileops._verify_file
            def changing(path, *args):
                result = verify(path, *args)
                if path == target: source.write_bytes(b'modified')
                return result
            with cross_device(source), patch('sortmedia.fileops._verify_file', side_effect=changing):
                with self.assertRaises(fileops.IntegrityError): fileops.move_no_replace(source, target)
            self.assertEqual(source.read_bytes(), b'modified'); self.assertEqual(target.read_bytes(), b'original')

    def test_source_change_during_final_verification_with_coarse_timestamps_is_retained(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
            signature=fileops._signature;verify=fileops._verify_file
            def coarse(info):
                value=signature(info)
                return (*value[:3],0,0)
            def changing(path,*args):
                result=verify(path,*args)
                if path==target:source.write_bytes(b'modified')
                return result
            with cross_device(source),patch('sortmedia.fileops._signature',side_effect=coarse),patch('sortmedia.fileops._verify_file',side_effect=changing):
                with self.assertRaises(fileops.IntegrityError):fileops.move_no_replace(source,target)
            self.assertEqual(source.read_bytes(),b'modified');self.assertEqual(target.read_bytes(),b'original')

    def test_sort_uses_previously_computed_hash_and_fails_safely(self) -> None:
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root / 'src'; source.mkdir(); image = source / 'photo.jpg'; image.write_bytes(b'original')
                class SourceChanged(QuietReporter):
                    def event(self, kind, **values):
                        if kind == 'file': image.write_bytes(b'modified')
                with patch('sortmedia.core.metadata_for_files', return_value={image: {}}):
                    with self.assertRaises(fileops.IntegrityError):
                        run_job(JobConfig(source, root / 'out', operation=operation), root / '.sortmedia', SourceChanged())
                self.assertEqual(image.read_bytes(), b'modified'); self.assertFalse(list((root / 'out').rglob('*.jpg')))
                self.assertEqual(list_runs(root / '.sortmedia')[0]['status'], 'failed')

    def test_corrupt_copy_is_not_marked_complete_in_journal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; target = root / 'target'; source.write_bytes(b'original')
            journal = RunJournal(root / '.sortmedia', 'copy')
            with patch('sortmedia.fileops.shutil.copyfileobj', side_effect=lambda src, dst: dst.write(b'corrupt!')):
                with self.assertRaises(fileops.IntegrityError):
                    journal.perform('copy', source, target, file_sha256(source), fileops.copy_no_replace)
            journal.finish('failed')
            run, = list_runs(root / '.sortmedia')
            self.assertEqual(run['status'], 'failed'); self.assertEqual(run['entries'][0]['state'], 'pending')
            self.assertEqual(undo_run(root / '.sortmedia')[1], 0)
            self.assertEqual(source.read_bytes(), b'original'); self.assertFalse(target.exists())

    def test_sort_retains_verified_copy_when_source_changes_after_publication(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'src';source.mkdir();image=source/'photo.jpg';image.write_bytes(b'original')
            rename=fileops._rename_no_replace
            def changed_source(src,dst):
                rename(src,dst)
                image.write_bytes(b'modified')
            with patch('sortmedia.core.metadata_for_files',return_value={image:{}}),patch('sortmedia.fileops._rename_no_replace',side_effect=changed_source):
                with self.assertRaises(fileops.IntegrityError):
                    run_job(JobConfig(source,root/'out',operation='copy'),root/'.sortmedia',QuietReporter())
            target,=list((root/'out').rglob('*.jpg'))
            self.assertEqual(target.read_bytes(),b'original');self.assertEqual(image.read_bytes(),b'modified')
            run,=list_runs(root/'.sortmedia')
            self.assertEqual(run['status'],'failed');self.assertIn('integrity_error',run['entries'][0])
            with self.assertRaisesRegex(ValueError,'source changed after an integrity failure'):
                undo_run(root/'.sortmedia')
            self.assertEqual(target.read_bytes(),b'original')

    def test_post_publication_corrupt_move_remains_failed_and_preserves_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','move');rename=fileops._rename_no_replace
            def corrupt(src,dst):
                if src==source:raise OSError(errno.EXDEV,'different disks')
                rename(src,dst);target.write_bytes(b'corrupt!')
            with patch('sortmedia.fileops._rename_no_replace',side_effect=corrupt):
                with self.assertRaises(fileops.IntegrityError):
                    journal.perform('move',source,target,file_sha256(source),fileops.move_no_replace)
            journal.finish('failed');run,=list_runs(root/'.sortmedia')
            self.assertEqual(run['entries'][0]['state'],'pending');self.assertIn('integrity_error',run['entries'][0])
            self.assertEqual(source.read_bytes(),b'original');self.assertEqual(target.read_bytes(),b'corrupt!')

    def test_real_cross_filesystem_move_and_undo(self) -> None:
        try:
            shared_memory = tempfile.TemporaryDirectory(prefix='sortmedia-integrity-', dir='/dev/shm')
        except OSError as error:
            self.skipTest(f'No writable second filesystem: {error}')
        with shared_memory, tempfile.TemporaryDirectory() as directory:
            root = Path(directory); other = Path(shared_memory.name)
            if root.stat().st_dev == other.stat().st_dev: self.skipTest('Second filesystem has the same device')
            source = root / 'source'; target = other / 'target'; data = b'verify a real disk boundary' * 4096; source.write_bytes(data)
            journal = RunJournal(root / '.sortmedia', 'move')
            journal.perform('move', source, target, file_sha256(source), fileops.move_no_replace); journal.finish()
            self.assertFalse(source.exists()); self.assertEqual(target.read_bytes(), data)
            self.assertEqual(undo_run(root / '.sortmedia')[1], 1)
            self.assertEqual(source.read_bytes(), data); self.assertFalse(target.exists())


if __name__ == '__main__': unittest.main()
