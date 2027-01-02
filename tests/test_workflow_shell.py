import subprocess
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[1]


class WorkflowShellTests(unittest.TestCase):
    @unittest.skipIf(yaml is None, 'PyYAML is not installed')
    def test_every_bash_step_parses(self):
        # An apostrophe in a comment inside a quoted `bash -c '...'` block ends
        # the block early. The step then fails only when somebody publishes.
        steps = 0
        for workflow in sorted((ROOT / '.github' / 'workflows').glob('*.yml')):
            for name, job in yaml.safe_load(workflow.read_text())['jobs'].items():
                for number, step in enumerate(job.get('steps', [])):
                    if 'run' not in step or not step.get('shell', 'bash').startswith('bash'):
                        continue
                    steps += 1
                    with self.subTest(workflow=workflow.name, job=name, step=step.get('name', number)):
                        result = subprocess.run(['bash', '-n'], input=step['run'], capture_output=True, text=True)
                        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(steps, 0)


if __name__ == '__main__':
    unittest.main()
