"""Chromium: Fedora's recipe with VA-API enabled on aarch64 for Apple AVD."""
import importlib.util
import json
import os
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'packages' / 'chromium'
_spec = importlib.util.spec_from_file_location('importer', ROOT / 'scripts/import-fedora-chromium.py')
importer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(importer)

FEDORA_SPEC = """\
%global use_vaapi 1
%global use_v4l2_codec 0
%ifarch aarch64
%if 0%{?fedora} >= 36
%global use_vaapi 0
%global use_v4l2_codec 1
%endif
%endif
Version: 159.0.8154.112
Release: 1%{?dist}

%description
Chromium
%changelog
* Tue Dec 22 2026 Fedora Packager <p@example.invalid> - 159.0.8154.112-1
- Update
"""

FEDORA_CONF = """\
case "$GRAPHIC_DRIVER" in
   *)
      ENABLE_FEATURES+=",AcceleratedVideoEncoder"
      ;;
esac
"""


class ChromiumRecipeTests(unittest.TestCase):
    def test_spec_edit_enables_vaapi_on_aarch64_and_marks_heavy(self):
        text = importer.edit_spec(FEDORA_SPEC, '0' * 40, 'Thu Dec 24 2026')
        self.assertTrue(text.startswith('# aurora-builder: heavy\n'))
        self.assertIn('Release: 1%{?dist}.aurora1\n', text)
        self.assertIn('%ifarch aarch64\n%if 0%{?fedora} >= 36\n%global use_vaapi 1\n%global use_v4l2_codec 0\n%endif\n%endif', text)
        self.assertIn('* Thu Dec 24 2026 Ryan Murray <ryan@aurorasilicon.org> - 159.0.8154.112-1.aurora1\n', text)

    def test_spec_edit_refuses_unknown_recipe(self):
        for old, new in [
            ('%global use_vaapi 0\n%global use_v4l2_codec 1\n', ''),
            ('Release: 1%{?dist}', 'Release: 1'),
        ]:
            with self.subTest(removed=old), self.assertRaises(SystemExit):
                importer.edit_spec(FEDORA_SPEC.replace(old, new), '0' * 40, 'Thu Dec 24 2026')

    def test_conf_edit_adds_vulkan_vaapi_and_vbr_flags(self):
        text = importer.edit_conf(FEDORA_CONF)
        self.assertIn(
            'ENABLE_FEATURES+=",AcceleratedVideoEncoder,ChromeOSHWVBREncoding,VaapiIgnoreDriverChecks"',
            text,
        )

    def test_imported_recipe_is_heavy_with_aarch64_vaapi_and_lookaside(self):
        spec = (PACKAGE / 'chromium.spec').read_text()
        self.assertTrue(spec.startswith('# aurora-builder: heavy\n'))
        self.assertRegex(spec, r'(?m)^Release:\s+\d+%\{\?dist\}\.aurora\d+$')
        self.assertIn('%ifarch aarch64\n%if 0%{?fedora} >= 36\n%global use_vaapi 1\n%global use_v4l2_codec 0\n%endif\n%endif', spec)
        conf = (PACKAGE / 'chromium.conf').read_text()
        self.assertIn('VaapiIgnoreDriverChecks', conf)
        self.assertIn('ChromeOSHWVBREncoding', conf)
        for directory in (PACKAGE, PACKAGE / 'f45'):
            pin = json.loads((directory / 'distgit.json').read_text())
            self.assertRegex(pin['commit'], r'^[0-9a-f]{40}$')
            self.assertEqual(pin['repository'], importer.REPOSITORY)
        for line in (PACKAGE / 'sources').read_text().splitlines():
            self.assertRegex(line, r'^SHA512 \([A-Za-z0-9._+-]+\) = [0-9a-f]{128}$')
        self.assertTrue(os.access(PACKAGE / 'chromium-browser.sh', os.X_OK))
        self.assertFalse(os.access(PACKAGE / 'chromium.spec', os.X_OK))


if __name__ == '__main__':
    unittest.main()
