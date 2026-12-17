import struct
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from sortmedia.motion_export import export_motion_video, validate_mp4
from sortmedia.history import undo_run


def box(kind, payload):
    return struct.pack('>I4s', len(payload)+8, kind)+payload

VIDEO = box(b'ftyp', b'isom\0\0\0\0')+box(b'moov', b'fixture')+box(b'mdat', b'video')


class MotionExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/'photo_MP.jpg'
        self.source.write_bytes(b'original with embedded video')
        self.dest = self.root/'exports'
        self.dest.mkdir()
        self.state = self.root/'.sortmedia'
        self.addCleanup(patch.stopall)
        patch('sortmedia.core.metadata_for', return_value={'MotionPhoto': 1}).start()
        self.extract = patch('sortmedia.motion_export._extract', side_effect=lambda source, output: output.write_bytes(VIDEO)).start()

    def export(self, apply=False):
        return export_motion_video(self.source,self.dest,self.state,apply=apply)

    def test_preview_apply_and_undo_preserve_original(self):
        target = self.export()
        self.assertFalse(target.exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(self.export(True),target)
        self.assertEqual(target.read_bytes(),VIDEO)
        self.assertEqual(undo_run(self.state)[1],1)
        self.assertFalse(target.exists())
        self.assertEqual(self.source.read_bytes(),b'original with embedded video')

    def test_existing_target_and_symlink_refused(self):
        target = self.dest/'photo_MP.mp4'
        target.symlink_to(self.root/'missing')
        with self.assertRaises(FileExistsError): self.export(True)
        self.extract.assert_not_called()

    def test_missing_video_fails_without_history(self):
        self.extract.side_effect = ValueError('No video')
        with self.assertRaises(ValueError): self.export(True)
        self.assertFalse(self.state.exists())
        self.assertFalse(list(self.dest.iterdir()))

    def test_source_changed_during_extraction(self):
        def changed(source, output):
            output.write_bytes(VIDEO)
            source.write_bytes(b'changed')
        self.extract.side_effect = changed
        with self.assertRaisesRegex(ValueError,'changed'): self.export(True)
        self.assertFalse(list(self.dest.iterdir()))

    def test_modified_export_is_not_removed_by_undo(self):
        target=self.export(True)
        target.write_bytes(b'edited')
        with self.assertRaises(ValueError): undo_run(self.state)
        self.assertEqual(target.read_bytes(),b'edited')

    def test_mp4_framing_rejects_missing_truncated_and_bad_boxes(self):
        path=self.root/'video.mp4'
        for data in (b'', b'not video', VIDEO[:-1], box(b'ftyp',b'isom0000'), struct.pack('>I4s',1,b'ftyp')):
            path.write_bytes(data)
            with self.assertRaises(ValueError): validate_mp4(path)
        path.write_bytes(VIDEO)
        validate_mp4(path)

    def test_offset_export_and_malformed_boundaries(self):
        from sortmedia.motion_export import _extract_offset
        from test_motion_photo_integration import xmp
        packet=b'http://ns.adobe.com/xap/1.0/\0'+xmp(f'GCamera:MicroVideo="1" GCamera:MicroVideoOffset="{len(VIDEO)}"').encode()
        jpeg=b'\xff\xd8\xff\xe1'+struct.pack('>H',len(packet)+2)+packet+b'\xff\xda'+b'fixture\xff\xd9'
        output=self.root/'video.mp4'
        self.source.write_bytes(jpeg+VIDEO)
        _extract_offset(self.source,output)
        self.assertEqual(output.read_bytes(),VIDEO)
        for content in (jpeg+b'padding'+VIDEO, jpeg+VIDEO[:-1], jpeg.replace(str(len(VIDEO)).encode(),b'999999')+VIDEO):
            self.source.write_bytes(content)
            with self.assertRaises(ValueError): _extract_offset(self.source,output)

    def test_extraction_warnings_and_empty_output_are_errors(self):
        import subprocess
        from sortmedia.motion_export import _extract
        with patch('sortmedia.motion_export.subprocess.run',return_value=subprocess.CompletedProcess([],0,stderr=b'warning')):
            with self.assertRaisesRegex(ValueError,'failed'): _extract(self.source,self.root/'output')
        with patch('sortmedia.motion_export.subprocess.run',return_value=subprocess.CompletedProcess([],0,stderr=b'')):
            with self.assertRaises(ValueError): _extract(self.source,self.root/'output')
