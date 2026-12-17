import contextlib
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import unittest
from unittest.mock import patch

from sortmedia.cli import interactive_menu, parser
from sortmedia.history import undo_run
from sortmedia.motion_export import MotionExportReport, prepare_motion_exports, apply_motion_exports, _extract, _extract_offset
from sortmedia.metadata import MetadataError
import test_motion_menu
from test_motion_export import VIDEO


# Reuse fixture setup, not the inherited suite.
class MotionMilestoneTests(unittest.TestCase):
    setUp = test_motion_menu.MotionMenuTests.setUp
    menu = test_motion_menu.MotionMenuTests.menu

    def test_report_and_explicit_valid_only_export(self):
        bad=self.photos/'bad.jpg'
        bad.write_bytes(b'broken motion')
        (self.photos/'plain.jpg').write_bytes(b'ordinary')
        def extract(source, output):
            if source==bad:raise ValueError('no video')
            output.write_bytes(VIDEO)
        self.extract.side_effect=extract
        log=io.StringIO()
        with contextlib.redirect_stdout(log):
            self.assertEqual(self.menu(['2',str(self.photos),'no','',str(self.dest),'EXPORT']),0)
        self.assertIn('1 ready, 1 ordinary photo(s), 1 problem file(s)',log.getvalue())
        self.assertFalse(list(self.dest.iterdir()))
        self.assertFalse(self.state.exists())
        self.assertEqual(self.menu(['2',str(self.photos),'no','',str(self.dest),'EXPORT VALID']),0)
        self.assertEqual((self.dest/'a_MP.mp4').read_bytes(),VIDEO)
        self.assertEqual(undo_run(self.state)[1],1)
        self.assertEqual(bad.read_bytes(),b'broken motion')

    def test_metadata_errors_reported_never_counted_as_ordinary(self):
        bad=self.photos/'bad.jpg'
        bad.write_bytes(b'bad metadata')
        original=self.metadata.side_effect
        def metadata(paths):
            if bad in paths: raise MetadataError('unreadable metadata')
            return original(paths)
        self.metadata.side_effect=metadata
        report=MotionExportReport()
        with prepare_motion_exports(self.photos,self.dest,self.state,report=report) as exports:
            self.assertEqual(len(exports),1)
            self.assertEqual(report.ordinary,[])
            self.assertEqual(report.problems[0][0],bad)
        with self.assertRaises(MetadataError):
            with prepare_motion_exports(self.photos,self.dest,self.state):pass

    def test_ambiguous_target_marks_both_photos_and_retains_unrelated_ready(self):
        (self.photos/'a_MP.heic').write_bytes(b'other image')
        (self.photos/'ready.jpg').write_bytes(b'ready')
        report=MotionExportReport()
        with prepare_motion_exports(self.photos,self.dest,self.state,report=report) as exports:
            self.assertEqual([e.source.name for e in exports],['ready.jpg'])
            self.assertEqual(len(report.problems),2)

    def test_no_space_stops_before_first_extraction(self):
        with patch('sortmedia.motion_storage.shutil.disk_usage',return_value=shutil._ntuple_diskusage(100,99,1)):
            with self.assertRaises(OSError):
                with prepare_motion_exports(self.photos,self.dest,self.state):pass
        self.extract.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_custom_storage_and_cleanup_menu(self):
        scratch=self.root/'scratch'
        scratch.mkdir()
        answers=iter(['7','1',str(scratch),str(self.source),str(self.dest)])
        self.assertEqual(interactive_menu(self.root,lambda _:next(answers)),0)
        managed=list(scratch.iterdir())
        self.assertEqual(len(managed),1)
        self.assertFalse(list(managed[0].iterdir()))
        answers=iter(['7','4',str(scratch)])
        self.assertEqual(interactive_menu(self.root,lambda _:next(answers)),0)
        self.assertEqual(parser().parse_args(['--extract-motion-video','x.jpg','--temp-directory',str(scratch)]).temp_directory,scratch)

    def test_export_capacity_rechecked_after_plan(self):
        with prepare_motion_exports(self.source,self.dest,self.state) as exports:
            with patch('sortmedia.motion_storage.shutil.disk_usage',return_value=shutil._ntuple_diskusage(100,99,1)):
                with self.assertRaises(OSError):apply_motion_exports(exports,self.dest,self.state)
        self.assertFalse(self.state.exists())

    def test_existing_output_becomes_reported_problem_not_overwrite(self):
        existing=self.dest/'a_MP.mp4'
        existing.write_bytes(b'keep')
        report=MotionExportReport()
        with prepare_motion_exports(self.photos,self.dest,self.state,report=report) as exports:
            self.assertFalse(exports)
            self.assertEqual(len(report.problems),1)
        self.assertEqual(existing.read_bytes(),b'keep')

    def test_samsung_mpv2_native_record_is_bounded_and_preferred(self):
        import sortmedia.motion_export as module
        real_extract=_extract
        source=self.photos/'samsung.jpg'
        source.write_bytes(b'JPEG-prefix'+VIDEO+b'SEF-trailer')
        def run(command,stdout,**kwargs):
            self.assertIn('-EmbeddedVideoFile',command)
            stdout.write(b'mpv2'+struct.pack('>II',len(b'JPEG-prefix'),len(VIDEO)))
            return subprocess.CompletedProcess(command,0,stderr=b'')
        output=self.root/'native.mp4'
        # setUp mocks module._extract; saved import still points to real function.
        with patch('sortmedia.motion_export.subprocess.run',side_effect=run):real_extract(source,output)
        self.assertEqual(output.read_bytes(),VIDEO)
        with self.assertRaises(ValueError):module._extract_range(source,output,999999,5)

    def test_pixel_hdr_gainmap_offset(self):
        from test_motion_photo_integration import xmp
        gainmap=b'gainmap\xff\xd9'
        directory=f'''<Container:Directory><rdf:Seq>
<rdf:li><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>
<rdf:li><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" Item:Length="{len(gainmap)}"/></rdf:li>
<rdf:li><Container:Item Item:Semantic="MotionPhoto" Item:Mime="video/mp4" Item:Length="{len(VIDEO)}"/></rdf:li>
</rdf:Seq></Container:Directory>'''
        packet=b'http://ns.adobe.com/xap/1.0/\0'+xmp('GCamera:MotionPhoto="1"',directory).encode()
        # Minimal marker fixture isolates metadata parsing, not JPEG decoding.
        prefix=b'\xff\xd8\xff\xe1'+struct.pack('>H',len(packet)+2)+packet+b'\xff\xda'
        self.source.write_bytes(prefix+b'primary\xff\xd9'+b'gainmap\xff\xd9'+VIDEO)
        output=self.root/'hdr.mp4'
        _extract_offset(self.source,output)
        self.assertEqual(output.read_bytes(),VIDEO)

    def test_device_manifest_pins_sources_and_expected_video_hashes(self):
        path=Path(__file__).parent/'fixtures/motion-devices.json'
        manifest=json.loads(path.read_text())
        self.assertEqual({s['model'] for s in manifest['samples']},{'Pixel 9 Pro XL','Galaxy A34 5G'})
        self.assertEqual(len(manifest['revision']),40)
        for sample in manifest['samples']:
            self.assertEqual(len(sample['sha256']),64)
            self.assertEqual(len(sample['video_sha256']),64)
            self.assertGreater(sample['size'],sample['video_size'])

    def test_source_changed_on_failed_extraction_is_fatal_even_with_report(self):
        def extract(source, output):
            source.write_bytes(b'changed by external program')
            raise ValueError('invalid clip')
        self.extract.side_effect=extract
        with self.assertRaisesRegex(ValueError,'changed during extraction'):
            with prepare_motion_exports(self.photos,self.dest,self.state,report=MotionExportReport()):pass
        self.assertFalse(list(self.dest.iterdir()))

    def test_cleanup_menu_requires_confirmation_then_removes_only_playback(self):
        import time
        from sortmedia.motion_storage import playback_directory, record_playback, RETENTION_SECONDS
        from sortmedia.history import file_sha256
        scratch=self.root/'scratch'
        scratch.mkdir()
        with playback_directory(scratch) as cache:
            video=cache/'video.mp4'
            video.write_bytes(VIDEO)
            record_playback(cache,{'video.mp4':file_sha256(video)})
        marker=cache/'.motion-playback.json'
        data=json.loads(marker.read_text())
        data['created']=time.time()-RETENTION_SECONDS-60
        marker.write_text(json.dumps(data))
        for confirmation in ('cancel','CLEAN'):
            answers=iter(['7','4',str(scratch),confirmation])
            self.assertEqual(interactive_menu(self.root,lambda _:next(answers)),0)
            self.assertEqual(cache.exists(),confirmation!='CLEAN')
        self.assertEqual(self.source.read_bytes(),b'original')
        self.assertFalse(self.state.exists())
