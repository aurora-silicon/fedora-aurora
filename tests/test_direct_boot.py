"""Run aurora-direct-boot's RPM %check suite in repository source checks too."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    'direct_boot_tests', Path(__file__).resolve().parents[1] / 'packages/update-aura/test_direct_boot.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromModule(module)
