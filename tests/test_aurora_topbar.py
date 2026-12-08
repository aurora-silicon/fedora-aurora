import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-platform'


class AuroraTopBarTests(unittest.TestCase):
    def test_packaging_and_schema_override(self):
        spec = (PKG / 'aurora-platform.spec').read_text()
        for name in (
            'aurora-topbar-extension.js',
            'aurora-topbar-geometry.js',
            'aurora-topbar-stylesheet.css',
            'aurora-topbar-metadata.json',
            '60_aurora-topbar.gschema.override',
        ):
            self.assertTrue((PKG / name).is_file(), f'missing {name}')
            self.assertRegex(spec, rf'(?m)^Source\d+: {re.escape(name)}$')

        self.assertIn(
            'Recommends: (aurora-gnome-topbar = %{version}-%{release} if gnome-shell)',
            spec,
        )
        files_block = spec.split('%files -n aurora-gnome-topbar', 1)[1].split('%changelog', 1)[0]
        for path in (
            '%{_datadir}/gnome-shell/extensions/aurora-topbar@aurorasilicon.org/extension.js',
            '%{_datadir}/gnome-shell/extensions/aurora-topbar@aurorasilicon.org/geometry.js',
            '%{_datadir}/gnome-shell/extensions/aurora-topbar@aurorasilicon.org/stylesheet.css',
            '%{_datadir}/gnome-shell/extensions/aurora-topbar@aurorasilicon.org/metadata.json',
            '%{_datadir}/glib-2.0/schemas/60_aurora-topbar.gschema.override',
        ):
            self.assertIn(path + '\n', files_block)

        meta = json.loads((PKG / 'aurora-topbar-metadata.json').read_text())
        self.assertEqual(meta['uuid'], 'aurora-topbar@aurorasilicon.org')
        self.assertIn('50', meta['shell-version'])
        self.assertIn('51', meta['shell-version'])

        override = (PKG / '60_aurora-topbar.gschema.override').read_text()
        self.assertIn('[org.gnome.shell]', override)
        self.assertIn("enabled-extensions=['aurora-topbar@aurorasilicon.org']", override)

    def test_no_model_gates_in_extension_sources(self):
        for name in ('aurora-topbar-extension.js', 'aurora-topbar-geometry.js'):
            text = (PKG / name).read_text()
            for forbidden in ('j713', 'j615', 'j616', 'j413', 'k114', 'k116', 'j700', 'panel-k114', 'panel-j'):
                self.assertNotIn(forbidden, text.lower(), f'per-model gate {forbidden} in {name}')

    def test_geometry_and_clock_splitting_in_node(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'node is required to execute geometry.js unit tests')
        geom_url = (PKG / 'aurora-topbar-geometry.js').resolve().as_uri()
        script = f"""
import assert from 'node:assert/strict';
import {{
    KERNEL_PRIVACY_MARGIN_PX,
    SHELL_PRIVACY_MARGIN_LOGICAL,
    computeSplitLayout,
    deriveNotchBandCutout,
    isValidCutout,
    parseCutoutGeometry,
    parseDtCutout,
    projectCutout,
    splitClockText,
}} from {json.dumps(geom_url)};

const panels = [
    {{raw: '3024 1986 1453 16 118 64 32 32 96', attached: false, scales: [1, 1.5, 2]}},
    {{raw: '3472 2266 1677 16 118 64 32 32 96', attached: false, scales: [1, 2]}},
    {{raw: '2560 1664 1125 0 310 58 0 20 64', attached: true, scales: [1, 1.333333, 2]}},
    {{raw: '2880 1864 1286 0 308 55 0 17 64', attached: true, scales: [1, 1.5, 2]}},
    {{raw: '3024 1964 1328 0 368 63 0 20 74', attached: true, scales: [1, 2]}},
    {{raw: '3456 2234 1544 0 368 63 0 20 74', attached: true, scales: [1, 1.333333, 2]}},
];

for (const p of panels) {{
    const c = parseCutoutGeometry(p.raw);
    assert.ok(c && isValidCutout(c));
    for (const s of p.scales) {{
        const w = Math.round(c.panelWidth / s);
        const hShown = Math.round(c.panelHeight / s);
        const hHidden = Math.round((c.panelHeight - c.notchRows) / s);
        const proj = projectCutout(c, w, hShown, 0);
        assert.ok(proj);
        assert.equal(proj.attached, p.attached);
        assert.equal(projectCutout(c, w, hHidden, 0), null);
        assert.equal(projectCutout(c, w, hShown, 2), null);

        const layout = computeSplitLayout({{
            panelWidth: w,
            workAreaOffset: 0,
            cutoutLeft: proj.left,
            cutoutRight: proj.right,
            actorGap: proj.actorGap,
            dateWidth: 58,
            timeWidth: 84,
        }});
        const visDateRight = layout.originX + layout.dateBox.x2 - 3;
        const visTimeLeft = layout.originX + layout.timeBox.x1 + 3;
        assert.ok(visDateRight < proj.left - KERNEL_PRIVACY_MARGIN_PX * proj.scale);
        assert.ok(visTimeLeft > proj.right + KERNEL_PRIVACY_MARGIN_PX * proj.scale);
        assert.ok(visDateRight < proj.left - SHELL_PRIVACY_MARGIN_LOGICAL);
        assert.ok(visTimeLeft > proj.right + SHELL_PRIVACY_MARGIN_LOGICAL);
        const leftGap = proj.left - (layout.originX + layout.dateBox.x2);
        const rightGap = (layout.originX + layout.timeBox.x1) - proj.right;
        assert.ok(Math.abs(leftGap - rightGap) <= 1);
        const arrowX = layout.originX + layout.totalWidth * layout.arrowAlignment;
        assert.ok(Math.abs(arrowX - proj.center) <= 1);
    }}
}}

assert.equal(parseCutoutGeometry('3024 1986 1453 0 118 64 32 32 96'), null);
assert.equal(parseCutoutGeometry('3024 1986 3000 16 118 64 32 32 96'), null);
assert.equal(parseDtCutout(null, null), null);

const nb = new Uint8Array(4);
new DataView(nb.buffer).setUint32(0, 96, false);
const cb = new Uint8Array(32);
const dv = new DataView(cb.buffer);
[3024, 1986, 1453, 16, 118, 64, 32, 32].forEach((v, i) => dv.setUint32(i * 4, v, false));
assert.equal(parseDtCutout(cb, nb).width, 118);

const fb = deriveNotchBandCutout(64, '2560x1664\\n5120x3328\\n');
assert.equal(fb.panelWidth, 2560);
assert.equal(fb.panelHeight, 1664);
assert.equal(fb.width, 320);

const dock = computeSplitLayout({{
    panelWidth: 1280, workAreaOffset: 60,
    cutoutLeft: 562.5, cutoutRight: 717.5, actorGap: 5, dateWidth: 60, timeWidth: 80,
}});
assert.equal(dock.originX + dock.dateBox.x2, 557);
assert.equal(dock.originX + dock.timeBox.x1, 723);

assert.deepEqual(splitClockText('Dec 8\\u2002\\u20073:23 PM', '\\u20073:23 PM'), {{date: 'Dec 8', time: '3:23 PM'}});
assert.deepEqual(splitClockText('Tue Dec 8\\u200215:23:09', '15:23:09'), {{date: 'Tue Dec 8', time: '15:23:09'}});
assert.deepEqual(splitClockText('\\u20073:23 PM', '\\u20073:23 PM'), {{date: '', time: '3:23 PM'}});
assert.deepEqual(splitClockText('15:23\\u2002Dec 8', '15:23'), {{date: 'Dec 8', time: '15:23'}});
assert.deepEqual(splitClockText('Dec 8\\u2002\\u20073:24 PM', '\\u20073:23 PM'), {{date: 'Dec 8', time: '3:24 PM'}});
"""
        with tempfile.TemporaryDirectory() as tmp:
            test_file = Path(tmp) / 'run.mjs'
            test_file.write_text(script)
            res = subprocess.run([node, str(test_file)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == '__main__':
    unittest.main()
