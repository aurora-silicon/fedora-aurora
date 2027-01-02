"""Checks for the patched Fedora GameMode package."""
import configparser
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH_NAME = '0001-do-not-limit-games-to-cores-with-l3.patch'


class GameModePackageTests(unittest.TestCase):
    def test_spec_and_source_pin_match(self):
        pkg = ROOT / 'packages' / 'gamemode'
        spec = (pkg / 'gamemode.spec').read_text()
        pin = json.loads((ROOT / 'sources.json').read_text())['gamemode']
        self.assertEqual(pin['version'], '1.8.2')
        self.assertEqual(pin['archive_file'], 'gamemode-1.8.2.tar.xz')
        self.assertRegex(spec, r'(?m)^Version:\s+1\.8\.2$')
        self.assertRegex(spec, r'(?m)^Release:\s+5%\{\?dist\}\.aurora\d+$')
        self.assertRegex(spec, rf'(?m)^Patch0:\s+{re.escape(PATCH_NAME)}$')
        self.assertIn('%autosetup -p1', spec)
        patch = (pkg / PATCH_NAME).read_text()
        self.assertIn('daemon/gamemode-cpu.c', patch)
        self.assertIn('all_have_l3', patch)
        self.assertIn('Signed-off-by: ', patch)

    def test_fork_excludes_hide_stock_fedora_gamemode(self):
        override = configparser.ConfigParser()
        override.read(ROOT / 'packages/aurora-repos/aurora-forks.repo')
        for section in ('fedora', 'updates*'):
            names = override[section]['excludepkgs'].split()
            self.assertIn('gamemode', names)
            self.assertIn('gamemode-devel', names)


if __name__ == '__main__':
    unittest.main()
