# SPDX-License-Identifier: MPL-2.0
"""Check the shell lock and timeout against a fake Docker executable."""
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class JobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'repos').mkdir()
        (self.base / 'graphify-state').mkdir()
        (self.base / 'bin').mkdir()
        fake = self.base / 'bin/docker'
        fake.write_text('#!/bin/bash\necho "$1" >> "$TEST_DOCKER_LOG"\n'
                        'if [ "$1" = run ]; then exec sleep 30; fi\nexit 0\n')
        fake.chmod(0o755)
        envfile = self.base / 'test.env'
        envfile.write_text('GRAPHIFY_LLM_KEY=test-key\n')
        self.env = {**os.environ, 'PATH': str(self.base / 'bin') + ':' + os.environ['PATH'],
                    'BRAIN_DIR': str(self.base), 'SECOND_BRAIN_ENV_FILE': str(envfile),
                    'GRAPHIFY_IMAGE': 'test-image', 'GRAPHIFY_JOB_SECONDS': '1',
                    'TEST_DOCKER_LOG': str(self.base / 'calls')}
        self.script = Path(__file__).resolve().parents[1] / 'scripts' / 'graphify' / 'update-graphs.sh'

    def test_locked_job_does_not_start_docker(self):
        with (self.base / 'graphify-state/update.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p = subprocess.run(['bash', self.script], env=self.env, capture_output=True,
                               text=True, timeout=5)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('already running', p.stdout)
        self.assertFalse((self.base / 'calls').exists())

    def test_timeout_stops_container_and_releases_lock(self):
        p = subprocess.run(['bash', self.script], env=self.env, capture_output=True,
                           text=True, timeout=5)
        self.assertEqual(p.returncode, 124, p.stderr)
        self.assertEqual((self.base / 'calls').read_text().splitlines(), ['run', 'stop'])
        with (self.base / 'graphify-state/update.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


if __name__ == '__main__':
    unittest.main()
