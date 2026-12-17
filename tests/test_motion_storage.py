import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from sortmedia.history import file_sha256
from sortmedia.motion_storage import (storage_root, staging_directory, playback_directory,
    record_playback, list_old_playback, clean_old_playback, ensure_space, RETENTION_SECONDS)


class MotionStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def cache(self, old=True):
        with playback_directory(self.base) as cache:
            video = cache/'nested'/'video.mp4'
            video.parent.mkdir()
            video.write_bytes(b'original video')
            record_playback(cache, {'nested/video.mp4':file_sha256(video)})
        if old:
            marker = cache/'.motion-playback.json'
            data = json.loads(marker.read_text())
            data['created'] = time.time() - RETENTION_SECONDS - 60
            marker.write_text(json.dumps(data))
        return cache

    def test_custom_private_staging_is_removed_after_exception(self):
        with self.assertRaises(ValueError):
            with staging_directory(self.base) as scratch:
                self.assertEqual(scratch.parent,storage_root(self.base))
                self.assertEqual(scratch.stat().st_mode & 0o777,0o700)
                (scratch/'partial').write_bytes(b'partial')
                raise ValueError('interrupted')
        self.assertFalse(scratch.exists())

    def test_space_reserve_preflight(self):
        with patch('sortmedia.motion_storage.shutil.disk_usage',return_value=shutil._ntuple_diskusage(100,99,1)):
            with self.assertRaisesRegex(OSError,'Insufficient'): ensure_space(self.base,5)

    def test_unsafe_root_symlink_or_permissions_refused(self):
        root=self.base/f'sortmedia-motion-{os.getuid()}'
        root.symlink_to(self.base,target_is_directory=True)
        with self.assertRaises(ValueError):storage_root(self.base)
        root.unlink()
        root.mkdir(mode=0o755)
        with self.assertRaises(ValueError):storage_root(self.base)

    def test_cleanup_only_old_registered_unchanged_playback(self):
        old=self.cache()
        young=self.cache(False)
        foreign=storage_root(self.base)/'unrelated'
        foreign.mkdir()
        (foreign/'keep').write_text('keep')
        with staging_directory(self.base) as active_staging:
            entries=list_old_playback(self.base)
            self.assertEqual([e.path for e in entries],[old])
            self.assertEqual(clean_old_playback(entries,self.base),1)
            self.assertTrue(active_staging.exists())
        self.assertTrue(young.exists())
        self.assertTrue((foreign/'keep').exists())
        self.assertFalse(old.exists())

    def test_modified_foreign_or_symlink_files_excluded(self):
        for alteration in ('changed','extra','symlink','hardlink','directory'):
            cache=self.cache()
            path=cache/'nested'/'video.mp4'
            if alteration=='changed':path.write_bytes(b'edited')
            if alteration=='extra':(cache/'extra.txt').write_text('not ours')
            if alteration=='directory':(cache/'unrelated').mkdir()
            if alteration=='symlink':
                path.unlink()
                path.symlink_to(self.base/'private')
            if alteration=='hardlink':os.link(path,self.base/f'linked-{cache.name}')
            self.assertNotIn(cache,[entry.path for entry in list_old_playback(self.base)])

    def test_active_lease_excluded(self):
        cache=self.cache()
        with (cache/'.active').open('rb') as lease:
            fcntl.flock(lease,fcntl.LOCK_EX)
            self.assertEqual(list_old_playback(self.base),())

    def test_revalidation_refuses_changed_preview_and_outside_paths(self):
        cache=self.cache()
        entries=list_old_playback(self.base)
        (cache/'nested'/'video.mp4').write_bytes(b'changed after preview')
        with self.assertRaises(ValueError):clean_old_playback(entries,self.base)
        self.assertTrue(cache.exists())
        other=self.base/'other'
        other.mkdir()
        with self.assertRaises(ValueError):clean_old_playback(entries,other)

    def test_unmarked_bad_manifest_and_directory_symlink_not_removed(self):
        root=storage_root(self.base)
        (root/'playback-unmarked').mkdir(mode=0o700)
        (root/'playback-link').symlink_to(self.base,target_is_directory=True)
        cache=self.cache()
        (cache/'.motion-playback.json').write_text('{bad')
        self.assertEqual(list_old_playback(self.base),())
