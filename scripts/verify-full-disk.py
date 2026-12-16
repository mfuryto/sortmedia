#!/usr/bin/env python3
"""Fill only a private 4 MiB tmpfs, then verify preflight and runtime recovery.

Requires root and mount namespaces. The parent always creates a new private
mount namespace before starting the worker; no shared filesystem is filled.
"""
import argparse
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from sortmedia.config import JobConfig
from sortmedia.core import execute_job_plan, plan_job, run_job
from sortmedia.fileops import copy_no_replace
from sortmedia.history import list_runs, undo_run
from sortmedia.reporting import QuietReporter


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fill(path):
    with path.open('wb', buffering=0) as stream:
        while True:
            try:
                stream.write(b'x' * 65536)
            except OSError as error:
                if error.errno != errno.ENOSPC:
                    raise
                return


def worker():
    require(os.geteuid() == 0, 'Private tmpfs verification requires root')
    require(os.readlink('/proc/self/ns/mnt') != os.readlink('/proc/1/ns/mnt'), 'Refusing to mount in the initial mount namespace')
    with tempfile.TemporaryDirectory(prefix='sortmedia-full-disk-') as directory:
        root = Path(directory)
        mounted = root/'private-tmpfs'
        mounted.mkdir()
        subprocess.run(['mount','-t','tmpfs','-o','size=4m,mode=0700,nodev,nosuid,noexec','tmpfs',str(mounted)],check=True)
        try:
            require(mounted.stat().st_dev != root.stat().st_dev, 'Expected an isolated filesystem')
            source = root/'source'
            source.mkdir()
            for name in ('a.jpg','b.jpg','b.xmp'):
                (source/name).write_bytes(name.encode() * 32768)
            originals = {path:path.read_bytes() for path in source.iterdir()}
            config = JobConfig(source,mounted/'archive',operation='copy',layout='.')
            state = root/'state'
            filler = mounted/'filler'
            def metadata(paths):
                return {path:{'DateTimeOriginal':'2024:01:02 03:04:05'} for path in paths}
            with patch('sortmedia.core.metadata_for_files',side_effect=metadata):
                plan = plan_job(config,state,QuietReporter())
                fill(filler)
                try:
                    execute_job_plan(plan,QuietReporter())
                except OSError as error:
                    require('Insufficient space' in str(error), f'Unexpected preflight error: {error}')
                else:
                    raise RuntimeError('Full filesystem was not rejected by preflight')
                require(not state.exists(), 'Rejected preflight created history')
                require({p:p.read_bytes() for p in source.iterdir()} == originals,'Preflight changed sources')
                filler.unlink()
                def fill_before_second_group(src,dst,**kwargs):
                    if src.name == 'b.jpg':
                        fill(filler)
                    return copy_no_replace(src,dst,**kwargs)
                with patch('sortmedia.core.copy_no_replace',side_effect=fill_before_second_group):
                    try:
                        run_job(config,state,QuietReporter())
                    except OSError as error:
                        require(error.errno == errno.ENOSPC,f'Expected kernel ENOSPC, got {error}')
                    else:
                        raise RuntimeError('Transfer unexpectedly succeeded on a full filesystem')
                require(list_runs(state)[0]['status'] == 'failed','Failed run was not journaled')
                require(len(list((mounted/'archive').glob('*.jpg'))) == 1,'Previous group not retained')
                require(not list((mounted/'archive').glob('.sortmedia-copy-*')),'Staging file leaked')
                require({p:p.read_bytes() for p in source.iterdir()} == originals,'ENOSPC changed sources')
                filler.unlink()
                require(undo_run(state)[1] == 1,'Previous group could not be undone')
                require(not list((mounted/'archive').iterdir()),'Undo left media behind')
                require({p:p.read_bytes() for p in source.iterdir()} == originals,'Undo changed source bytes')
            return dict(status='passed',filesystem='private tmpfs',capacity_bytes=4*1024*1024,
                        checks=['real-full-filesystem-preflight','runtime-kernel-ENOSPC','staging-cleanup','source-preservation','journal-and-undo'])
        finally:
            subprocess.run(['umount',str(mounted)],check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(),indent=2))
        return
    # unshare's private propagation prevents mounts from propagating to the host.
    result = subprocess.run(['unshare','--mount','--propagation','private',sys.executable,
                             str(Path(__file__).resolve()),'--worker'],capture_output=True,text=True)
    if result.returncode:
        print(result.stderr, file=sys.stderr, end='')
        raise RuntimeError('Isolated full-disk verification could not complete; see diagnostics above')
    report = json.loads(result.stdout)
    text = json.dumps(report,indent=2)+'\n'
    if args.report:
        args.report.write_text(text)
    print(text,end='')


if __name__ == '__main__':
    main()
