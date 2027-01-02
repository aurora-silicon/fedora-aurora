"""check-feed-versions.py rejects same-EVR RPM payload drift without a Release bump."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('feed_versions', ROOT / 'scripts/check-feed-versions.py')
feed_versions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feed_versions)


class FeedVersionPayloadDriftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old = self.root / 'old'
        self.new = self.root / 'new'
        self.old.mkdir()
        self.new.mkdir()

    def test_same_evr_changed_payload_detected(self):
        old_rpm = self.old / 'kernel-aurora-core-7.3.0-61.fc45.aurora.aarch64.rpm'
        new_rpm = self.new / 'kernel-aurora-core-7.3.0-61.fc45.aurora.aarch64.rpm'
        old_rpm.write_bytes(b'old payload')
        new_rpm.write_bytes(b'new payload')
        evr_map = {
            str(old_rpm): 'kernel-aurora-core\taarch64\t0\t7.3.0\t61.fc45.aurora',
            str(new_rpm): 'kernel-aurora-core\taarch64\t0\t7.3.0\t61.fc45.aurora',
        }
        with (
            patch.object(feed_versions.subprocess, 'check_output', side_effect=lambda cmd, **kw: evr_map[cmd[-1]]),
            patch.object(feed_versions, 'rpm_payload_digest', side_effect=lambda p: feed_versions.lib.sha256_file(p)),
        ):
            drift = feed_versions.same_version_payload_drift(self.old, self.new)
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0][0], 'kernel-aurora-core.aarch64')
        self.assertEqual(drift[0][1], ('0', '7.3.0', '61.fc45.aurora'))

    def test_same_evr_identical_payload_passes(self):
        old_rpm = self.old / 'mesa-27.0-5.fc45.aurora.aarch64.rpm'
        new_rpm = self.new / 'mesa-27.0-5.fc45.aurora.aarch64.rpm'
        old_rpm.write_bytes(b'same payload')
        new_rpm.write_bytes(b'same payload')
        evr_map = {
            str(old_rpm): 'mesa-aurora\taarch64\t0\t27.0\t5.fc45.aurora',
            str(new_rpm): 'mesa-aurora\taarch64\t0\t27.0\t5.fc45.aurora',
        }
        with (
            patch.object(feed_versions.subprocess, 'check_output', side_effect=lambda cmd, **kw: evr_map[cmd[-1]]),
            patch.object(feed_versions, 'rpm_payload_digest', side_effect=lambda p: feed_versions.lib.sha256_file(p)),
        ):
            self.assertEqual(feed_versions.same_version_payload_drift(self.old, self.new), [])

    def test_bumped_evr_changed_payload_passes(self):
        old_rpm = self.old / 'kernel-61.rpm'
        new_rpm = self.new / 'kernel-62.rpm'
        old_rpm.write_bytes(b'old payload')
        new_rpm.write_bytes(b'new payload')
        evr_map = {
            str(old_rpm): 'kernel-aurora-core\taarch64\t0\t7.3.0\t61.fc45.aurora',
            str(new_rpm): 'kernel-aurora-core\taarch64\t0\t7.3.0\t62.fc45.aurora',
        }
        with (
            patch.object(feed_versions.subprocess, 'check_output', side_effect=lambda cmd, **kw: evr_map[cmd[-1]]),
            patch.object(feed_versions, 'rpm_payload_digest', side_effect=lambda p: feed_versions.lib.sha256_file(p)),
        ):
            self.assertEqual(feed_versions.same_version_payload_drift(self.old, self.new), [])


    def test_content_query_covers_ownership_flags_scripts_and_deps(self):
        q = feed_versions.RPM_CONTENT_QUERY
        for tag in (
            'FILENAMES', 'FILEDIGESTS', 'FILEMODES', 'FILELINKTOS',
            'FILEUSERNAME', 'FILEGROUPNAME', 'FILEFLAGS', 'FILECAPS',
            'FILEVERIFYFLAGS', 'FILELANGS',
            'PREIN', 'POSTIN', 'PREUN', 'POSTUN', 'PRETRANS', 'POSTTRANS',
            'PREUNTRANS', 'POSTUNTRANS', 'VERIFYSCRIPT',
            'FILETRIGGERPRIORITIES', 'TRANSFILETRIGGERPRIORITIES',
            'TRIGGERINDEX', 'FILETRIGGERINDEX', 'TRANSFILETRIGGERINDEX',
            'REQUIRENAME', 'PROVIDENAME', 'ORDERNAME', 'TRIGGERSCRIPTS',
        ):
            self.assertIn(tag, q)

    def test_same_evr_owner_group_flag_and_scriptlet_mutations_detected(self):
        base_manifest = (
            'F\t/usr/share/demo/item\tabc123\t33188\t\troot\troot\t0\t\n'
            'POSTIN\x1f:\x1f/bin/sh\x1e'
        )
        variants = {
            'owner': base_manifest.replace('\troot\troot\t0', '\tnobody\troot\t0'),
            'group': base_manifest.replace('\troot\troot\t0', '\troot\tnobody\t0'),
            'flags': base_manifest.replace('\troot\troot\t0', '\troot\troot\t2'),
            'postin': base_manifest.replace('POSTIN\x1f:', 'POSTIN\x1ftrue'),
        }
        old_rpm = self.old / 'demo-1.0-1.fc45.noarch.rpm'
        new_rpm = self.new / 'demo-1.0-1.fc45.noarch.rpm'
        old_rpm.write_bytes(b'identical raw placeholder')
        new_rpm.write_bytes(b'identical raw placeholder')
        for label, mutated in variants.items():
            with self.subTest(variant=label):
                def fake_rpm(cmd, **kw):
                    qf = cmd[cmd.index('--qf') + 1]
                    path = cmd[-1]
                    if qf == feed_versions.RPM_CONTENT_QUERY:
                        return base_manifest if path == str(old_rpm) else mutated
                    return 'demo\tnoarch\t0\t1.0\t1.fc45'
                with patch.object(feed_versions.subprocess, 'check_output', side_effect=fake_rpm):
                    drift = feed_versions.same_version_payload_drift(self.old, self.new)
                self.assertEqual(len(drift), 1)
                self.assertEqual(drift[0][0], 'demo.noarch')

    def test_rpm_versions_batches_200_rpms_and_handles_empty_dir(self):
        calls = []
        with patch.object(feed_versions.subprocess, 'check_output', side_effect=lambda cmd, **kw: calls.append(cmd)):
            self.assertEqual(feed_versions.rpm_versions(self.old), {})
        self.assertEqual(calls, [])

        for i in range(210):
            (self.old / f'pkg-{i:03d}-1.0-1.fc45.aarch64.rpm').write_bytes(b'rpm')
        (self.old / 'ignored-1.0-1.fc45.src.rpm').write_bytes(b'srpm')

        def fake_rpm(cmd, **kw):
            calls.append(cmd)
            self.assertEqual(cmd[4], '--')
            rpm_args = cmd[cmd.index('--') + 1:]
            rows = []
            for p in rpm_args:
                stem = Path(p).name.split('-1.0-')[0]
                rows.append(f'{stem}\taarch64\t0\t1.0\t1.fc45')
            return '\n'.join(rows) + '\n'

        with patch.object(feed_versions.subprocess, 'check_output', side_effect=fake_rpm):
            result = feed_versions.rpm_versions(self.old)
        self.assertEqual(len(result), 210)
        self.assertEqual(len(calls), 1)

    def test_rpm_paths_by_key_fails_closed_on_malformed_row(self):
        (self.old / 'a.rpm').write_bytes(b'rpm')
        (self.old / 'b.rpm').write_bytes(b'rpm')
        with patch.object(feed_versions.subprocess, 'check_output', return_value='a\taarch64\t0\t1.0\t1.fc45\nbad-row\n'):
            with self.assertRaisesRegex(ValueError, 'Unexpected rpm -qp output'):
                feed_versions.rpm_paths_by_key(self.old)

if __name__ == '__main__':
    unittest.main()
