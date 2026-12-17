from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.cli import interactive_menu
from sortmedia.history import undo_run
from sortmedia.motion_export import prepare_motion_exports, apply_motion_exports, open_motion_exports
from test_motion_export import VIDEO


class MotionMenuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.photos = self.root/'photos'
        self.photos.mkdir()
        self.source = self.photos/'a_MP.jpg'
        self.source.write_bytes(b'original')
        self.dest = self.root/'exports'
        self.dest.mkdir()
        self.state = self.root/'.sortmedia'
        def metadata(paths):
            return {p.resolve(): ({'MotionPhoto': 1} if 'plain' not in p.name else {}) for p in paths}
        self.patches = [patch('sortmedia.core.metadata_for_files', side_effect=metadata),
                        patch('sortmedia.motion_export._extract', side_effect=lambda source, output: output.write_bytes(VIDEO))]
        self.metadata = self.patches[0].start()
        self.extract = self.patches[1].start()
        for p in self.patches: self.addCleanup(p.stop)

    def menu(self, answers):
        values = iter(['7'] + answers)
        return interactive_menu(self.root, lambda prompt: '' if prompt.startswith('Temporary storage folder') else next(values))

    def test_file_plan_leaves_no_export_or_history(self):
        self.assertEqual(self.menu(['1',str(self.source),str(self.dest)]),0)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertFalse(self.state.exists())

    def test_folder_export_preserves_structure_exclusions_and_undo(self):
        nested = self.photos/'sub'
        nested.mkdir()
        (nested/'a_MP.jpg').write_bytes(b'nested original')
        trash = self.photos/'.sortmedia'/'trash'
        trash.mkdir(parents=True)
        (trash/'hidden.jpg').write_bytes(b'hidden')
        excluded = self.photos/'Cache'
        excluded.mkdir()
        (excluded/'ignored.jpg').write_bytes(b'ignored')
        (self.photos/'plain.jpg').write_bytes(b'ordinary')
        self.assertEqual(self.menu(['2',str(self.photos),'yes','["Cache"]',str(self.dest),'EXPORT']),0)
        self.assertEqual({p.relative_to(self.dest) for p in self.dest.rglob('*.mp4')},
                         {Path('a_MP.mp4'),Path('sub/a_MP.mp4')})
        self.assertEqual(undo_run(self.state)[1],2)
        self.assertEqual(self.source.read_bytes(),b'original')
        self.assertEqual((nested/'a_MP.jpg').read_bytes(),b'nested original')

    def test_nonrecursive_folder_and_cancel(self):
        (self.photos/'sub').mkdir()
        (self.photos/'sub'/'nested.jpg').write_bytes(b'nested')
        self.assertEqual(self.menu(['2',str(self.photos),'no','',str(self.dest),'cancel']),0)
        self.assertEqual(self.extract.call_count,1)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertFalse(self.state.exists())

    def test_late_invalid_video_prevents_all_exports(self):
        (self.photos/'z_MP.jpg').write_bytes(b'bad')
        def extract(source, output):
            if source.name.startswith('z'): raise ValueError('invalid video')
            output.write_bytes(VIDEO)
        self.extract.side_effect = extract
        self.assertEqual(self.menu(['2',str(self.photos),'no','',str(self.dest),'cancel']),0)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertFalse(self.state.exists())

    def test_collisions_in_batch_and_existing_output_refused(self):
        (self.photos/'a_MP.heic').write_bytes(b'other format')
        with self.assertRaises(ValueError):
            with prepare_motion_exports(self.photos,self.dest,self.state): pass
        (self.photos/'a_MP.heic').unlink()
        (self.dest/'a_MP.mp4').symlink_to(self.root/'missing')
        with self.assertRaises(FileExistsError):
            with prepare_motion_exports(self.photos,self.dest,self.state): pass
        self.assertFalse(self.state.exists())

    def test_source_change_after_plan_refused(self):
        with prepare_motion_exports(self.source,self.dest,self.state) as exports:
            self.source.write_bytes(b'changed')
            with self.assertRaises(ValueError): apply_motion_exports(exports,self.dest,self.state)
        self.assertFalse(self.state.exists())

    def test_open_player_uses_retained_temporary_copies(self):
        with prepare_motion_exports(self.photos,None,self.state) as exports:
            with patch('sortmedia.motion_export.shutil.which',return_value='/usr/bin/xdg-open'), patch(
                'sortmedia.motion_export.subprocess.run',return_value=subprocess.CompletedProcess([],0,stderr=b'')) as player:
                cache = open_motion_exports(exports)
        self.addCleanup(shutil.rmtree,cache)
        self.assertEqual((cache/'a_MP.mp4').read_bytes(),VIDEO)
        self.assertEqual(player.call_args.args[0],['/usr/bin/xdg-open',str(cache/'a_MP.mp4')])
        self.assertFalse(self.state.exists())
        self.assertEqual(self.source.read_bytes(),b'original')

    def test_menu_open_and_cancel(self):
        with patch('sortmedia.motion_export.open_motion_exports',return_value=Path('/tmp/player')) as opener:
            self.assertEqual(self.menu(['3',str(self.source),'OPEN']),0)
            opener.assert_called_once()
        with patch('sortmedia.motion_export.open_motion_exports') as opener:
            self.assertEqual(self.menu(['3',str(self.source),'cancel']),0)
            opener.assert_not_called()

    def test_missing_player_reports_clear_error(self):
        with prepare_motion_exports(self.source,None,self.state) as exports:
            with patch('sortmedia.motion_export.shutil.which',return_value=None):
                with self.assertRaisesRegex(ValueError,'xdg-open'): open_motion_exports(exports)

    def test_no_motion_and_relative_file_input(self):
        (self.photos/'plain.jpg').write_bytes(b'plain')
        self.assertEqual(self.menu(['1','photos/plain.jpg',str(self.dest)]),1)
        self.assertEqual(self.menu(['1','photos/a_MP.jpg',str(self.dest)]),0)

    def test_publication_failure_rolls_back_batch(self):
        (self.photos/'b_MP.jpg').write_bytes(b'second')
        from sortmedia.fileops import copy_no_replace
        calls = 0
        def transfer(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2: raise OSError('disk full')
            return copy_no_replace(*args, **kwargs)
        with prepare_motion_exports(self.photos,self.dest,self.state) as exports:
            with patch('sortmedia.motion_export.copy_no_replace',side_effect=transfer):
                with self.assertRaises(OSError): apply_motion_exports(exports,self.dest,self.state)
        self.assertFalse(list(self.dest.glob('*.mp4')))
        self.assertEqual(self.source.read_bytes(),b'original')

    def test_player_failure_removes_unused_temporary_files(self):
        with prepare_motion_exports(self.source,None,self.state) as exports:
            with patch('sortmedia.motion_export.shutil.which',return_value='/usr/bin/xdg-open'), patch(
                'sortmedia.motion_export.subprocess.run',return_value=subprocess.CompletedProcess([],1,stderr=b'no player')) as player:
                with self.assertRaisesRegex(ValueError,'Could not open'): open_motion_exports(exports)
            self.assertFalse(Path(player.call_args.args[0][1]).exists())

    def test_symlinks_and_empty_folders(self):
        link=self.photos/'linked.jpg'
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            with prepare_motion_exports(link,self.dest,self.state): pass
        with prepare_motion_exports(self.photos,self.dest,self.state) as exports:
            self.assertEqual(len(exports),1)
        self.source.unlink()
        link.unlink()
        with prepare_motion_exports(self.photos,self.dest,self.state) as exports:
            self.assertEqual(exports,())
            self.assertIsNone(apply_motion_exports(exports,self.dest,self.state))
        self.assertFalse(self.state.exists())
