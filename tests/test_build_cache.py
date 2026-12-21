"""Verify the Mesa compiler cache, module signature check and nproc parallelism wiring."""
from pathlib import Path
import subprocess
import tempfile
import unittest

try:
    import yaml
except ImportError:  # pragma: no cover - optional on minimal CI runners
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'packages/kernel-aurora/kernel-aurora.spec'
BUILD_RPM = ROOT / 'scripts/build-rpm'
WORKFLOW = ROOT / '.github/workflows/rpms.yml'
CACHE_SHA = '0057852bfaa89a56745cba8c7296529d2fc39830'


def _spec_section(text, name, next_name):
    return text.split(f'\n%{name}\n', 1)[1].split(f'\n%{next_name}\n', 1)[0]


class KernelBuildCacheTests(unittest.TestCase):
    def test_spec_check_parallel_signature_verification_behavior(self):
        text = SPEC.read_text()
        check = _spec_section(text, 'check', 'posttrans core')
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            moddir = root / 'usr/lib/modules/7.3.0-test.aarch64'
            (moddir / 'extra').mkdir(parents=True)
            (moddir / 'kernel/drivers').mkdir(parents=True)
            (moddir / 'modules.dep').write_text('extra/apfs.ko:\n')
            sig = b'payload' + b'~Module signature appended~\n'
            for i in range(40):
                (moddir / 'kernel/drivers' / f'mod_{i}.ko').write_bytes(sig)
            (moddir / 'extra/apfs.ko').write_bytes(sig)

            script = (
                check.replace('%{buildroot}', str(root))
                .replace('%{krel}', '7.3.0-test.aarch64')
                .replace('%{?_smp_build_ncpus}%{!?_smp_build_ncpus:1}', '4')
            )
            res = subprocess.run(['sh', '-e', '-c', script], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

            # Corrupt one module's signature and confirm failure matches exact contract.
            bad = moddir / 'kernel/drivers/mod_17.ko'
            bad.write_bytes(b'unsigned module bytes')
            res_bad = subprocess.run(['sh', '-e', '-c', script], capture_output=True, text=True)
            self.assertNotEqual(res_bad.returncode, 0)
            self.assertIn('kernel-aurora.spec: unsigned modules:', res_bad.stderr)
            self.assertIn(str(bad), res_bad.stderr)

    def test_build_rpm_defaults_to_nproc_and_logs_parallelism(self):
        text = BUILD_RPM.read_text()
        self.assertNotIn('AURORA_BUILD_JOBS:-6', text)
        self.assertIn('jobs="${AURORA_BUILD_JOBS:-$(nproc)}"', text)
        self.assertIn('RPM build parallelism: $jobs jobs (nproc=$(nproc))', text)
        self.assertIn('--define "_smp_build_ncpus $jobs"', text)
        self.assertIn('--define "_smp_mflags -j$jobs"', text)

    def test_rpms_workflow_wires_ccache_for_mesa(self):
        text = WORKFLOW.read_text()
        self.assertIn(f'actions/cache/restore@{CACHE_SHA}', text)
        self.assertIn(f'actions/cache/save@{CACHE_SHA}', text)
        key = "rpm-ccache-v1-${{ matrix.package }}-f${{ matrix.release }}-${{ runner.arch }}-${{ hashFiles(format('packages/{0}/**', matrix.package)) }}"
        self.assertEqual(text.count(f'key: {key}'), 2)
        self.assertIn('rpm-ccache-v1-${{ matrix.package }}-f${{ matrix.release }}-${{ runner.arch }}-\n', text)
        self.assertIn("if: matrix.package == 'mesa-aurora'\n", text)
        self.assertIn("steps.ccache.outputs.cache-hit != 'true'", text)
        self.assertIn("github.ref == 'refs/heads/main' && github.event_name != 'pull_request'", text)
        self.assertIn('mesa-aurora) ccache_size=2G ;;', text)
        self.assertIn('if [[ -n ${CCACHE_DIR:-} ]]; then dnf install -y ccache; fi', text)
        self.assertIn('Runner parallelism: nproc=$(nproc) AURORA_BUILD_JOBS=$(nproc)', text)
        self.assertIn('Container parallelism: nproc=$(nproc) AURORA_BUILD_JOBS=$AURORA_BUILD_JOBS', text)
        for env_flag in (
            '-e CCACHE_DIR=/src/cache/ccache',
            '-e CCACHE_MAXSIZE="$ccache_size"',
            '-e CCACHE_COMPRESSION=true',
            '-e CCACHE_COMPRESSIONLEVEL=6',
            '-e CCACHE_COMPILERCHECK=content',
            '-e CCACHE_NOHASHDIR=true',
            '-e CCACHE_BASEDIR=/src/out/build/${{ matrix.package }}/BUILD',
            '-e "CCACHE_SLOPPINESS=time_macros,include_file_mtime,include_file_ctime,random_seed"',
        ):
            self.assertIn(env_flag, text)

    def test_workflow_yaml_and_script_syntax(self):
        subprocess.run(['bash', '-n', str(BUILD_RPM)], check=True)
        if yaml is None:
            self.skipTest('PyYAML not installed')
        data = yaml.safe_load(WORKFLOW.read_text())
        for job_name in ('rpm', 'f44-candidate'):
            step_names = [s.get('name') for s in data['jobs'][job_name]['steps']]
            self.assertIn('Restore compiler cache', step_names, job_name)
            self.assertIn('Save compiler cache', step_names, job_name)


    def test_mesa_specs_drop_lto_and_use_ccache_when_asked(self):
        for spec in (ROOT / 'packages/mesa-aurora/mesa-aurora.spec',
                     ROOT / 'packages/mesa-aurora/f45/mesa-aurora.spec'):
            text = spec.read_text()
            self.assertIn('%global _lto_cflags %{nil}', text, spec)
            self.assertIn('export PATH="%{_libdir}/ccache:$PATH"', text, spec)
            self.assertIn('ccache --show-stats', text, spec)


if __name__ == '__main__':
    unittest.main()
