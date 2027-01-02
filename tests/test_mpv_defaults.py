"""Guardrails for aurora-mpv-defaults SDR color-management and Vulkan queue defaults."""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / 'packages/aurora-platform'


def parse_mpv_conf(text):
    """Split an mpv.conf into (top_level_options, {profile: options}) dictionaries."""
    top = {}
    profiles = {}
    current = top
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            name = line[1:-1]
            current = profiles.setdefault(name, {})
            continue
        key, sep, value = line.partition('=')
        assert sep == '=', f'unexpected mpv.conf line: {raw!r}'
        current[key.strip()] = value.strip()
    return top, profiles


class MpvDefaultsTests(unittest.TestCase):
    def test_mpv_conf_avoids_sdr_rgba16f_and_async_queues_while_preserving_hdr(self):
        conf = PLATFORM / 'mpv.conf'
        top, profiles = parse_mpv_conf(conf.read_text())

        # Top-level options: keep hwdec=auto-safe and disable redundant Vulkan
        # async queues (UPDATE_VO options that cannot toggle safely per-file).
        self.assertEqual(top.get('hwdec'), 'auto-safe')
        self.assertEqual(top.get('vulkan-async-compute'), 'no')
        self.assertEqual(top.get('vulkan-async-transfer'), 'no')
        # Do not disable target-colorspace-hint unconditionally at top level so
        # HDR playback keeps mpv's default passthrough and honors CLI flags.
        self.assertNotIn('target-colorspace-hint', top)

        self.assertIn('aurora-sdr', profiles)
        sdr = profiles['aurora-sdr']
        self.assertEqual(sdr.get('target-colorspace-hint'), 'no')
        self.assertEqual(sdr.get('profile-restore'), 'copy')
        cond = sdr.get('profile-cond', '')
        self.assertIn('get("video-params/gamma") ~= nil', cond)
        for trc in ('pq', 'hlg', 'scrgb', 'v-log', 's-log1', 's-log2'):
            self.assertIn(f'get("video-params/gamma") ~= "{trc}"', cond)
        self.assertIn('get("video-params/colormatrix") ~= "dolbyvision"', cond)
        self.assertIn('get("video-params/sig-peak", 1) <= 1', cond)
        for prim in ('bt.709', 'bt.601-525', 'bt.601-625'):
            self.assertIn(f'get("video-params/primaries") == "{prim}"', cond)
        non_comment = [l.strip() for l in (PLATFORM / 'mpv.conf').read_text().splitlines()
                       if l.strip() and not l.strip().startswith('#')]
        self.assertEqual(non_comment[-1], '[default]')
        # Never reference target-colorspace-hint in its own profile-cond.
        self.assertNotIn('target-colorspace-hint', cond)

    def test_spec_ships_mpv_defaults_for_fedora_45_plus(self):
        spec = (PLATFORM / 'aurora-platform.spec').read_text()
        self.assertRegex(spec, r'(?m)^Source141:\s+mpv\.conf$')
        self.assertIn('Supplements: mpv', spec)
        self.assertIn('install -Dm644 %{SOURCE141} %{buildroot}%{_sysconfdir}/mpv/mpv.conf', spec)
        self.assertIn('%config(noreplace) %{_sysconfdir}/mpv/mpv.conf', spec)

    def test_mpv_parses_config_without_warnings(self):
        mpv = shutil.which('mpv')
        if not mpv:
            self.skipTest('mpv not installed')
        res = subprocess.run(
            [mpv, '--no-config', f'--include={PLATFORM / "mpv.conf"}', '--show-profile=aurora-sdr'],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(res.stderr, '')
        self.assertIn('Profile aurora-sdr:', res.stdout)
        self.assertIn('target-colorspace-hint=no', res.stdout)


if __name__ == '__main__':
    unittest.main()
