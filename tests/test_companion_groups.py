from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sortmedia.companions import group_members
from sortmedia.config import JobConfig
from sortmedia.core import plan_group, run_job
from sortmedia.history import list_runs, undo_run
from sortmedia.normalize import plan_filename_normalization, apply_filename_normalization
from sortmedia.reporting import QuietReporter
from sortmedia.fileops import move_no_replace


class Events(QuietReporter):
    def __init__(self): self.files = []; self.duplicates = []
    def event(self, kind, **values):
        if kind == 'file': self.files.append((Path(values['source']), Path(values['destination'])))
        if kind == 'duplicate': self.duplicates.append(values)


def make_group(directory, stem='IMG', marker=''):
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for suffix in ('.CR3', '.JPG', '.XMP', '.CR3.xmp', '.JPG.xmp'):
        path = directory / (stem + suffix); path.write_bytes((marker + suffix).encode()); paths.append(path)
    return paths


def metadata(paths):
    return {path: {'DateTimeOriginal': '2024:01:02 03:04:05'} for path in paths}


class CompanionGroupTests(unittest.TestCase):
    def test_qualified_and_generic_sidecars_have_distinct_roles(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); paths = make_group(root, 'IMG.v1')
            members = group_members(paths[:2])
            self.assertEqual({m.suffix for m in members}, {'.cr3', '.jpg', '.xmp', '.cr3.xmp', '.jpg.xmp'})
            plans = plan_group(paths[:2], JobConfig(root, root / 'out'), metadata(paths))
            self.assertEqual({p.destination.name for p in plans}, {'2024-01-02_03-04-05_IMG.v1' + suffix for suffix in ('.cr3', '.jpg', '.xmp', '.cr3.xmp', '.jpg.xmp')})

    def test_copy_and_move_preserve_all_bytes_and_undo_original_names(self) -> None:
        for operation in ('copy', 'move'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); paths = make_group(root / 'src'); original = {p: p.read_bytes() for p in paths}
                with patch('sortmedia.core.metadata_for_files', return_value=metadata(paths)):
                    self.assertEqual(run_job(JobConfig(root/'src', root/'out', operation=operation), root/'.sortmedia', QuietReporter()), (5, 0))
                target = root / 'out/2024/01/02'
                for source in paths:
                    suffix = next(member.suffix for member in group_members(paths[:2]) if member.source == source) if operation == 'copy' else '.' + source.name.split('.', 1)[1].lower()
                    self.assertEqual((target / ('2024-01-02_03-04-05_IMG' + suffix)).read_bytes(), original[source])
                self.assertEqual(undo_run(root/'.sortmedia')[1], 5)
                for path, content in original.items(): self.assertEqual(path.read_bytes(), content)
                self.assertFalse(list(target.glob('*')))

    def test_collision_in_any_member_renames_entire_group(self) -> None:
        for mode in ('rename', 'hash'):
            for suffix in ('.jpg', '.cr3.xmp', '.xmp', '.JPG'):
                with self.subTest(mode=mode, suffix=suffix), tempfile.TemporaryDirectory() as directory:
                    root=Path(directory);paths=make_group(root/'src');target=root/'out/2024/01/02';target.mkdir(parents=True)
                    existing=target/('2024-01-02_03-04-05_IMG'+suffix);existing.write_bytes(b'existing')
                    with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                        self.assertEqual(run_job(JobConfig(root/'src',root/'out',operation='copy',duplicates=mode),root/'.sortmedia',QuietReporter()),(5,0))
                    self.assertEqual(existing.read_bytes(),b'existing')
                    self.assertEqual({p.name for p in target.iterdir() if p != existing},{'2024-01-02_03-04-05_IMG_2'+m.suffix for m in group_members(paths[:2])})

    def test_collision_counter_checks_every_qualified_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');target=root/'out/2024/01/02';target.mkdir(parents=True)
            for name in ('2024-01-02_03-04-05_IMG.jpg','2024-01-02_03-04-05_IMG_2.cr3.xmp'):(target/name).write_bytes(b'occupied')
            plans=plan_group(paths[:2],JobConfig(root/'src',root/'out',duplicates='rename'),metadata(paths))
            self.assertTrue(all(p.destination.name.startswith('2024-01-02_03-04-05_IMG_3.') for p in plans))

    def test_skip_collision_skips_all_members(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');target=root/'out/2024/01/02';target.mkdir(parents=True)
            existing=target/'2024-01-02_03-04-05_IMG.cr3.xmp';existing.write_bytes(b'existing')
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(root/'src',root/'out',operation='move',duplicates='skip'),root/'.sortmedia',QuietReporter()),(0,5))
            self.assertEqual(list(target.iterdir()),[existing]);self.assertTrue(all(p.exists() for p in paths))

    def test_partial_duplicate_does_not_split_group(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');out=root/'out';out.mkdir()
            duplicate=out/'other.cr3';duplicate.write_bytes(paths[0].read_bytes())
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(root/'src',out,operation='move'),root/'.sortmedia',QuietReporter()),(5,0))
            self.assertFalse(any(p.exists() for p in paths));self.assertTrue(duplicate.exists())
            self.assertEqual(undo_run(root/'.sortmedia')[1],5)
            self.assertTrue(all(p.exists() for p in paths))

    def test_complete_duplicate_group_elsewhere_skips_all_members(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');existing=make_group(root/'out/old','OTHER')
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(root/'src',root/'out',operation='move'),root/'.sortmedia',QuietReporter()),(0,5))
            self.assertTrue(all(p.exists() for p in paths));self.assertEqual(len(list((root/'out').rglob('*.*'))),5)

    def test_changed_sidecar_keeps_the_whole_new_group(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');existing=make_group(root/'out/2024/01/02','2024-01-02_03-04-05_IMG')
            existing[3].write_bytes(b'old edit settings')
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(root/'src',root/'out',operation='copy'),root/'.sortmedia',QuietReporter()),(5,0))
            self.assertEqual(existing[3].read_bytes(),b'old edit settings')
            target=root/'out/2024/01/02'
            for member in group_members(paths[:2]): self.assertEqual((target/('2024-01-02_03-04-05_IMG_2'+member.suffix)).read_bytes(),member.source.read_bytes())

    def test_preview_and_apply_reserve_the_same_complete_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src/one',marker='one')+make_group(root/'src/two',marker='two')
            preview=Events();actual=Events()
            settings=dict(source=root/'src',destination=root/'out',recursive=True,filename='fixed.v1')
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(**settings),root/'.sortmedia',preview),(10,0))
                self.assertFalse((root/'out').exists())
                self.assertEqual(run_job(JobConfig(**settings,operation='copy'),root/'.sortmedia',actual),(10,0))
            self.assertEqual(preview.files,actual.files)
            self.assertEqual({target.name for _,target in actual.files},{base+suffix for base in ('fixed.v1','fixed.v1_2') for suffix in ('.cr3','.jpg','.xmp','.cr3.xmp','.jpg.xmp')})

    def test_duplicate_source_groups_are_skipped_consistently_in_preview(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src/one')+make_group(root/'src/two')
            settings=dict(source=root/'src',destination=root/'out',recursive=True)
            preview=Events();actual=Events()
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(**settings),root/'.sortmedia',preview),(5,5))
                self.assertEqual(run_job(JobConfig(**settings,operation='copy'),root/'.sortmedia',actual),(5,5))
            self.assertEqual(preview.files,actual.files)

    def test_normalization_preserves_qualified_owners_and_is_repeatable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root,'2020-01-02_03-04-05_IMG.v1');originals={p:p.read_bytes() for p in paths}
            config=JobConfig(root,root)
            with patch('sortmedia.normalize.metadata_for_files',return_value=metadata(paths)):
                plans,count=plan_filename_normalization(root,config)
            self.assertEqual((len(plans),count),(5,5));run,_=apply_filename_normalization(root,plans)
            targets={root/('2024-01-02_03-04-05_IMG.v1'+suffix) for suffix in ('.cr3','.jpg','.xmp','.cr3.xmp','.jpg.xmp')}
            self.assertTrue(all(p.exists() for p in targets))
            with patch('sortmedia.normalize.metadata_for_files',return_value=metadata(targets)):
                self.assertEqual(plan_filename_normalization(root,config),([],5))
            undo_run(root/'.sortmedia',run)
            for path,content in originals.items():self.assertEqual(path.read_bytes(),content)

    def test_qualified_match_takes_precedence_over_another_group_stem(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);raw=root/'photo.CR3';jpeg=root/'photo.CR3.jpg';sidecar=root/'photo.CR3.xmp'
            for path in (raw,jpeg,sidecar):path.write_bytes(path.name.encode())
            self.assertIn(sidecar,[m.source for m in group_members([raw])])
            self.assertNotIn(sidecar,[m.source for m in group_members([jpeg])])
            with patch('sortmedia.core.metadata_for_files',return_value=metadata([raw,jpeg])):
                self.assertEqual(run_job(JobConfig(root,root/'out',operation='copy'),root/'.sortmedia',QuietReporter()),(3,0))

    def test_orphan_and_symlink_sidecars_are_left_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);media=root/'IMG.CR3';media.write_bytes(b'raw');orphan=root/'IMG.JPG.xmp';orphan.write_bytes(b'orphan')
            (root/'IMG.xmp').symlink_to(orphan)
            self.assertEqual([m.source for m in group_members([media])],[media])
            with patch('sortmedia.core.metadata_for_files',return_value=metadata([media])):
                self.assertEqual(run_job(JobConfig(root,root/'out',operation='move'),root/'.sortmedia',QuietReporter()),(1,0))
            self.assertEqual(orphan.read_bytes(),b'orphan');self.assertTrue((root/'IMG.xmp').is_symlink())

    def test_ambiguous_case_only_members_abort_before_mutation(self) -> None:
        for names in (('photo.CR3','PHOTO.cr3'),('photo.xmp','PHOTO.XMP')):
            with self.subTest(names=names),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);media=root/'photo.JPG';media.write_bytes(b'jpg')
                for name in names:(root/name).write_bytes(name.encode())
                with patch('sortmedia.core.metadata_for_files',return_value={}):
                    with self.assertRaisesRegex(ValueError,'Ambiguous'):run_job(JobConfig(root,root/'out',operation='move'),root/'.sortmedia',QuietReporter())
                self.assertTrue(media.exists());self.assertFalse((root/'out').exists());self.assertFalse((root/'.sortmedia').exists())

    def test_failed_group_move_rolls_back_all_members(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');originals={p:p.read_bytes() for p in paths}
            def fail_jpeg(source,target,**kwargs):
                if source.suffix=='.JPG':raise OSError('simulated write error')
                move_no_replace(source,target,**kwargs)
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)),patch('sortmedia.core.move_no_replace',side_effect=fail_jpeg):
                with self.assertRaises(OSError):run_job(JobConfig(root/'src',root/'out',operation='move'),root/'.sortmedia',QuietReporter())
            for path,content in originals.items():self.assertEqual(path.read_bytes(),content)
            self.assertFalse(list((root/'out').rglob('*.*')))
            self.assertEqual(list_runs(root/'.sortmedia')[0]['status'],'failed')

    def test_qualified_video_sidecars_follow_leave_and_trash_policy(self) -> None:
        for policy in ('leave','trash'):
            with self.subTest(policy=policy),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);source=root/'src';source.mkdir();paths=[]
                for suffix in ('.HEIC','.MOV','.MOV.xmp','.xmp'):
                    path=source/('IMG'+suffix);path.write_bytes(suffix.encode());paths.append(path)
                values=metadata(paths)
                for path in paths[:2]:values[path]['ContentIdentifier']='LIVE'
                with patch('sortmedia.core.metadata_for_files',return_value=values):
                    result=run_job(JobConfig(source,root/'out',operation='copy',live_photo_videos=policy),root/'.sortmedia',QuietReporter())
                self.assertEqual(result,(2,2) if policy=='leave' else (4,0))
                self.assertEqual(paths[2].exists(),policy=='leave')
                undo_run(root/'.sortmedia')
                self.assertTrue(all(p.exists() for p in paths))

    def test_exact_duplicates_in_internal_trash_do_not_suppress_group(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);paths=make_group(root/'src');make_group(root/'out/.sortmedia/trash/old','OTHER')
            with patch('sortmedia.core.metadata_for_files',return_value=metadata(paths)):
                self.assertEqual(run_job(JobConfig(root/'src',root/'out',operation='copy'),root/'.sortmedia',QuietReporter()),(5,0))


if __name__=='__main__':unittest.main()
