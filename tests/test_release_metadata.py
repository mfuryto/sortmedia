"""Release metadata must agree across runtime, build tools and package formats."""
from pathlib import Path
import re
import unittest

from sortmedia import __version__
from sortmedia.config import tomllib

ROOT = Path(__file__).resolve().parents[1]


class ReleaseMetadataTests(unittest.TestCase):
    def test_all_active_package_versions_match_runtime(self):
        self.assertEqual(tomllib.loads((ROOT/'pyproject.toml').read_text())['project']['version'],__version__)
        patterns = {
            'packaging/debian/control': r'^Version: (.+)-1$',
            'packaging/rpm/sortmedia.spec': r'^Version:\s+(\S+)$',
            'packaging/arch/PKGBUILD': r'^pkgver=(.+)$',
            'packaging/alpine/APKBUILD': r'^pkgver=(.+)$',
            'scripts/build-deb.sh': r'^version="(.+)-1"$',
            'scripts/build-tar.sh': r'^version="(.+)"$',
            'man/sortmedia.1': r'"sortmedia ([^"]+)"',
        }
        for file,pattern in patterns.items():
            with self.subTest(file=file):
                match = re.search(pattern,(ROOT/file).read_text(),re.MULTILINE)
                self.assertIsNotNone(match)
                self.assertEqual(match.group(1),__version__)
        for file in ('.github/workflows/packages.yml','scripts/build-rpm.sh'):
            self.assertIn('sortmedia-'+__version__,(ROOT/file).read_text())
