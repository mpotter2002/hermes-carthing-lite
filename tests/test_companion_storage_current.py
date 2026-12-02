"""Exercise the configured current Hermes source against an isolated real store."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CurrentStorageTests(unittest.TestCase):
    def test_current_facade_root_and_compression_lookup_are_read_only(self):
        source = os.environ.get('HERMES_COMPANION_TEST_SOURCE')
        if not source:
            self.skipTest('Set HERMES_COMPANION_TEST_SOURCE to the current Hermes checkout')
        source_path = Path(source).resolve(strict=True)
        self.assertTrue((source_path / 'persistence_assembly.py').is_file())
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, HERMES_HOME=tmp, PYTHONDONTWRITEBYTECODE='1')
            result = subprocess.run([sys.executable, str(ROOT / 'tests/current_storage_probe.py'),
                                     str(source_path), str(ROOT), tmp],
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {
                'current_facade_exercised': True, 'root': 'bot-root', 'tip': 'bot-tip',
                'database_files_unchanged': True})


if __name__ == '__main__':
    unittest.main()
