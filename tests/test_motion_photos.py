"""Motion metadata guards names and both sides of visual matching, not video extraction."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.config import JobConfig
from sortmedia.core import PerceptualIndex, plan_file, plan_group, run_job
from sortmedia.history import undo_run
from sortmedia.metadata import MetadataError
from sortmedia.motion import motion_photo_evidence
from sortmedia.normalize import apply_filename_normalization, plan_filename_normalization
from sortmedia.reporting import QuietReporter


class Events(QuietReporter):
    def __init__(self):
        self.decisions = []
    def event(self, kind, **values):
        if kind in {'file','duplicate','motion_photo'}:
            self.decisions.append((kind,values))


class MotionPhotoTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source, self.destination = self.root/'source', self.root/'archive'
        self.source.mkdir()
        self.destination.mkdir()
        self.tags = {}
        self.config = JobConfig(self.source,self.destination,filename='fixed.v1',perceptual_duplicates=True)

    def photo(self, directory, name, data=b'photo', tags=None):
        path = directory/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        if tags:
            self.tags[path.resolve()] = tags
        return path

    def metadata(self, paths):
        return {p.resolve():{'DateTimeOriginal':'2024:01:02 03:04:05',**self.tags.get(p.resolve(),{})} for p in paths}

    def compare(self, operation, expected, config=None):
        config = config or self.config
        original = {p:p.read_bytes() for p in self.source.iterdir()}
        preview, actual = Events(), Events()
        with patch('sortmedia.core.metadata_for_files',side_effect=self.metadata), patch('sortmedia.core._image_fingerprint',return_value=(0,0,(1,2,3))):
            self.assertEqual(run_job(config,self.root/'.sortmedia',preview),expected)
            self.assertEqual({p:p.read_bytes() for p in self.source.iterdir()},original)
            self.assertFalse((self.root/'.sortmedia').exists())
            self.assertEqual(run_job(replace(config,operation=operation),self.root/'.sortmedia',actual),expected)
        self.assertEqual(preview.decisions,actual.decisions)
        return actual

    def test_pixel_samsung_flat_and_grouped_evidence(self):
        cases = (
            {'MotionPhoto':1}, {'GCamera:MotionPhoto':'1'}, {'XMP:MotionPhoto':1},
            {'XMP-GCamera:MicroVideo':1}, {'MicroVideoOffset':'1200'},
            {'DirectoryItemSemantic':['Primary','GainMap','MotionPhoto']},
            {'XMP-GContainer:ContainerDirectory':[{'Item':{'Semantic':'MotionPhoto','Mime':'video/mp4','Length':100}}]},
            {'EmbeddedVideoType':'MotionPhoto_Data'}, {'Samsung:EmbeddedVideoType':'MotionPhoto_Data'},
            {'SamsungMotionPhotoVersion':1}, {'Google:MotionPhotoVideo':'(Binary data 100 bytes, use -b option to extract)'},
            {'QuickTime:MotionPhotoVideo':'(Binary data 100 bytes, use -b option to extract)'},
            {'Samsung:MotionPhotoAutoPlayVideo':'(Binary data 100 bytes, use -b option to extract)'},
        )
        for tags in cases:
            with self.subTest(tags=tags):
                self.assertTrue(motion_photo_evidence(tags))

    def test_ordinary_and_disabled_metadata_do_not_claim_motion(self):
        for tags in ({}, {'Make':'Samsung','Model':'Galaxy'}, {'MotionPhoto':0}, {'MotionPhoto':2},
                     {'MotionPhoto':-1}, {'MotionPhoto':True}, {'MotionPhoto':'yes'}, {'MotionPhoto':1.0},
                     {'OtherNamespace:MotionPhoto':1}, {'DirectoryItemSemantic':['Primary','GainMap']},
                     {'ContainerDirectory':[{'Item':{'Semantic':'Depth','Length':100}}]},
                     {'EmbeddedVideoType':'SoundShot_Data'}, {'MicroVideoOffset':'0'}):
            with self.subTest(tags=tags):
                self.assertFalse(motion_photo_evidence(tags))
        self.assertTrue(motion_photo_evidence({'MicroVideoOffset':'9'*5000}))

    def test_existing_still_with_mp_name_alone_is_not_a_motion_photo(self):
        image = self.photo(self.source,'CAMP.jpg')
        with patch('sortmedia.core.metadata_for_files',side_effect=self.metadata):
            plans = plan_group([image],self.config)
        self.assertEqual(plans[0].destination.name,'fixed.v1.jpg')

    def test_motion_input_is_not_skipped_against_plain_archive(self):
        for operation in ('copy','move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                # Isolate each apply while reusing the helpers.
                old = self.root,self.source,self.destination,self.tags,self.config
                self.root=Path(directory);self.source=self.root/'source';self.destination=self.root/'archive'
                self.source.mkdir();self.destination.mkdir();self.tags={}
                self.config=replace(self.config,source=self.source,destination=self.destination)
                try:
                    self.photo(self.source,'Pixel.jpg',b'frame+movie',{'MotionPhoto':1})
                    self.photo(self.destination,'plain.jpg',b'same pixels, still only')
                    events=self.compare(operation,(1,0))
                    self.assertEqual(sum(k=='duplicate' for k,_ in events.decisions),0)
                    marker=next(v for k,v in events.decisions if k=='motion_photo')
                    self.assertEqual(marker['detection'],'metadata-only')
                    self.assertTrue(next(v['destination'] for k,v in events.decisions if k=='file').endswith('fixed.v1_MP.jpg'))
                finally:
                    self.root,self.source,self.destination,self.tags,self.config=old

    def test_plain_input_is_not_skipped_against_motion_archive(self):
        self.photo(self.source,'ordinary.jpg',b'still only')
        self.photo(self.destination,'samsung.jpg',b'frame+movie',{'EmbeddedVideoType':'MotionPhoto_Data'})
        self.compare('copy',(1,0))

    def test_live_archive_candidate_still_matches_when_motion_candidate_is_present(self):
        self.photo(self.source,'ordinary.jpg',b'incoming still')
        motion=self.photo(self.destination,'a.jpg',b'frame+movie',{'MotionPhoto':1})
        still=self.photo(self.destination,'b.jpg',b'other encoding of still')
        events=self.compare('copy',(0,1))
        duplicate=next(v for k,v in events.decisions if k=='duplicate')
        self.assertEqual(duplicate['existing'],str(still))
        self.assertNotEqual(duplicate['existing'],str(motion))

    def test_planned_motion_source_is_not_a_visual_candidate_for_later_still(self):
        self.photo(self.source,'a.jpg',b'frame+movie',{'MotionPhoto':1})
        self.photo(self.source,'b.jpg',b'still same pixels')
        self.compare('move',(2,0))

    def test_planned_still_does_not_suppress_later_motion_source(self):
        self.photo(self.source,'a.jpg',b'still same pixels')
        self.photo(self.source,'b.jpg',b'frame+movie',{'EmbeddedVideoType':'MotionPhoto_Data'})
        self.compare('copy',(2,0))

    def test_distinct_motion_movies_are_both_preserved_and_reserved_names_match(self):
        self.photo(self.source,'a.jpg',b'frame+movieA',{'MotionPhoto':1})
        self.photo(self.source,'b.jpg',b'frame+movieB',{'MicroVideo':1,'MicroVideoOffset':100})
        events=self.compare('move',(2,0))
        targets=[Path(v['destination']) for k,v in events.decisions if k=='file']
        self.assertEqual({p.name for p in targets},{'fixed.v1_MP.jpg','fixed.v1_2_MP.jpg'})
        self.assertEqual({p.read_bytes() for p in targets},{b'frame+movieA',b'frame+movieB'})
        self.assertEqual(undo_run(self.root/'.sortmedia')[1],2)
        self.assertEqual({p.name for p in self.source.iterdir()},{'a.jpg','b.jpg'})

    def test_complete_byte_identical_motion_photo_still_skips_by_sha256(self):
        self.photo(self.source,'incoming.jpg',b'frame+movie',{'MotionPhoto':1})
        self.photo(self.destination,'kept.jpg',b'frame+movie',{'MotionPhoto':1})
        events=self.compare('move',(0,1))
        self.assertEqual(next(v['method'] for k,v in events.decisions if k=='duplicate'),'sha256')

    def test_mp_marker_stays_last_after_collision_for_every_marker_style(self):
        for base in ('fixed_MP','fixed.MP','fixedMP'):
            with self.subTest(base=base):
                image=self.photo(self.source,'Pixel.jpg',tags={'MotionPhoto':1})
                config=replace(self.config,filename=base,duplicates='rename')
                target=self.destination/'2024/01/02'
                self.photo(target,base+'.jpg',b'occupied')
                plans=plan_group([image],config,self.metadata([image]))
                self.assertTrue(plans[0].destination.stem.endswith('MP'))
                self.assertNotEqual(plans[0].destination.name,base+'.jpg')
                self.assertNotIn('MP_2',plans[0].destination.name)
                target_file=plan_file(image,config,self.metadata([image])[image])
                self.assertEqual(target_file.destination,plans[0].destination)

    def test_flag_in_nonprimary_group_member_protects_names_and_companions(self):
        raw=self.photo(self.source,'IMG.CR3',b'raw')
        jpg=self.photo(self.source,'IMG.JPG',b'frame+movie',{'MotionPhoto':1})
        sidecar=self.photo(self.source,'IMG.JPG.xmp',b'edit')
        self.photo(self.destination,'plain.png',b'existing still')
        events=self.compare('move',(3,0))
        self.assertEqual({Path(v['destination']).name for k,v in events.decisions if k=='file'},
                         {'fixed.v1_MP.cr3','fixed.v1_MP.jpg','fixed.v1_MP.jpg.xmp'})
        self.assertEqual(undo_run(self.root/'.sortmedia')[1],3)
        self.assertEqual({p:p.read_bytes() for p in (raw,jpg,sidecar)}, {raw:b'raw',jpg:b'frame+movie',sidecar:b'edit'})

    def test_mp_group_sidecar_collision_renames_or_skips_entire_group(self):
        paths=[self.photo(self.source,'IMG.JPG',b'frame+movie',{'MotionPhoto':1}),self.photo(self.source,'IMG.JPG.xmp',b'edit')]
        self.photo(self.destination/'2024/01/02','fixed.v1_MP.jpg.xmp',b'occupied')
        metadata=self.metadata(paths)
        plans=plan_group([paths[0]],self.config,metadata)
        self.assertEqual({p.destination.name for p in plans},{'fixed.v1_2_MP.jpg','fixed.v1_2_MP.jpg.xmp'})
        self.assertEqual(plan_group([paths[0]],replace(self.config,duplicates='skip'),metadata),[])

    def test_normalization_preserves_marker_and_qualified_sidecars_idempotently(self):
        paths=[self.photo(self.source,'IMG.CR3',b'raw'),self.photo(self.source,'IMG.JPG',b'frame+movie',{'MotionPhoto':1}),self.photo(self.source,'IMG.JPG.xmp',b'edit')]
        original={p:p.read_bytes() for p in paths}
        with patch('sortmedia.normalize.metadata_for_files',side_effect=self.metadata):
            plans,count=plan_filename_normalization(self.source,self.config)
        self.assertEqual(count,3)
        self.assertEqual({p.destination.name for p in plans},{'fixed.v1_MP.cr3','fixed.v1_MP.jpg','fixed.v1_MP.jpg.xmp'})
        apply_filename_normalization(self.source,plans)
        self.tags={self.source/'fixed.v1_MP.jpg':{'MotionPhoto':1}}
        with patch('sortmedia.normalize.metadata_for_files',side_effect=self.metadata):
            self.assertEqual(plan_filename_normalization(self.source,self.config)[0],[])
        self.assertEqual(undo_run(self.source/'.sortmedia')[1],6)
        self.assertEqual({p:p.read_bytes() for p in paths},original)

    def test_destination_metadata_failure_stops_before_any_mutation(self):
        incoming=self.photo(self.source,'incoming.jpg',b'incoming')
        self.photo(self.destination,'kept.jpg',b'kept')
        def fail(paths):
            if any(p.parent==self.destination for p in paths):
                raise MetadataError('Cannot classify destination metadata')
            return self.metadata(paths)
        with patch('sortmedia.core.metadata_for_files',side_effect=fail):
            with self.assertRaisesRegex(MetadataError,'Cannot classify'):
                run_job(replace(self.config,operation='move'),self.root/'.sortmedia',QuietReporter())
        self.assertEqual(incoming.read_bytes(),b'incoming')
        self.assertFalse((self.root/'.sortmedia').exists())

    def test_index_protects_direct_find_and_add_and_excludes_native_motion_buddies(self):
        motion=self.photo(self.destination,'IMG.jpg',b'frame+movie',{'MotionPhoto':1})
        buddy=self.photo(self.destination,'IMG.cr3',b'raw')
        with patch('sortmedia.core.metadata_for_files',side_effect=self.metadata), patch('sortmedia.core._image_fingerprint',return_value=(0,0,(1,2,3))) as fingerprint:
            index=PerceptualIndex(self.destination,set())
            self.assertEqual(index.items,[])
            self.assertIsNone(index.find(motion))
            index.add(motion)
            fingerprint.assert_not_called()
        self.assertTrue(buddy.exists())

    def test_stale_enabled_tag_protects_without_claiming_verified_video(self):
        self.photo(self.source,'edited.jpg',b'still with residual tag',{'MotionPhoto':1})
        self.photo(self.destination,'plain.jpg',b'same pixels')
        events=self.compare('copy',(1,0))
        marker=next(v for k,v in events.decisions if k=='motion_photo')
        self.assertEqual(marker['detection'],'metadata-only')
        target=Path(next(v['destination'] for k,v in events.decisions if k=='file'))
        self.assertEqual(target.read_bytes(),b'still with residual tag')

    def test_exported_video_with_copied_tags_is_not_renamed_as_motion_image(self):
        video=self.photo(self.source,'export.mp4',b'video',{'MotionPhoto':1})
        plans=plan_group([video],self.config,self.metadata([video]))
        self.assertEqual(plans[0].destination.name,'fixed.v1.mp4')

    def test_incompatible_motion_filename_templates_fail_before_mutation(self):
        image=self.photo(self.source,'IMG.jpg',b'frame+movie',{'MotionPhoto':1})
        for filename in (' leading-space','bad\\name','bad/name'):
            with self.subTest(filename=filename), patch('sortmedia.core.metadata_for_files',side_effect=self.metadata):
                with self.assertRaises(ValueError):
                    run_job(replace(self.config,filename=filename,operation='move'),self.root/'.sortmedia',QuietReporter())
            self.assertEqual(image.read_bytes(),b'frame+movie')
            self.assertFalse(list(self.destination.iterdir()))
            self.assertFalse((self.root/'.sortmedia').exists())
