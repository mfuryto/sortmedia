"""Pre-1.0 full-job checks; distinguish real OS behavior from fault injection."""
from dataclasses import replace
import errno
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sortmedia import core
from sortmedia.config import JobConfig
from sortmedia.history import list_runs, undo_run
from sortmedia.reporting import QuietReporter


class Events(QuietReporter):
    def __init__(self):
        self.targets = []
    def event(self, kind, **values):
        if kind == 'file':
            self.targets.append(values['destination'])


def metadata(paths):
    return {p: {'DateTimeOriginal': '2024:01:02 03:04:05'} for p in paths}


class ReleaseVerificationTests(unittest.TestCase):
    def test_multi_batch_companion_library_preview_move_and_undo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source'
            originals = {}
            for index in range(150):
                folder = source / str(index // 10)
                folder.mkdir(parents=True, exist_ok=True)
                for suffix in ('.CR3', '.JPG', '.CR3.xmp'):
                    path = folder / (f'IMG_{index:05d}' + suffix)
                    path.write_bytes(f'{index}:{suffix}'.encode())
                    originals[path] = path.read_bytes()
            config = JobConfig(source, root/'archive', recursive=True)
            preview, applied = Events(), Events()
            with patch('sortmedia.core.metadata_for_files', side_effect=metadata) as reader:
                self.assertEqual(core.run_job(config, root/'.sortmedia', preview), (450, 0))
                self.assertEqual([len(call.args[0]) for call in reader.call_args_list], [250, 50])
                self.assertFalse((root/'archive').exists())
                self.assertFalse((root/'.sortmedia').exists())
                self.assertEqual(core.run_job(replace(config, operation='move'), root/'.sortmedia', applied), (450, 0))
            self.assertEqual(preview.targets, applied.targets)
            self.assertFalse([p for p in source.rglob('*') if p.is_file()])
            self.assertEqual(undo_run(root/'.sortmedia')[1], 450)
            self.assertEqual({p: p.read_bytes() for p in source.rglob('*') if p.is_file()}, originals)
            self.assertFalse([p for p in (root/'archive').rglob('*') if p.is_file()])

    @unittest.skipUnless(Path('/dev/full').exists(), '/dev/full is unavailable')
    def test_kernel_enospc_after_partial_copy_rolls_back_group_and_can_undo_prior_group(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source'
            source.mkdir()
            for name in ('a.jpg', 'b.jpg', 'b.xmp'):
                (source/name).write_bytes(name.encode() * 100)
            originals = {p: p.read_bytes() for p in source.iterdir()}
            copy = shutil.copyfileobj
            # fileops opens by descriptor, so classify the stream via /proc.
            def full_by_descriptor(stream, output):
                name = Path(os.readlink(f'/proc/self/fd/{stream.fileno()}')).name
                if name == 'b.xmp':
                    output.write(b'partial')
                    with open('/dev/full', 'wb', buffering=0) as device:
                        device.write(b'cannot fit')
                return copy(stream, output)
            with patch('sortmedia.core.metadata_for_files', side_effect=metadata), patch('sortmedia.fileops.shutil.copyfileobj', side_effect=full_by_descriptor):
                with self.assertRaises(OSError) as raised:
                    core.run_job(JobConfig(source, root/'archive', operation='copy'), root/'.sortmedia', QuietReporter())
            self.assertEqual(raised.exception.errno, errno.ENOSPC)
            self.assertEqual(list_runs(root/'.sortmedia')[0]['status'], 'failed')
            self.assertFalse(list((root/'archive').rglob('.sortmedia-copy-*')))
            self.assertEqual(len(list((root/'archive').rglob('*.jpg'))), 1)
            self.assertEqual(undo_run(root/'.sortmedia')[1], 1)
            self.assertEqual({p: p.read_bytes() for p in source.iterdir()}, originals)
            self.assertFalse([p for p in (root/'archive').rglob('*') if p.is_file()])

    def test_real_permission_denial_prevents_media_and_history_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o777)
            source, target = root/'source', root/'archive'
            source.mkdir(mode=0o755)
            target.mkdir(mode=0o555)
            photo = source/'photo.jpg'
            photo.write_bytes(b'original')
            # Root CI containers must drop privileges for chmod to mean EACCES.
            shutil.copytree(Path(core.__file__).parent, root/'library/sortmedia')
            script = '''
import sys
from pathlib import Path
from sortmedia import core
from sortmedia.config import JobConfig
from sortmedia.reporting import QuietReporter
root = Path(sys.argv[1])
core.metadata_for_files = lambda paths: {p:{} for p in paths}
try:
    core.run_job(JobConfig(root/'source',root/'archive',operation='copy'),root/'.sortmedia',QuietReporter())
except PermissionError:
    sys.exit(0)
sys.exit('Expected real permission denial')
'''
            def unprivileged():
                os.setgroups([])
                os.setgid(65534)
                os.setuid(65534)
            try:
                result = subprocess.run([sys.executable, '-c', script, str(root)],
                    env=dict(os.environ, PYTHONPATH=str(root/'library')), capture_output=True, text=True,
                    preexec_fn=unprivileged if os.geteuid() == 0 else None, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(photo.read_bytes(), b'original')
                self.assertFalse(list(target.iterdir()))
                self.assertFalse((root/'.sortmedia').exists())
            finally:
                target.chmod(0o755)

    def test_real_cross_filesystem_companion_job_and_undo(self):
        try:
            second = tempfile.TemporaryDirectory(prefix='sortmedia-release-', dir='/dev/shm')
        except OSError as error:
            self.skipTest(f'No writable second filesystem: {error}')
        with second, tempfile.TemporaryDirectory() as directory:
            root, destination = Path(directory), Path(second.name)
            if root.stat().st_dev == destination.stat().st_dev:
                self.skipTest('Second filesystem has the same device')
            source = root/'source'
            source.mkdir()
            originals = {}
            for suffix in ('.CR3', '.JPG', '.CR3.xmp'):
                path = source/('IMG'+suffix)
                path.write_bytes(suffix.encode()*32768)
                originals[path] = path.read_bytes()
            with patch('sortmedia.core.metadata_for_files', side_effect=metadata):
                self.assertEqual(core.run_job(JobConfig(source,destination,operation='move'),root/'.sortmedia',QuietReporter()),(3,0))
            self.assertFalse(list(source.iterdir()))
            self.assertEqual({p.read_bytes() for p in destination.rglob('*') if p.is_file()},set(originals.values()))
            self.assertEqual(undo_run(root/'.sortmedia')[1],3)
            self.assertEqual({p:p.read_bytes() for p in source.iterdir()},originals)
            self.assertFalse([p for p in destination.rglob('*') if p.is_file()])

    def test_real_signals_after_move_before_journal_commit_are_recoverable(self):
        for stop in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(signal=stop), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root/'source'
                source.mkdir()
                photo = source/'photo.jpg'
                photo.write_bytes(b'original')
                script = '''
import sys
from pathlib import Path
from sortmedia import core
from sortmedia.config import JobConfig
from sortmedia.reporting import QuietReporter
root = Path(sys.argv[1])
core.metadata_for_files = lambda paths: {p:{} for p in paths}
move = core.move_no_replace
def pending(*args, **kwargs):
    move(*args, **kwargs)
    print('published', flush=True)
    sys.stdin.read(1)
core.move_no_replace = pending
core.run_job(JobConfig(root/'source',root/'archive',operation='move'),root/'.sortmedia',QuietReporter())
'''
                child = subprocess.Popen([sys.executable,'-u','-c',script,str(root)],
                    env=dict(os.environ,PYTHONPATH=str(Path(core.__file__).parents[1])),
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                try:
                    ready,_,_ = select.select([child.stdout],[],[],10)
                    self.assertTrue(ready,'Child did not reach publication barrier')
                    self.assertEqual(child.stdout.readline(),'published\n')
                    child.send_signal(stop)
                    _,errors = child.communicate(timeout=10)
                    self.assertEqual(child.returncode,-stop,errors)
                    self.assertFalse(photo.exists())
                    run, = list_runs(root/'.sortmedia')
                    self.assertEqual(run['status'],'running')
                    self.assertEqual(run['entries'][0]['state'],'pending')
                    self.assertEqual(undo_run(root/'.sortmedia')[1],1)
                    self.assertEqual(photo.read_bytes(),b'original')
                    self.assertFalse([p for p in (root/'archive').rglob('*') if p.is_file()])
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.communicate(timeout=10)
