import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/pull-fedora-image'
DIGEST = 'sha256:' + 'a' * 64
IMAGE = f'registry.fedoraproject.org/fedora:45@{DIGEST}'
MIRROR = f'quay.io/fedora/fedora:45@{DIGEST}'


class PullFedoraImage(unittest.TestCase):
    def pull(self, image, answers):
        """Run the script with a docker that succeeds only for the calls listed in answers."""
        with tempfile.TemporaryDirectory() as directory:
            docker = Path(directory) / 'docker'
            docker.write_text('#!/bin/bash\n'
                              f'echo "${{@: -1}}" >> {directory}/calls\n'
                              f'case " {answers} " in *" $(wc -l < {directory}/calls) "*) exit 0;; esac; exit 1\n')
            docker.chmod(0o755)
            run = subprocess.run([SCRIPT, image], capture_output=True, text=True,
                                 env=os.environ | {'PATH': f'{directory}:{os.environ["PATH"]}',
                                                   'PULL_DELAY': '0', 'PULL_ATTEMPTS': '3'})
            calls = Path(directory) / 'calls'
            return run.returncode, run.stdout.strip(), calls.read_text().split() if calls.exists() else []

    def test_registry_first(self):
        self.assertEqual(self.pull(IMAGE, '1'), (0, IMAGE, [IMAGE]))

    def test_mirror_when_the_registry_does_not_answer(self):
        self.assertEqual(self.pull(IMAGE, '2'), (0, MIRROR, [IMAGE, MIRROR]))

    def test_tries_again_and_then_fails(self):
        self.assertEqual(self.pull(IMAGE, '5'), (0, IMAGE, [IMAGE, MIRROR] * 2 + [IMAGE]))
        self.assertEqual(self.pull(IMAGE, ''), (1, '', [IMAGE, MIRROR] * 3))

    def test_refuses_an_image_without_a_digest(self):
        self.assertEqual(self.pull('registry.fedoraproject.org/fedora:45', '1'), (2, '', []))

    def test_every_publishing_job_fetches_before_use(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/publish.yml').read_text())['jobs']
        for name, job in jobs.items():
            runs = [step.get('run', '') for step in job.get('steps', [])]
            uses = [i for i, run in enumerate(runs) if '$FEDORA_IMAGE' in run and 'pull-fedora-image' not in run]
            if uses:
                fetch = [i for i, run in enumerate(runs) if 'scripts/pull-fedora-image' in run]
                self.assertTrue(fetch and fetch[0] < uses[0], name)


if __name__ == '__main__':
    unittest.main()
