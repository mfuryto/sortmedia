"""Discarded images must not suppress imports; preview must match apply."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.config import JobConfig
from sortmedia.core import PerceptualIndex, run_job
from sortmedia.reporting import QuietReporter


class Events(QuietReporter):
    def __init__(self):
        self.decisions = []

    def event(self, kind, **values):
        if kind in {'file', 'duplicate'}:
            self.decisions.append((kind, values))


class PerceptualSafetyTests(unittest.TestCase):
    def compare_preview_and_apply(self, root, operation, expected):
        source, destination = root / 'source', root / 'archive'
        originals = {path: path.read_bytes() for path in source.iterdir()}
        archive = {path: path.read_bytes() for path in destination.rglob('*') if path.is_file()}
        config = JobConfig(source, destination, perceptual_duplicates=True)
        metadata = {path: {'DateTimeOriginal': '2024:01:02 03:04:05'} for path in originals}
        preview, applied = Events(), Events()
        with patch('sortmedia.core.metadata_for_files', return_value=metadata):
            self.assertEqual(run_job(config, root / '.sortmedia', preview), expected)
            self.assertEqual({p: p.read_bytes() for p in source.iterdir()}, originals)
            self.assertEqual({p: p.read_bytes() for p in destination.rglob('*') if p.is_file()}, archive)
            self.assertFalse((root / '.sortmedia').exists())
            self.assertEqual(run_job(replace(config, operation=operation), root / '.sortmedia', applied), expected)
        self.assertEqual(preview.decisions, applied.decisions)
        for path, content in archive.items():
            self.assertEqual(path.read_bytes(), content)
        return applied

    def setup_library(self, root):
        source, archive = root / 'source', root / 'archive'
        source.mkdir()
        archive.mkdir()
        (source / 'incoming.jpg').write_bytes(b'new media bytes')
        return source, archive

    def test_internal_images_are_never_fingerprinted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, archive = self.setup_library(root)
            live = archive / 'album/live.jpg'
            internal = [archive / '.sortmedia/trash/run/deleted.jpg', archive / 'album/.sortmedia/trash/nested.png']
            for path in [live, *internal]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')
            with patch('sortmedia.core.metadata_for_files', return_value={}), patch('sortmedia.core._image_fingerprint', return_value=(0, 0, (1, 2, 3))) as fingerprint:
                index = PerceptualIndex(archive, set())
            self.assertEqual([call.args[0] for call in fingerprint.call_args_list], [live])
            self.assertEqual([path for path, _ in index.items], [live])

    def test_trash_only_similarity_does_not_skip_incoming_image(self):
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, archive = self.setup_library(root)
                trash = archive / 'album/.sortmedia/trash/old/deleted.jpg'
                trash.parent.mkdir(parents=True)
                trash.write_bytes(b'discarded media bytes')
                with patch('sortmedia.core._image_fingerprint', return_value=(0, 0, (1, 2, 3))):
                    events = self.compare_preview_and_apply(root, operation, (1, 0))
                self.assertEqual([kind for kind, _ in events.decisions], ['file'])
                self.assertEqual((archive / '2024/01/02/2024-01-02_03-04-05_incoming.jpg').read_bytes(), b'new media bytes')
                self.assertEqual((source / 'incoming.jpg').exists(), operation == 'copy')

    def test_live_archive_match_still_skips_in_preview_and_apply(self):
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, archive = self.setup_library(root)
                live = archive / 'kept.png'
                live.write_bytes(b'existing different bytes')
                with patch('sortmedia.core._image_fingerprint', return_value=(0, 0, (1, 2, 3))):
                    events = self.compare_preview_and_apply(root, operation, (0, 1))
                self.assertEqual(events.decisions, [('duplicate', {'method': 'perceptual', 'source': str(source / 'incoming.jpg'), 'existing': str(live)})])
                self.assertTrue((source / 'incoming.jpg').exists())

    def test_planned_source_similarity_gives_same_decisions_for_copy_and_move(self):
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, _ = self.setup_library(root)
                (source / 'second.jpg').write_bytes(b'other encoding of similar image')
                with patch('sortmedia.core._image_fingerprint', return_value=(0, 0, (1, 2, 3))):
                    events = self.compare_preview_and_apply(root, operation, (1, 1))
                self.assertEqual([kind for kind, _ in events.decisions].count('file'), 1)
                self.assertEqual([kind for kind, _ in events.decisions].count('duplicate'), 1)

    def test_similarity_cannot_drop_members_of_a_companion_group(self):
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, archive = self.setup_library(root)
                (source / 'incoming.CR3').write_bytes(b'RAW bytes')
                (source / 'incoming.CR3.xmp').write_bytes(b'RAW edit bytes')
                (archive / 'similar.png').write_bytes(b'existing different image bytes')
                with patch('sortmedia.core._image_fingerprint', return_value=(0, 0, (1, 2, 3))):
                    events = self.compare_preview_and_apply(root, operation, (3, 0))
                self.assertEqual([kind for kind, _ in events.decisions], ['file'] * 3)

    def test_real_image_in_trash_does_not_suppress_import(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow is not installed')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, archive = self.setup_library(root)
            Image.new('RGB', (32, 32), 'red').save(source / 'incoming.jpg')
            trash = archive / '.sortmedia/trash/old/deleted.png'
            trash.parent.mkdir(parents=True)
            Image.new('RGB', (64, 64), 'red').save(trash)
            self.compare_preview_and_apply(root, 'copy', (1, 0))
