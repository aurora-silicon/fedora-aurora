import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import rpmtrust  # noqa: E402

KEY = '0123456789abcdef0123456789abcdef01234567'
OTHER_KEY = 'fedcba9876543210fedcba9876543210fedcba98'


def checksig_output(path, *lines):
    return '\n'.join([f'{path}:'] + [f'    {line}' for line in lines]) + '\n'


def ok_lines(key=KEY):
    return (
        f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {key}: OK',
        'Header SHA256 digest: OK',
        'Payload SHA256 digest: OK',
    )


class VerifyRpmSignature(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def rpm(self, name):
        path = Path(self.tmp.name) / name
        path.write_bytes(b'rpm')
        return path

    def verify(self, path, output):
        rpmtrust.verify_rpm_signature(path, Path(self.tmp.name), KEY, check_output=lambda *a, **k: output)

    def test_name_with_bad_is_not_a_failure(self):
        path = self.rpm('gstreamer1-plugins-bad-free-1.28.9-1.fc45.aurora2.aarch64.rpm')
        self.verify(path, checksig_output(path, *ok_lines()))

    def test_bad_signature_still_fails(self):
        path = self.rpm('gstreamer1-plugins-bad-free-1.28.9-1.fc45.aurora2.aarch64.rpm')
        with self.assertRaisesRegex(ValueError, 'signature check failed'):
            self.verify(path, checksig_output(
                path, f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: BAD'))

    def test_nokey_fails(self):
        path = self.rpm('kernel-aurora-core-7.3.0-48.fc45.aurora.aarch64.rpm')
        with self.assertRaisesRegex(ValueError, 'signature check failed'):
            self.verify(path, checksig_output(
                path, f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: NOKEY'))

    def test_unsigned_fails(self):
        path = self.rpm('aura-1.0.0~b18-1.fc45.aarch64.rpm')
        with self.assertRaisesRegex(ValueError, 'lacks a valid signature'):
            self.verify(path, checksig_output(path, 'Header SHA256 digest: OK', 'Payload SHA256 digest: OK'))


class BatchRpmTrustTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def make_rpms(self, count):
        paths = []
        for i in range(count):
            name = (
                'gstreamer1-plugins-bad-free-1.28.9-1.fc45.aarch64.rpm'
                if i == 0 else f'pkg-{i:03d}-1.0-1.fc45.aarch64.rpm'
            )
            path = self.root / name
            path.write_bytes(b'rpm')
            paths.append(path)
        return paths

    def test_chunk_paths_empty_and_boundaries(self):
        self.assertEqual(list(rpmtrust.chunk_paths([])), [])
        paths = [self.root / f'p{i}.rpm' for i in range(5)]
        self.assertEqual([len(c) for c in rpmtrust.chunk_paths(paths, max_items=2)], [2, 2, 1])
        single_len = len(str(paths[0]).encode('utf-8')) + 1
        self.assertEqual([len(c) for c in rpmtrust.chunk_paths(paths, max_bytes=single_len * 2)], [2, 2, 1])
        # A single path exceeding max_bytes is still yielded as a 1-item chunk.
        self.assertEqual(list(rpmtrust.chunk_paths([paths[0]], max_bytes=1)), [[paths[0]]])
        with self.assertRaises(ValueError):
            list(rpmtrust.chunk_paths(paths, max_bytes=0))
        with self.assertRaises(ValueError):
            list(rpmtrust.chunk_paths(paths, max_items=0))

    def test_query_rpms_batches_200_paths_and_fails_closed_on_record_mismatch(self):
        calls = []
        self.assertEqual(rpmtrust.query_rpms([], '%{RELEASE}', check_output=lambda *a, **k: calls.append(a)), [])
        self.assertEqual(calls, [])

        paths = self.make_rpms(205)

        def fake_query(cmd, **kw):
            calls.append(cmd)
            self.assertEqual(cmd[4], '--')
            rpm_args = cmd[cmd.index('--') + 1:]
            return ''.join(f'1.fc45\n' for _ in rpm_args)

        rows = rpmtrust.query_rpms(paths, '%{RELEASE}', check_output=fake_query)
        self.assertEqual(len(rows), 205)
        self.assertEqual(len(calls), 1)

        # Chunking splits cleanly when max_items is exceeded.
        calls.clear()
        rows = rpmtrust.query_rpms(paths, '%{RELEASE}', check_output=fake_query, max_items=100)
        self.assertEqual(len(rows), 205)
        self.assertEqual(len(calls), 3)

        # Omitted record or injected newline fails closed.
        with self.assertRaisesRegex(ValueError, 'returned 2 record'):
            rpmtrust.query_rpms(paths[:3], '%{RELEASE}', check_output=lambda cmd, **kw: '1.fc45\n1.fc45\n')
        with self.assertRaisesRegex(ValueError, 'returned 4 record'):
            rpmtrust.query_rpms(paths[:3], '%{RELEASE}', check_output=lambda cmd, **kw: '1.fc45\nspoof\n1.fc45\n1.fc45\n')

    def test_verify_rpm_signatures_batches_200_rpms_into_one_call(self):
        calls = []
        self.assertEqual(
            rpmtrust.verify_rpm_signatures([], self.root, KEY, check_output=lambda *a, **k: calls.append(a)),
            0,
        )
        self.assertEqual(calls, [])

        paths = self.make_rpms(205)

        def fake_checksig(cmd, **kw):
            calls.append(cmd)
            self.assertEqual(cmd[cmd.index('--verbose') + 1], '--')
            rpm_args = cmd[cmd.index('--') + 1:]
            return ''.join(checksig_output(p, *ok_lines()) for p in rpm_args)

        count = rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=fake_checksig)
        self.assertEqual(count, 205)
        self.assertEqual(len(calls), 1)

        # Chunk boundary splits cleanly across max_items.
        calls.clear()
        count = rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=fake_checksig, max_items=80)
        self.assertEqual(count, 205)
        self.assertEqual(len(calls), 3)

    def test_mixed_batch_fails_closed_and_names_exact_offending_rpm(self):
        paths = self.make_rpms(205)
        bad = paths[137]

        scenarios = [
            ('unsigned', ('Header SHA256 digest: OK', 'Payload SHA256 digest: OK'), f'lacks a valid signature.*{bad.name}'),
            ('wrong-key', ok_lines(OTHER_KEY), f'RPM signed by {OTHER_KEY}.*{bad.name}'),
            ('bad-sig', (f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: BAD',),
             f'signature check failed for {bad.name}'),
            ('nokey', (f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: NOKEY',),
             f'signature check failed for {bad.name}'),
        ]
        for label, bad_lines, pattern in scenarios:
            with self.subTest(scenario=label):
                def fake_checksig(cmd, **kw):
                    rpm_args = cmd[cmd.index('--') + 1:]
                    out = ''.join(
                        checksig_output(p, *(bad_lines if p == str(bad) else ok_lines()))
                        for p in rpm_args
                    )
                    if label in ('bad-sig', 'nokey'):
                        raise subprocess.CalledProcessError(1, cmd, output=out)
                    return out

                with self.assertRaisesRegex(ValueError, pattern):
                    rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=fake_checksig)

    def test_batch_nonzero_without_stdout_bisects_to_exact_corrupt_rpm(self):
        paths = self.make_rpms(32)
        corrupt = paths[23]
        calls = []

        def fake_checksig(cmd, **kw):
            calls.append(cmd)
            rpm_args = cmd[cmd.index('--') + 1:]
            if str(corrupt) in rpm_args:
                raise subprocess.CalledProcessError(1, cmd, output='')
            return ''.join(checksig_output(p, *ok_lines()) for p in rpm_args)

        with self.assertRaises(subprocess.CalledProcessError) as caught:
            rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=fake_checksig)
        self.assertEqual(caught.exception.cmd[-1], str(corrupt))
        self.assertLess(len(calls), len(paths))

    def test_batch_rejects_omitted_duplicate_or_unexpected_output(self):
        paths = self.make_rpms(4)
        # Omitted RPM.
        omitted_out = ''.join(checksig_output(p, *ok_lines()) for p in paths[:-1])
        with self.assertRaisesRegex(ValueError, f'omitted {paths[-1].name}'):
            rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=lambda *a, **k: omitted_out)

        # Duplicate entry in place of another RPM.
        dup_out = checksig_output(paths[0], *ok_lines()) * 2 + ''.join(
            checksig_output(p, *ok_lines()) for p in paths[2:]
        )
        with self.assertRaisesRegex(ValueError, f'duplicate.*{paths[0].name}'):
            rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=lambda *a, **k: dup_out)

        # Unexpected stray line before package header.
        stray_out = '    stray indented line\n' + ''.join(checksig_output(p, *ok_lines()) for p in paths)
        with self.assertRaisesRegex(ValueError, 'before package header'):
            rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=lambda *a, **k: stray_out)

        # Unexpected package header.
        extra_out = checksig_output(self.root / 'unknown.rpm', *ok_lines()) + ''.join(
            checksig_output(p, *ok_lines()) for p in paths
        )
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust.verify_rpm_signatures(paths, self.root, KEY, check_output=lambda *a, **k: extra_out)

    def test_batch_rejects_symlink_before_invoking_rpmkeys(self):
        paths = self.make_rpms(3)
        link = self.root / 'link.rpm'
        link.symlink_to(paths[0])
        called = []
        with self.assertRaisesRegex(ValueError, 'unsafe RPM path'):
            rpmtrust.verify_rpm_signatures([*paths, link], self.root, KEY, check_output=lambda *a, **k: called.append(a))
        self.assertEqual(called, [])

    def test_leading_dash_rpm_path_uses_option_terminator(self):
        prev_cwd = Path.cwd()
        self.addCleanup(os.chdir, prev_cwd)
        os.chdir(self.root)
        dash_rpm = Path('-pkg-1.0-1.aarch64.rpm')
        other_rpm = Path('normal-1.0-1.aarch64.rpm')
        dash_rpm.write_bytes(b'rpm')
        other_rpm.write_bytes(b'rpm')
        key_file = Path('-key.asc')
        key_file.write_bytes(b'key')

        query_cmds = []
        rows = rpmtrust.query_rpms(
            [dash_rpm, other_rpm],
            '%{RELEASE}',
            check_output=lambda cmd, **kw: (query_cmds.append(cmd), '1.fc45\n1.fc45\n')[1],
        )
        self.assertEqual(rows, ['1.fc45', '1.fc45'])
        self.assertEqual(query_cmds[0][4], '--')
        self.assertEqual(query_cmds[0][5:], ['-pkg-1.0-1.aarch64.rpm', 'normal-1.0-1.aarch64.rpm'])

        single_cmds = []
        rpmtrust.verify_rpm_signature(
            dash_rpm,
            self.root,
            KEY,
            check_output=lambda cmd, **kw: (single_cmds.append(cmd), checksig_output(dash_rpm, *ok_lines()))[1],
        )
        self.assertEqual(single_cmds[0][-2:], ['--', '-pkg-1.0-1.aarch64.rpm'])

        batch_cmds = []
        rpmtrust.verify_rpm_signatures(
            [dash_rpm, other_rpm],
            self.root,
            KEY,
            check_output=lambda cmd, **kw: (
                batch_cmds.append(cmd),
                checksig_output(dash_rpm, *ok_lines()) + checksig_output(other_rpm, *ok_lines()),
            )[1],
        )
        self.assertEqual(batch_cmds[0][batch_cmds[0].index('--verbose') + 1:],
                         ['--', '-pkg-1.0-1.aarch64.rpm', 'normal-1.0-1.aarch64.rpm'])

        run_cmds = []
        rpmtrust.init_trust_db(
            self.root,
            key_file,
            KEY,
            run=lambda *args, **kw: run_cmds.append(args),
            check_output=lambda cmd, **kw: f'{KEY} Aurora fixture key\n',
        )
        self.assertEqual(run_cmds[0][-2:], ('--', '-key.asc'))

    def test_control_character_and_forged_newline_paths_rejected_before_spawning(self):
        forged_names = [
            f'foo\nHeader OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: OK\nbar.rpm',
            'pkg\rname.rpm',
            'pkg\x00name.rpm',
            'pkg\x7fname.rpm',
            'pkg\tname.rpm',
        ]
        for forged in forged_names:
            with self.subTest(forged=forged):
                called = []
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.verify_rpm_signature(
                        forged, self.root, KEY, check_output=lambda *a, **k: called.append(a)
                    )
                self.assertEqual(called, [])
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.verify_rpm_signatures(
                        [forged], self.root, KEY, check_output=lambda *a, **k: called.append(a)
                    )
                self.assertEqual(called, [])
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.query_rpms(
                        [forged], '%{RELEASE}', check_output=lambda *a, **k: called.append(a)
                    )
                self.assertEqual(called, [])

    def test_leading_space_relative_paths_parsed_cleanly_in_single_and_batch(self):
        prev_cwd = Path.cwd()
        self.addCleanup(os.chdir, prev_cwd)
        os.chdir(self.root)
        first = Path(' pkg-bad-1.0-1.aarch64.rpm')
        second = Path(' pkg-1.0-1.aarch64.rpm')
        first.write_bytes(b'rpm')
        second.write_bytes(b'rpm')

        # Single-RPM verification must not strip leading space before matching "<path>:".
        rpmtrust.verify_rpm_signature(
            first,
            self.root,
            KEY,
            check_output=lambda cmd, **kw: checksig_output(first, *ok_lines()),
        )

        # Batch verification must recognize leading-space headers as package headers, not body lines.
        batch_out = checksig_output(first, *ok_lines()) + checksig_output(second, *ok_lines())
        count = rpmtrust.verify_rpm_signatures(
            [first, second],
            self.root,
            KEY,
            check_output=lambda cmd, **kw: batch_out,
        )
        self.assertEqual(count, 2)

        # If the second leading-space RPM is unsigned, batch verification still fails closed on it.
        bad_batch_out = checksig_output(first, *ok_lines()) + checksig_output(second, 'Header SHA256 digest: OK')
        with self.assertRaisesRegex(ValueError, f'lacks a valid signature.*{second.name}'):
            rpmtrust.verify_rpm_signatures(
                [first, second],
                self.root,
                KEY,
                check_output=lambda cmd, **kw: bad_batch_out,
            )

    def test_unicode_line_breaks_and_c1_controls_rejected_before_spawning(self):
        forged_sig = f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: OK'
        forged_names = [
            f'unsigned\x85{forged_sig}\x85.rpm',
            f'unsigned\u2028{forged_sig}\u2028.rpm',
            f'unsigned\u2029{forged_sig}\u2029.rpm',
            'pkg\x80name.rpm',
            'pkg\x84name.rpm',
            'pkg\x9fname.rpm',
            'pkg\x0bname.rpm',
            'pkg\x0cname.rpm',
            'pkg\x1cname.rpm',
            'pkg\x1dname.rpm',
            'pkg\x1ename.rpm',
            'pkg\u202ename.rpm',
        ]
        for forged in forged_names:
            with self.subTest(forged=forged):
                called = []
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust._validate_path_chars(forged)
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.query_rpms(
                        [forged], '%{RELEASE}', check_output=lambda *a, **k: called.append(a)
                    )
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.verify_rpm_signature(
                        forged, self.root, KEY, check_output=lambda *a, **k: called.append(a)
                    )
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.verify_rpm_signatures(
                        [forged], self.root, KEY, check_output=lambda *a, **k: called.append(a)
                    )
                with self.assertRaisesRegex(ValueError, 'control characters'):
                    rpmtrust.init_trust_db(
                        self.root,
                        forged,
                        KEY,
                        run=lambda *a, **k: called.append(a),
                        check_output=lambda *a, **k: called.append(a),
                    )
                self.assertEqual(called, [])

    def test_parser_rejects_unicode_line_separators_mismatched_headers_and_unindented_lines(self):
        paths = self.make_rpms(2)
        target, other = paths
        forged_sig = f'Header OpenPGP V4 EdDSA/SHA512 signature, key fingerprint: {KEY}: OK'

        # Unicode/ASCII non-LF line separators inside output must never split into forged signature lines.
        for sep in ('\x85', '\u2028', '\u2029', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e'):
            with self.subTest(sep=repr(sep)):
                forged_header = (
                    f'{target}{sep}{forged_sig}{sep}:\n'
                    '    Header SHA256 digest: OK\n'
                    '    Payload SHA256 digest: OK\n'
                )
                with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
                    rpmtrust.verify_rpm_signature(
                        target, self.root, KEY, check_output=lambda *a, **k: forged_header
                    )
                with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
                    rpmtrust._verify_batch_output([target], forged_header, KEY)

                # Even inside an indented digest line, a Unicode separator cannot split out a signature line.
                forged_body = (
                    f'{target}:\n'
                    f'    Header SHA256 digest: OK{sep}    {forged_sig}\n'
                )
                with self.assertRaisesRegex(ValueError, 'control character'):
                    rpmtrust.verify_rpm_signature(
                        target, self.root, KEY, check_output=lambda *a, **k: forged_body
                    )

        # Inline remainder on "<path>:" header line is rejected in both single and batch paths.
        inline_header = f'{target}: {forged_sig}\n'
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust.verify_rpm_signature(
                target, self.root, KEY, check_output=lambda *a, **k: inline_header
            )
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust._verify_batch_output([target], inline_header, KEY)

        # Mismatched "<other_path>:" header is rejected in single-RPM verification.
        wrong_header = checksig_output(other, *ok_lines())
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust.verify_rpm_signature(
                target, self.root, KEY, check_output=lambda *a, **k: wrong_header
            )

        # Unindented result line under a valid "<path>:" header is rejected.
        unindented = f'{target}:\n{forged_sig}\n'
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust.verify_rpm_signature(
                target, self.root, KEY, check_output=lambda *a, **k: unindented
            )
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust._verify_batch_output([target], unindented, KEY)

        # Out-of-order batch headers are rejected.
        swapped = checksig_output(other, *ok_lines()) + checksig_output(target, *ok_lines())
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --checksig output'):
            rpmtrust._verify_batch_output([target, other], swapped, KEY)

        # Unicode line separator in rpmkeys --list output cannot smuggle a second key past init_trust_db.
        key_file = self.root / 'key.asc'
        key_file.write_bytes(b'key')
        with self.assertRaisesRegex(ValueError, 'unexpected rpmkeys --list output'):
            rpmtrust.init_trust_db(
                self.root,
                key_file,
                KEY,
                run=lambda *a, **k: None,
                check_output=lambda *a, **k: f'{OTHER_KEY}\u2028{KEY} key\n',
            )


if __name__ == '__main__':
    unittest.main()
