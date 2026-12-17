#!/usr/bin/env python3
"""Explicit real-device verification; no media is vendored or uploaded."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import quote
from urllib.request import urlopen

from sortmedia.core import metadata_for_files
from sortmedia.history import undo_run, file_sha256
from sortmedia.motion import motion_photo_evidence
from sortmedia.motion_export import prepare_motion_exports, apply_motion_exports

MANIFEST = Path(__file__).resolve().parents[1] / 'tests/fixtures/motion-devices.json'


def download_samples(directory: Path) -> None:
    manifest = json.loads(MANIFEST.read_text())
    directory.mkdir(parents=True, exist_ok=True)
    for sample in manifest['samples']:
        target = directory / sample['filename']
        if target.exists():
            if target.is_symlink() or file_sha256(target) != sample['sha256']:
                raise ValueError(f'Existing fixture differs; refusing replacement: {target}')
            continue
        url = f"https://raw.githubusercontent.com/NightMean/MotionPhotoSamples/{manifest['revision']}/{quote(sample['upstream_path'])}"
        with tempfile.TemporaryDirectory(dir=directory) as scratch:
            temporary = Path(scratch) / 'download'
            digest = hashlib.sha256()
            size = 0
            with urlopen(url, timeout=60) as response, temporary.open('wb') as output:
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > sample['size']:
                        raise ValueError('Downloaded fixture exceeds pinned size')
                    digest.update(chunk)
                    output.write(chunk)
            if size != sample['size'] or digest.hexdigest() != sample['sha256']:
                raise ValueError('Downloaded fixture does not match pinned SHA-256')
            # Do not replace a file which appeared during the download.
            from sortmedia.fileops import copy_no_replace
            copy_no_replace(temporary, target, expected_digest=sample['sha256'])


def verify_samples(directory: Path) -> dict:
    manifest = json.loads(MANIFEST.read_text())
    samples = manifest['samples']
    paths = [directory / sample['filename'] for sample in samples]
    for path, sample in zip(paths, samples):
        if path.is_symlink() or file_sha256(path) != sample['sha256']:
            raise ValueError(f'Fixture provenance/hash mismatch: {path.name}')
    metadata = metadata_for_files(paths)
    for path, sample in zip(paths, samples):
        record = metadata[path.resolve()]
        if record.get('Model') != sample['model'] or not motion_photo_evidence(record):
            raise ValueError(f'Device identity or Motion Photo evidence missing: {path.name}')
    with tempfile.TemporaryDirectory(prefix='sortmedia-device-test-') as temporary:
        root = Path(temporary)
        source, destination = root/'source', root/'exports'
        source.mkdir()
        destination.mkdir()
        for path in paths:
            shutil.copyfile(path, source/path.name)
        with prepare_motion_exports(source, destination, root/'.sortmedia', temp_directory=root) as exports:
            if len(exports) != len(samples) or list(destination.iterdir()) or (root/'.sortmedia').exists():
                raise ValueError('Preview changed exports/history or missed a device')
            by_name = {sample['filename']: sample for sample in samples}
            for export in exports:
                sample = by_name[export.source.name]
                if (export.digest != sample['video_sha256'] or export.staged.stat().st_size != sample['video_size']):
                    raise ValueError(f'Exported video hash/size mismatch: {export.source.name}')
            apply_motion_exports(exports, destination, root/'.sortmedia')
        for sample in samples:
            if file_sha256(destination/Path(sample['filename']).with_suffix('.mp4')) != sample['video_sha256']:
                raise ValueError('Published video differs from expected device payload')
        if undo_run(root/'.sortmedia')[1] != len(samples) or list(destination.iterdir()):
            raise ValueError('Device export undo failed')
        for sample in samples:
            if file_sha256(source/sample['filename']) != sample['sha256']:
                raise ValueError('Original device photo changed')
    return {'status': 'passed', 'exiftool_version': subprocess.run(['exiftool','-ver'],check=True,capture_output=True,text=True).stdout.strip(), 'repository': manifest['repository'], 'revision': manifest['revision'],
            'scope': 'Public analysis samples, no redistributed media; device identity from upstream and metadata, not independent physical-device capture',
            'checks': ['pinned-source-sha256', 'metadata-detection', 'preview', 'exact-video-sha256', 'batch-publication', 'undo', 'original-preservation'],
            'devices': [{key: sample[key] for key in ('filename','model','layout','sha256','video_sha256')} for sample in samples]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--download', action='store_true', help='explicitly download pinned upstream analysis samples')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.download:
        download_samples(args.directory)
    report = verify_samples(args.directory.resolve())
    if args.report:
        args.report.write_text(json.dumps(report, indent=2)+'\n')
    print('Real-device Motion Photo checks passed: Pixel 9 Pro XL and Galaxy A34 5G')
