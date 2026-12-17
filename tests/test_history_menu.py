from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.cli import interactive_menu
from sortmedia.fileops import copy_no_replace, move_no_replace
from sortmedia.history import RunJournal, file_sha256, undo_run, preview_undo
from sortmedia.history_browser import history_catalog
from sortmedia.journal_store import read, save


class HistoryMenuTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.state=self.root/'.sortmedia'

    def run_record(self, identifier='20260101-run', operation='copy', count=1, status='complete', purpose=None):
        journal=RunJournal(self.state,operation,run_id=identifier,purpose=purpose)
        sources,targets=[],[]
        for index in range(count):
            source=self.root/f'{identifier}-source-{index}.jpg'
            target=self.root/f'{identifier}-target-{index}.jpg'
            source.write_bytes(f'original {identifier} {index}'.encode())
            journal.perform(operation,source,target,file_sha256(source),copy_no_replace if operation=='copy' else move_no_replace)
            sources.append(source);targets.append(target)
        journal.finish(status)
        return sources,targets

    def menu(self, answers):
        values=iter(['8',*answers,'q'])
        output=io.StringIO()
        with redirect_stdout(output):
            result=interactive_menu(self.root,lambda _:next(values))
        self.assertEqual(result,0)
        return output.getvalue()

    def test_empty_history_no_config_or_directories_created(self):
        output=self.menu([])
        self.assertIn('No recorded runs',output)
        self.assertFalse(self.state.exists())
        self.assertFalse((self.root/'.sortmedia.toml').exists())

    def test_list_details_and_back_do_not_modify_journal_or_media(self):
        sources,targets=self.run_record()
        path=self.state/'history'/'20260101-run.sqlite3'
        before=path.read_bytes()
        output=self.menu(['1','b','q'])
        self.assertIn('Copy files',output)
        self.assertIn(str(sources[0]),output)
        self.assertIn(str(targets[0]),output)
        self.assertIn('1 applied',output)
        self.assertEqual(path.read_bytes(),before)
        self.assertTrue(targets[0].exists())

    def test_select_older_run_not_latest(self):
        old_sources,old_targets=self.run_record('20260101-old')
        _,new_targets=self.run_record('20260102-new')
        output=self.menu(['2','u','UNDO 20260101-old','q'])
        self.assertIn('Undone: 20260101-old',output)
        self.assertFalse(old_targets[0].exists())
        self.assertTrue(new_targets[0].exists())
        self.assertTrue(old_sources[0].exists())

    def test_cancel_wrong_confirmation_leaves_everything(self):
        _,targets=self.run_record()
        output=self.menu(['1','u','UNDO','q'])
        self.assertIn('Undo cancelled',output)
        self.assertTrue(targets[0].exists())

    def test_move_undo_preview_and_restore(self):
        sources,targets=self.run_record(operation='move')
        output=self.menu(['1','u','UNDO 20260101-run','q'])
        self.assertIn('1 move(s) restored',output)
        self.assertTrue(sources[0].exists())
        self.assertFalse(targets[0].exists())

    def test_modified_destination_blocks_before_confirmation(self):
        _,targets=self.run_record()
        targets[0].write_bytes(b'edited')
        output=self.menu(['1','u','q'])
        self.assertIn('content changed',output)
        self.assertEqual(targets[0].read_bytes(),b'edited')

    def test_destination_change_during_confirmation_revalidated(self):
        _,targets=self.run_record()
        answers=iter(['8','1','u','UNDO 20260101-run','q','q'])
        def answer(prompt):
            if prompt.startswith('Type UNDO'):targets[0].write_bytes(b'edited after preview')
            return next(answers)
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(interactive_menu(self.root,answer),0)
        self.assertIn('content changed',output.getvalue())
        self.assertTrue(targets[0].exists())

    def test_journal_change_during_confirmation_blocks_undo(self):
        _,targets=self.run_record()
        answers=iter(['8','1','u','UNDO 20260101-run','q','q'])
        def answer(prompt):
            if prompt.startswith('Type UNDO'):
                path=self.state/'history'/'20260101-run.sqlite3'
                data=read(path);data['status']='failed';save(path,data);data.close()
            return next(answers)
        with redirect_stdout(io.StringIO()) as output:
            interactive_menu(self.root,answer)
        self.assertIn('changed after preview',output.getvalue())
        self.assertTrue(targets[0].exists())

    def test_failed_and_interrupted_runs_remain_recoverable(self):
        for status in ('failed','running'):
            identifier=f'20260101-{status}'
            sources,targets=self.run_record(identifier,operation='move',status=status)
            output=self.menu(['1','u',f'UNDO {identifier}','q'])
            self.assertIn('Undone:',output)
            self.assertTrue(sources[0].exists())
            self.assertFalse(targets[0].exists())

    def test_active_run_visible_but_not_opened(self):
        journal=RunJournal(self.state,'copy',run_id='20260101-active')
        try:
            output=self.menu(['1','q'])
            self.assertIn('Active run',output)
            self.assertIn('another undo',output)
        finally:journal.finish('failed')

    def test_corrupt_run_does_not_hide_valid_run(self):
        _,targets=self.run_record('20260101-valid')
        (self.state/'history'/'20260102-bad.sqlite3').write_bytes(b'not sqlite')
        output=self.menu(['1','2','u','UNDO 20260101-valid','q'])
        self.assertIn('Unreadable run',output)
        self.assertIn('Cannot open 20260102-bad',output)
        self.assertFalse(targets[0].exists())

    def test_legacy_json_history_supported(self):
        source=self.root/'source.jpg';source.write_bytes(b'legacy')
        target=self.root/'target.jpg';target.write_bytes(b'legacy')
        history=self.state/'history';history.mkdir(parents=True)
        path=history/'20260101-legacy.json'
        path.write_text(json.dumps({'run_id':path.stem,'operation':'copy','status':'complete','entries':[
            {'operation':'copy','source':str(source),'destination':str(target),'sha256':file_sha256(target)}]}))
        self.menu(['1','u','UNDO 20260101-legacy','q'])
        self.assertTrue(source.exists());self.assertFalse(target.exists())

    def test_already_undone_and_invalid_selections(self):
        self.run_record();undo_run(self.state)
        output=self.menu(['0','-1','9999999999999999','invalid','1','u','b','q'])
        self.assertIn('Invalid run selection',output)
        self.assertIn('no remaining operations',output)
        self.assertIn('Status: undone',output)

    def test_pagination(self):
        self.run_record(count=21)
        with patch('sortmedia.history_browser.RUN_PAGE_SIZE',1):
            self.run_record('20260102-new')
            output=self.menu(['n','p','2','n','p','b','q'])
        self.assertIn('Runs, newest first — page 2/2',output)
        self.assertIn('21 recorded operations — page 2/2',output)

    def test_export_history_shows_original_photo_without_changing_undo_source(self):
        from sortmedia.motion_export import export_motion_video
        from test_motion_export import VIDEO
        source=self.root/'photo_MP.jpg';source.write_bytes(b'photo')
        destination=self.root/'exports';destination.mkdir()
        with patch('sortmedia.core.metadata_for',return_value={'MotionPhoto':1}),patch(
            'sortmedia.motion_export._extract',side_effect=lambda source,output:output.write_bytes(VIDEO)):
            target=export_motion_video(source,destination,self.state,apply=True)
        identifier=history_catalog(self.state)[0].identifier
        output=self.menu(['1','u',f'UNDO {identifier}','q'])
        self.assertIn('Video export',output)
        self.assertIn(f'{source} -> {target}',output)
        self.assertIn('original photo kept',output)
        self.assertEqual(source.read_bytes(),b'photo')
        self.assertFalse(target.exists())

    def test_symlink_and_ambiguous_history_files_refused(self):
        self.run_record()
        history=self.state/'history'
        (history/'20260102-symlink.json').symlink_to(history/'20260101-run.sqlite3')
        (history/'20260101-run.json').write_text('{}')
        items=history_catalog(self.state)
        self.assertTrue(all(item.error for item in items))

    def test_preview_does_not_mark_pending_operations_undone(self):
        journal=RunJournal(self.state,'copy',run_id='20260101-pending')
        source=self.root/'source.jpg';source.write_bytes(b'original')
        def failed(*args,**kwargs):raise OSError('before publication')
        with self.assertRaises(OSError):journal.perform('copy',source,self.root/'target.jpg',file_sha256(source),failed)
        journal.finish('failed')
        path=self.state/'history'/'20260101-pending.sqlite3';before=path.read_bytes()
        _,actions=preview_undo(self.state,'20260101-pending')
        self.assertEqual(actions[0]['action'],'none')
        self.assertEqual(path.read_bytes(),before)

    def test_normalization_details_and_selected_undo(self):
        from sortmedia.normalize import apply_filename_normalization, RenamePlan
        source=self.root/'before.jpg';source.write_bytes(b'original')
        target=self.root/'after.jpg'
        identifier,_=apply_filename_normalization(self.root,[RenamePlan(source,target,'test')])
        output=self.menu(['1','u',f'UNDO {identifier}','q'])
        self.assertIn('Normalize filenames',output)
        self.assertIn('2 recorded operations',output)
        self.assertTrue(source.exists());self.assertFalse(target.exists())

    def test_live_photo_trash_is_recoverable_from_menu(self):
        from sortmedia.cleanup import trash_live_photo_videos
        source=self.root/'clip.mov';source.write_bytes(b'video')
        identifier,_=trash_live_photo_videos(self.root,[source])
        output=self.menu(['1','u',f'UNDO {identifier}','q'])
        self.assertIn('Live Photo cleanup',output)
        self.assertIn('/trash/',output)
        self.assertEqual(source.read_bytes(),b'video')

    def test_directory_busy_refuses_undo(self):
        from sortmedia.locking import lock_directories
        _,targets=self.run_record()
        with lock_directories((self.root,)):
            output=self.menu(['1','u','q'])
        self.assertIn('Another Sortmedia job',output)
        self.assertTrue(targets[0].exists())

    def test_history_changed_between_details_and_undo_preview(self):
        _,targets=self.run_record()
        answers=iter(['8','1','u','q','q'])
        def answer(prompt):
            if 'u: preview undo' in prompt:
                path=self.state/'history'/'20260101-run.sqlite3'
                data=read(path);data['status']='failed';save(path,data);data.close()
            return next(answers)
        with redirect_stdout(io.StringIO()) as output:interactive_menu(self.root,answer)
        self.assertIn('changed while browsing',output.getvalue())
        self.assertTrue(targets[0].exists())

    def test_resume_partially_undone_run_only_handles_remaining_entries(self):
        import sortmedia.history as history
        _,targets=self.run_record(count=2)
        original=history._remove_owned
        def fail_second(entry,destination,*args):
            if destination==targets[0]:raise OSError('interrupted undo')
            return original(entry,destination,*args)
        with patch('sortmedia.history._remove_owned',side_effect=fail_second):
            with self.assertRaises(OSError):undo_run(self.state,'20260101-run')
        output=self.menu(['1','u','UNDO 20260101-run','q'])
        self.assertIn('undo incomplete',output)
        self.assertIn('1 applied, 0 pending, 1 undone',output)
        self.assertIn('1 file(s) removed',output)
        self.assertFalse(any(path.exists() for path in targets))

    def test_return_from_history_to_main_menu(self):
        self.run_record()
        output=self.menu(['q'])
        self.assertEqual(output.count('Sortmedia —'),2)
