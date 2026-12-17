"""The verification tool must emit complete, reusable journal measurements."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class VerificationReportTests(unittest.TestCase):
    def test_profile_covers_all_durable_write_and_undo_phases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = root/'report.json'
            result = subprocess.run([sys.executable,str(ROOT/'scripts/verify-library.py'),
                '--groups','2','--apply-groups','2','--metadata','simulated',
                '--work-dir',str(root),'--report',str(report)],
                cwd=ROOT,env=dict(os.environ,PYTHONPATH=str(ROOT/'src')),
                check=True,capture_output=True,text=True,timeout=30)
            data = json.loads(report.read_text())
            self.assertEqual(json.loads(result.stdout),data)
            self.assertEqual(data['status'],'passed')
            self.assertEqual(data['files_per_apply'],6)
            self.assertEqual(set(data['journal']),{'copy_seconds','move_seconds','copy_undo_seconds','move_undo_seconds'})
            for phase in data['journal'].values():
                self.assertEqual(phase['backend'],'sqlite-v3')
                self.assertLess(phase['peak_snapshot_bytes'],phase['peak_file_bytes'])
                self.assertGreater(phase['calls'],0)
                self.assertEqual(phase['calls'],phase['completed'])
                self.assertGreater(phase['peak_snapshot_bytes'],0)
                self.assertGreaterEqual(phase['cumulative_bytes'],phase['peak_snapshot_bytes'])
                self.assertGreaterEqual(phase['seconds'],0)
            self.assertEqual(list(root.iterdir()),[report])
