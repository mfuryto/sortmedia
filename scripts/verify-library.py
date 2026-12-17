#!/usr/bin/env python3
"""Reproducible temporary-library verification; never operates on user media."""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import resource
import sqlite3
import shutil
import struct
import sys
import tempfile
import time
from unittest.mock import patch
import zlib

from sortmedia import __version__
from sortmedia.config import JobConfig
from sortmedia.core import run_job
from sortmedia.history import undo_run
from sortmedia import history
from sortmedia.reporting import QuietReporter


def png(index):
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind+data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'tEXt', b'Description\0Sortmedia fixture ' + str(index).encode())
            + chunk(b'IDAT', zlib.compress(b'\0\xff\0\0')) + chunk(b'IEND', b''))


def library(root, groups):
    for index in range(groups):
        folder = root / f'{index // 50:05d}'
        folder.mkdir(parents=True, exist_ok=True)
        stem = f'IMG_20240102_030405_{index:06d}'
        (folder/(stem+'.png')).write_bytes(png(index))
        (folder/(stem+'.xmp')).write_text(f'<metadata id="{index}"/>')
        (folder/(stem+'.PNG.xmp')).write_text(f'<edit id="{index}"/>')


def manifest(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--groups', type=int, default=3500, help='three files per group (default: 10500 files)')
    parser.add_argument('--apply-groups', type=int, default=100, help='sample groups for copy/move plus undo')
    parser.add_argument('--metadata', choices=('exiftool', 'simulated'), default='exiftool')
    parser.add_argument('--work-dir', type=Path, help='parent for an automatically cleaned temporary library')
    parser.add_argument('--report', type=Path, help='also save the JSON result to this file')
    args = parser.parse_args()
    if args.groups < 1 or not 1 <= args.apply_groups <= args.groups:
        parser.error('require 1 <= apply-groups <= groups')
    if args.metadata == 'exiftool' and not shutil.which('exiftool'):
        parser.error('ExifTool is unavailable; use --metadata simulated to isolate filesystem/planning verification')
    implementation = {
        name: hashlib.sha256((Path(history.__file__).parent/name).read_bytes()).hexdigest()
        for name in ('history.py','journal_store.py')
    }
    measurements = {}
    journal_measurements = {}
    phase = None
    save_json = history._save_json
    def measured_save(path, data):
        stats = journal_measurements.setdefault(phase, dict(calls=0, completed=0, seconds=0.0, cumulative_bytes=0, peak_snapshot_bytes=0))
        stats['calls'] += 1
        start = time.monotonic()
        try:
            result = save_json(path, data)
            file_size = path.stat().st_size
            size = getattr(data, "last_payload_bytes", file_size)
            stats["backend"] = "sqlite-v3" if hasattr(data, "last_payload_bytes") else "atomic-json"
            stats["peak_file_bytes"] = max(stats.get("peak_file_bytes", 0), file_size)
            stats['completed'] += 1
            stats['cumulative_bytes'] += size
            stats['peak_snapshot_bytes'] = max(stats['peak_snapshot_bytes'], size)
            return result
        finally:
            stats['seconds'] += time.monotonic() - start
    def timed(name, function):
        nonlocal phase
        phase = name
        print(f"Verifying {name}...", file=sys.stderr, flush=True)
        start = time.monotonic()
        try:
            return function()
        finally:
            measurements[name] = round(time.monotonic() - start, 3)
            phase = None
    with tempfile.TemporaryDirectory(prefix='sortmedia-verify-', dir=args.work_dir) as directory:
        root = Path(directory)
        timed('create_library_seconds', lambda: library(root/'large', args.groups))
        original = manifest(root/'large')
        config = JobConfig(root/'large',root/'large-archive',recursive=True,duplicates='rename')
        def simulated(paths):
            return {path:{'DateTimeOriginal':'2024:01:02 03:04:05'} for path in paths}
        from contextlib import nullcontext
        metadata = patch('sortmedia.core.metadata_for_files', side_effect=simulated) if args.metadata == 'simulated' else nullcontext()
        with metadata, patch('sortmedia.history._save_json', side_effect=measured_save):
            result = timed('large_preview_seconds', lambda: run_job(config,root/'state',QuietReporter()))
            require(result == (args.groups*3,0), f'Unexpected large preview counts: {result}')
            require(manifest(root/'large') == original, 'Preview changed input media')
            require(not (root/'state').exists() and not (root/'large-archive').exists(), 'Preview created output/history')
            library(root/'sample',args.apply_groups)
            sample = manifest(root/'sample')
            config = replace(config,source=root/'sample',destination=root/'sample-archive')
            for operation in ('copy','move'):
                expected = (args.apply_groups*3,0)
                result = timed(operation+'_seconds',lambda:run_job(replace(config,operation=operation),root/'state',QuietReporter()))
                require(result == expected, f'Unexpected {operation} counts: {result}')
                output = manifest(root/'sample-archive')
                require(len(output) == len(sample) and sorted(output.values()) == sorted(sample.values()), 'Output hashes differ')
                if operation == 'move':
                    require(manifest(root/'sample') == {}, 'Move left source files behind')
                else:
                    require(manifest(root/'sample') == sample, 'Copy changed input files')
                _,count = timed(operation+'_undo_seconds',lambda:undo_run(root/'state'))
                require(count == len(sample), 'Unexpected undo count')
                require(manifest(root/'sample') == sample, 'Undo did not restore originals')
                require(manifest(root/'sample-archive') == {}, 'Undo left published files behind')
        report = dict(status='passed',source_version=__version__,metadata=args.metadata,
                      preview_files=len(original),files_per_apply=len(sample),operations=['copy','move','undo'],
                      filesystem=shutil.disk_usage(root)._asdict(),peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                      timings=measurements, journal=journal_measurements,
                      journal_implementation_sha256=implementation, sqlite_version=sqlite3.sqlite_version,
                      journal_metric_scope='Durable save wall time; logical JSON payload bytes submitted per transaction (changed rows for SQLite, full snapshot for legacy JSON), excluding SQLite page/rollback-journal amplification; not physical device writes')
        for name, stats in journal_measurements.items():
            stats['seconds'] = round(stats['seconds'], 3)
            stats['wall_fraction'] = round(stats['seconds'] / max(measurements[name], 0.001), 4)
    text = json.dumps(report,indent=2)+'\n'
    if args.report:
        args.report.write_text(text)
    print(text,end='')


if __name__ == '__main__':
    main()
