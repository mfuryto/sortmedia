"""Generated JPEG+MP4 fixtures exercise actual ExifTool output, without extraction."""
from dataclasses import replace
import io
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from sortmedia.core import _image_fingerprint, metadata_for_files, run_job
from sortmedia.config import JobConfig
from sortmedia.history import undo_run
from sortmedia.motion import motion_photo_evidence
from sortmedia.reporting import QuietReporter


class Destinations(QuietReporter):
    def __init__(self):
        self.files=[]
    def event(self,kind,**values):
        if kind=='file':
            self.files.append(values['destination'])


def jpeg_with_xmp(packet):
    from PIL import Image
    stream=io.BytesIO()
    Image.new('RGB',(32,32),'green').save(stream,format='JPEG')
    jpeg=stream.getvalue()
    data=b'http://ns.adobe.com/xap/1.0/\0'+packet.encode()
    return jpeg[:2]+b'\xff\xe1'+struct.pack('>H',len(data)+2)+data+jpeg[2:]


def xmp(attributes='',directory=''):
    return f'''<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"
xmlns:Container="http://ns.google.com/photos/1.0/container/" xmlns:Item="http://ns.google.com/photos/1.0/container/item/"
xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:DateTimeOriginal="2024-01-02T03:04:05" {attributes}>{directory}</rdf:Description>
</rdf:RDF></x:xmpmeta>'''


def motion_jpeg(kind,video):
    if kind=='legacy':
        return jpeg_with_xmp(xmp(f'GCamera:MicroVideo="1" GCamera:MicroVideoVersion="1" GCamera:MicroVideoOffset="{len(video)}"'))+video
    if kind=='google':
        directory=f'''<Container:Directory><rdf:Seq>
<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>
<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="MotionPhoto" Item:Mime="video/mp4" Item:Length="{len(video)}"/></rdf:li>
</rdf:Seq></Container:Directory>'''
        return jpeg_with_xmp(xmp('GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1"',directory))+video
    # Native Samsung SEF: a data block, SEFH directory with negative offset,
    # and SEFT footer. Layout follows ExifTool's Samsung::ProcessSamsung parser.
    name=b'MotionPhoto_Data'
    block=struct.pack('<HHI',0,0x0a30,len(name))+name+video
    directory=b'SEFH'+struct.pack('<IIHHII',101,1,0,0x0a30,len(block),len(block))
    return jpeg_with_xmp(xmp())+block+directory+struct.pack('<I',len(directory))+b'SEFT'


@unittest.skipUnless(shutil.which('exiftool') and shutil.which('ffmpeg'),'ExifTool and FFmpeg are required')
class MotionPhotoIntegrationTests(unittest.TestCase):
    def verify(self,kind):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source,destination=root/'source',root/'archive'
            source.mkdir()
            originals={}
            for index,color in enumerate(('red','blue')):
                video=root/f'{color}.mp4'
                subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i',f'color=c={color}:s=32x32:d=0.2','-y',str(video)],check=True,capture_output=True)
                image=source/(f'{index}.MP.jpg' if kind=='google' else f'{index}.jpg')
                image.write_bytes(motion_jpeg(kind,video.read_bytes()))
                originals[image]=image.read_bytes()
            # Same still frame, different actual MP4 video content.
            self.assertEqual(_image_fingerprint(next(iter(originals))),_image_fingerprint(list(originals)[1]))
            self.assertEqual(len(set(originals.values())),2)
            metadata=metadata_for_files(list(originals))
            for image in originals:
                evidence=motion_photo_evidence(metadata[image])
                self.assertTrue(evidence,metadata[image])
                expected='EmbeddedVideoType' if kind=='samsung' else 'MicroVideo' if kind=='legacy' else 'MotionPhoto'
                self.assertIn(expected,evidence)
            from sortmedia.motion_export import export_motion_video
            export_dir=root/'exports'
            export_dir.mkdir()
            first=next(iter(originals))
            expected_video=(root/'red.mp4').read_bytes()
            exported=export_motion_video(first,export_dir,root/'.export-history',apply=True)
            self.assertEqual(exported.read_bytes(),expected_video)
            self.assertEqual(first.read_bytes(),originals[first])
            self.assertEqual(undo_run(root/'.export-history')[1],1)
            from sortmedia.motion_export import prepare_motion_exports, apply_motion_exports
            with prepare_motion_exports(source,export_dir,root/'.batch-history') as exports:
                self.assertEqual(len(exports),2)
                apply_motion_exports(exports,export_dir,root/'.batch-history')
            self.assertEqual({p.read_bytes() for p in export_dir.iterdir()},
                             {(root/'red.mp4').read_bytes(),(root/'blue.mp4').read_bytes()})
            self.assertEqual(undo_run(root/'.batch-history')[1],2)
            config=JobConfig(source,destination,layout='.',filename='renamed',perceptual_duplicates=True)
            preview,applied=Destinations(),Destinations()
            self.assertEqual(run_job(config,root/'.sortmedia',preview),(2,0))
            self.assertEqual(run_job(replace(config,operation='move'),root/'.sortmedia',applied),(2,0))
            self.assertEqual(preview.files,applied.files)
            self.assertEqual({p.name for p in destination.iterdir()},{'renamed_MP.jpg','renamed_2_MP.jpg'})
            self.assertEqual({p.read_bytes() for p in destination.iterdir()},set(originals.values()))
            self.assertFalse(list(source.iterdir()))
            self.assertEqual(undo_run(root/'.sortmedia')[1],2)
            self.assertEqual({p:p.read_bytes() for p in source.iterdir()},originals)

    def test_google_container_motion_photos(self):
        self.verify('google')

    def test_legacy_pixel_microvideo(self):
        self.verify('legacy')

    def test_native_samsung_sef_motion_photos(self):
        self.verify('samsung')
