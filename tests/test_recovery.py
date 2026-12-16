import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.cleanup import trash_live_photo_videos
from sortmedia.config import JobConfig
from sortmedia.core import run_job
from sortmedia.fileops import copy_no_replace, move_no_replace
from sortmedia.history import RunJournal, file_sha256, list_runs, undo_run
from sortmedia.normalize import RenamePlan, apply_filename_normalization
from sortmedia.reporting import QuietReporter


class RecoveryTests(unittest.TestCase):
    def child(self, script: str, root: Path, expected: int) -> None:
        environment = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
        result = subprocess.run([sys.executable, '-c', script, str(root)], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr)

    def test_real_process_exit_after_move_before_commit_can_be_recovered(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'old.jpg'; target = root / 'new.jpg'
            source.write_bytes(b'original')
            self.child('''
import os, sys
from pathlib import Path
from sortmedia.history import RunJournal, file_sha256
from sortmedia.fileops import move_no_replace
root = Path(sys.argv[1]); source = root/'old.jpg'; target = root/'new.jpg'
journal = RunJournal(root/'.sortmedia', 'move')
def interrupted(src, dst, **kwargs):
    move_no_replace(src, dst, **kwargs)
    os._exit(23)
journal.perform('move', source, target, file_sha256(source), interrupted)
''', root, 23)
            run, = list_runs(root / '.sortmedia')
            self.assertEqual(run['status'], 'running')
            self.assertEqual(run['entries'][0]['state'], 'pending')
            self.assertFalse(source.exists())
            self.assertEqual(undo_run(root / '.sortmedia')[1], 1)
            self.assertEqual(source.read_bytes(), b'original')
            self.assertFalse(target.exists())

    def test_process_exit_before_copy_publication_cleans_owned_staging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'old.jpg'; source.write_bytes(b'original')
            self.child('''
import os, sys
from pathlib import Path
from sortmedia.history import RunJournal, file_sha256
from sortmedia.fileops import copy_no_replace
root=Path(sys.argv[1]); source=root/'old.jpg'; journal=RunJournal(root/'.sortmedia','copy')
def interrupted(src,dst,before_publish,**kwargs):
    def stop(staged):
        before_publish(staged)
        os._exit(24)
    copy_no_replace(src,dst,before_publish=stop,**kwargs)
journal.perform('copy',source,root/'new.jpg',file_sha256(source),interrupted)
''', root, 24)
            self.assertTrue(list(root.glob('.sortmedia-copy-*')))
            self.assertEqual(undo_run(root / '.sortmedia')[1], 0)
            self.assertFalse(list(root.glob('.sortmedia-copy-*')))
            self.assertEqual(source.read_bytes(), b'original')

    def test_preflight_rejects_changed_file_without_partially_undoing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); journal = RunJournal(root / '.sortmedia', 'copy')
            for name in ('a.jpg', 'b.jpg'):
                path = root / name; path.write_bytes(name.encode())
                journal.add('copy', root / 'source' / name, path, file_sha256(path))
            journal.finish(); (root / 'a.jpg').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'content changed'): undo_run(root / '.sortmedia')
            self.assertTrue((root / 'b.jpg').exists())
            (root / 'a.jpg').write_bytes(b'a.jpg')
            self.assertEqual(undo_run(root / '.sortmedia')[1], 2)

    def test_partial_undo_failure_resumes_without_touching_completed_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); journal=RunJournal(root/'.sortmedia','copy')
            for name in ('a.jpg','b.jpg'):
                path=root/name;path.write_bytes(name.encode())
                journal.add('copy',root/'src'/name,path,file_sha256(path))
            journal.finish()
            def failing(src,dst,**kwargs):
                if src == root/'a.jpg': raise PermissionError('simulated permission race')
                return move_no_replace(src,dst,**kwargs)
            with patch('sortmedia.history.move_no_replace', side_effect=failing):
                with self.assertRaises(PermissionError): undo_run(root/'.sortmedia')
            self.assertFalse((root/'b.jpg').exists())
            (root/'b.jpg').write_bytes(b'new unrelated file')
            self.assertEqual(undo_run(root/'.sortmedia')[1],1)
            self.assertEqual((root/'b.jpg').read_bytes(),b'new unrelated file')

    def test_active_run_cannot_be_undone(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); journal=RunJournal(root/'.sortmedia','copy')
            try:
                with self.assertRaisesRegex(ValueError,'active'): undo_run(root/'.sortmedia')
            finally: journal.finish('failed')

    def test_unknown_identical_destination_is_never_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); source=root/'source';target=root/'target';source.write_bytes(b'same')
            journal=RunJournal(root/'.sortmedia','copy')
            def fail_before_publication(src,dst,**kwargs):
                target.write_bytes(b'same')
                raise FileExistsError('late target')
            with self.assertRaises(FileExistsError):
                journal.perform('copy',source,target,file_sha256(source),fail_before_publication)
            journal.finish('failed')
            self.assertEqual(undo_run(root/'.sortmedia')[1],0)
            self.assertEqual(target.read_bytes(),b'same')

    def test_failed_move_never_deletes_an_existing_hardlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
            target.hardlink_to(source)
            journal=RunJournal(root/'.sortmedia','move')
            with self.assertRaises(FileExistsError):
                journal.perform('move',source,target,file_sha256(source),move_no_replace)
            journal.finish('failed')
            self.assertEqual(undo_run(root/'.sortmedia')[1],0)
            self.assertEqual(source.read_bytes(),b'original');self.assertEqual(target.read_bytes(),b'original')

    def test_brutal_exit_during_undo_can_be_resumed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'old.jpg';target=root/'new.jpg';source.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','move')
            journal.perform('move',source,target,file_sha256(source),move_no_replace);journal.finish()
            self.child(''' 
import os, sys
from pathlib import Path
import sortmedia.history as history
from sortmedia.fileops import move_no_replace
root=Path(sys.argv[1])
def interrupted(src,dst,**kwargs):
    move_no_replace(src,dst,**kwargs)
    os._exit(25)
history.move_no_replace=interrupted
history.undo_run(root/'.sortmedia')
''',root,25)
            self.assertEqual(source.read_bytes(),b'original');self.assertFalse(target.exists())
            self.assertEqual(undo_run(root/'.sortmedia')[1],0)
            self.assertEqual(list_runs(root/'.sortmedia')[0]['undo_status'],'complete')

    def test_cross_device_publication_before_unlink_is_recoverable(self) -> None:
        import errno
        import sortmedia.fileops as fileops
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','move');rename=fileops._rename_no_replace;unlink=Path.unlink
            def cross_device(src,dst):
                if src==source:raise OSError(errno.EXDEV,'cross-device')
                return rename(src,dst)
            def interrupted(path,*args,**kwargs):
                if path==source:raise KeyboardInterrupt()
                return unlink(path,*args,**kwargs)
            with patch('sortmedia.fileops._rename_no_replace',side_effect=cross_device),patch('pathlib.Path.unlink',new=interrupted):
                with self.assertRaises(KeyboardInterrupt):
                    journal.perform('move',source,target,file_sha256(source),move_no_replace)
            journal.finish('failed')
            self.assertEqual(source.read_bytes(),b'original');self.assertEqual(target.read_bytes(),b'original')
            self.assertEqual(undo_run(root/'.sortmedia')[1],1)
            self.assertEqual(source.read_bytes(),b'original');self.assertFalse(target.exists())

    def test_normalization_process_exit_recovers_staged_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'old.jpg';source.write_bytes(b'original')
            self.child('''
import os,sys
from pathlib import Path
from sortmedia.normalize import RenamePlan,apply_filename_normalization
root=Path(sys.argv[1])
def stop(stage,current,total):
    if stage=='Preparing renames':os._exit(26)
apply_filename_normalization(root,[RenamePlan(root/'old.jpg',root/'new.jpg','test')],stop)
''',root,26)
            self.assertFalse(source.exists());self.assertTrue(list(root.glob('.sortmedia-rename-*')))
            self.assertEqual(undo_run(root/'.sortmedia')[1],1)
            self.assertEqual(source.read_bytes(),b'original');self.assertFalse(list(root.glob('.sortmedia-rename-*')))

    def test_recovery_leaves_foreign_identical_target_untouched_after_publish_callback(self) -> None:
        from sortmedia.fileops import copy_no_replace
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'same')
            journal=RunJournal(root/'.sortmedia','copy')
            def collision(src,dst,before_publish,**kwargs):
                def late(staged):
                    before_publish(staged)
                    target.write_bytes(b'same')
                copy_no_replace(src,dst,before_publish=late,**kwargs)
            with self.assertRaises(FileExistsError):journal.perform('copy',source,target,file_sha256(source),collision)
            journal.finish('failed');self.assertEqual(undo_run(root/'.sortmedia')[1],0)
            self.assertEqual(target.read_bytes(),b'same')

    def test_failed_sort_keeps_previous_groups_undoable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); source=root/'src';source.mkdir()
            originals=[source/'a.jpg',source/'b.jpg']
            for path in originals:path.write_bytes(path.name.encode())
            def fail_second(src,dst,**kwargs):
                if src.name=='b.jpg':raise OSError('simulated full disk')
                copy_no_replace(src,dst,**kwargs)
            with patch('sortmedia.core.metadata_for_files',return_value={p:{} for p in originals}),patch('sortmedia.core.copy_no_replace',side_effect=fail_second):
                with self.assertRaises(OSError):run_job(JobConfig(source,root/'out',operation='copy'),root/'.sortmedia',QuietReporter())
            self.assertEqual(list_runs(root/'.sortmedia')[0]['status'],'failed')
            self.assertEqual(undo_run(root/'.sortmedia')[1],1)
            self.assertFalse(list((root/'out').rglob('*.jpg')))
            for path in originals:self.assertEqual(path.read_bytes(),path.name.encode())

    def test_normalization_swap_and_undo_record_all_staging_moves(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); a=root/'a.jpg';b=root/'b.jpg';a.write_bytes(b'a');b.write_bytes(b'b')
            run_id,count=apply_filename_normalization(root,[RenamePlan(a,b,'test'),RenamePlan(b,a,'test')])
            self.assertEqual(count,2); self.assertEqual(a.read_bytes(),b'b'); self.assertEqual(b.read_bytes(),b'a')
            self.assertEqual(undo_run(root/'.sortmedia',run_id)[1],4)
            self.assertEqual(a.read_bytes(),b'a');self.assertEqual(b.read_bytes(),b'b')

    def test_legacy_completed_journal_remains_undoable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';target.write_bytes(b'original')
            history=root/'.sortmedia/history';history.mkdir(parents=True)
            (history/'old.json').write_text(json.dumps({'run_id':'old','status':'complete','entries':[{'operation':'move','source':str(source),'destination':str(target),'sha256':file_sha256(target)}]}))
            self.assertEqual(undo_run(root/'.sortmedia','old')[1],1)
            self.assertEqual(source.read_bytes(),b'original')

    def test_journal_write_failure_prevents_file_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','move')
            try:
                with patch.object(journal,'_save',side_effect=OSError('simulated full journal disk')):
                    with self.assertRaises(OSError):
                        journal.perform('move',source,target,file_sha256(source),move_no_replace)
            finally:journal.close()
            self.assertEqual(source.read_bytes(),b'original');self.assertFalse(target.exists())
            self.assertEqual(list_runs(root/'.sortmedia')[0]['entries'],[])

    def test_process_exit_after_copy_undo_unlink_is_resumable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);target=root/'target';target.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','copy')
            journal.add('copy',root/'source',target,file_sha256(target));journal.finish()
            self.child('''
import os,sys
from pathlib import Path
from sortmedia.history import undo_run
root=Path(sys.argv[1]);original_unlink=Path.unlink
def stop(path,*args,**kwargs):
    result=original_unlink(path,*args,**kwargs)
    if path.name.startswith('.sortmedia-undo-'):os._exit(27)
    return result
Path.unlink=stop
undo_run(root/'.sortmedia')
''',root,27)
            self.assertFalse(target.exists())
            self.assertEqual(undo_run(root/'.sortmedia')[1],0)
            self.assertEqual(list_runs(root/'.sortmedia')[0]['undo_status'],'complete')

    def test_pending_cross_device_move_refuses_changed_original(self) -> None:
        import errno
        import sortmedia.fileops as fileops
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';target=root/'target';source.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','move');rename=fileops._rename_no_replace;unlink=Path.unlink
            def cross_device(src,dst):
                if src==source:raise OSError(errno.EXDEV,'cross-device')
                return rename(src,dst)
            def interrupted(path,*args,**kwargs):
                if path==source:raise KeyboardInterrupt()
                return unlink(path,*args,**kwargs)
            with patch('sortmedia.fileops._rename_no_replace',side_effect=cross_device),patch('pathlib.Path.unlink',new=interrupted):
                with self.assertRaises(KeyboardInterrupt):
                    journal.perform('move',source,target,file_sha256(source),move_no_replace)
            journal.finish('failed');source.write_bytes(b'new source content')
            with self.assertRaisesRegex(ValueError,'occupied'):undo_run(root/'.sortmedia')
            self.assertEqual(target.read_bytes(),b'original');self.assertEqual(source.read_bytes(),b'new source content')

    def test_copy_undo_preserves_a_replacement_racing_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);target=root/'target';target.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','copy')
            journal.add('copy',root/'source',target,file_sha256(target));journal.finish()
            def replace_before_claim(src,dst,**kwargs):
                if src == target:
                    target.unlink();target.write_bytes(b'foreign replacement')
                move_no_replace(src,dst,**kwargs)
            with patch('sortmedia.history.move_no_replace',side_effect=replace_before_claim):
                with self.assertRaisesRegex(ValueError,'changed during removal'):undo_run(root/'.sortmedia')
            self.assertEqual(target.read_bytes(),b'foreign replacement')

    def test_process_exit_after_removal_claim_preserves_new_occupants_on_retry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);target=root/'target';target.write_bytes(b'original')
            journal=RunJournal(root/'.sortmedia','copy')
            journal.add('copy',root/'source',target,file_sha256(target));journal.finish()
            self.child('''
import os,sys
from pathlib import Path
import sortmedia.history as history
from sortmedia.fileops import move_no_replace
root=Path(sys.argv[1])
def interrupted(src,dst,**kwargs):
    move_no_replace(src,dst,**kwargs)
    os._exit(28)
history.move_no_replace=interrupted
history.undo_run(root/'.sortmedia')
''',root,28)
            self.assertFalse(target.exists());target.write_bytes(b'new occupant')
            self.assertEqual(undo_run(root/'.sortmedia')[1],1)
            self.assertEqual(target.read_bytes(),b'new occupant')
            self.assertFalse(list(root.glob('.sortmedia-undo-*')))

    def test_cleanup_interrupt_keeps_trash_recoverable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);video=root/'video.MOV';video.write_bytes(b'video')
            def interrupt(src,dst,**kwargs):
                move_no_replace(src,dst,**kwargs)
                raise KeyboardInterrupt()
            with patch('sortmedia.cleanup.move_no_replace',side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):trash_live_photo_videos(root,[video])
            self.assertFalse(video.exists())
            self.assertEqual(undo_run(root/'.sortmedia')[1],1)
            self.assertEqual(video.read_bytes(),b'video')


if __name__=='__main__':unittest.main()
