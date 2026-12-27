"""aurora-direct-boot against a fake Mac: what the stages do, then what the services do."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(os.environ.get('DIRECT_BOOT_TOOL', Path(__file__).resolve().parent / 'aurora-direct-boot'))
ARMED = 'armed\nm1n1/boot-direct.bin\n'
SPENT = ARMED.replace('armed', 'spent')
AURA = b'aura ##aura_ver##1.0.0b23\0' * 10
UUID = '243e9063-0000-4000-8000-000000000000'
TOOLS = {
    'grub2-editenv': '''import sys
path, command, *items = sys.argv[1:]
env = dict(line.rstrip("\\n").split("=", 1) for line in open(path))
if command == "list":
    print("".join(f"{k}={v}\\n" for k, v in env.items()), end="")
elif command == "set":
    env.update(item.split("=", 1) for item in items)
else:
    env = {k: v for k, v in env.items() if k not in items}
open(path, "w").writelines(f"{k}={v}\\n" for k, v in env.items())
''',
    'findmnt': f'import sys; print("{UUID.upper()}" if "PARTUUID" in sys.argv else "/dev/esp")',
    'blockdev': '',
    'systemctl': 'import os; print(os.environ["SYSTEM_STATE"])',
    'update-aura': '''import os, sys
open(os.environ["UPDATES"], "a").write(os.environ.get("AURA", "") + os.environ.get("CONFIG", "") + "run\\n"); sys.exit(int(os.environ.get("UPDATE_RESULT", 0)))''',
}


class DirectBootTests(unittest.TestCase):
    stage1_takes_images = True

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root, self.bin = Path(temporary.name, 'root'), Path(temporary.name, 'bin')
        self.bin.mkdir()
        for name, code in TOOLS.items():
            (self.bin / name).write_text(f'#!{sys.executable} -I\n{code}\n')
            (self.bin / name).chmod(0o755)
        self.updates = Path(temporary.name, 'updates')
        self.env = {**os.environ, 'AURORA_DIRECT_BOOT_ROOT': str(self.root), 'SYSTEM_STATE': 'stopping',
                    'PATH': f'{self.bin}:{os.environ["PATH"]}', 'UPDATES': str(self.updates)}
        self.env.pop('AURA', None), self.env.pop('CONFIG', None)
        self.grubenv = self.put('boot/grub2/grubenv', '')
        self.marker = self.put('boot/efi/m1n1/boot-ctxr.bin', 'stage 2').parent.parent / 'aura-try'
        self.put('usr/lib/aurora-boot/aura.bin', AURA)
        self.put('proc/device-tree/compatible', 'apple,j873g\0apple,t8152\0')
        self.put('proc/device-tree/chosen/aurora,efi-system-partition', UUID + '\0')
        self.due = self.root / 'var/lib/update-aura/direct-boot-due'
        self.trial = self.root / 'proc/device-tree/chosen/aurora,trial'
        self.kernel('one')
        self.setenv(saved_entry='one', boot_success=1)

    def put(self, path, content):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def tree(self, kernel, name, content):
        content = kernel.encode() * 30 + content
        self.put(f'usr/lib/modules/{kernel}/dtb/apple/{name}.dtb',
                 b'\xd0\x0d\xfe\xed' + (8 + len(content)).to_bytes(4, 'big') + content)

    def kernel(self, name, options='root=UUID=1 ro $tuned_params'):
        self.tree(name, 't8152-j873g', b'')
        self.put(f'usr/lib/modules/{name}/dtb/apple/t6050-j873s.dtb', 'another Mac')
        self.put(f'boot/vmlinuz-{name}', bytes(56) + b'ARMd' + name.encode() * 50)
        self.put(f'boot/initramfs-{name}.img', b'\x28\xb5\x2f\xfd' + name.encode() * 70)
        self.put(f'boot/loader/entries/{name}.conf',
                 f'title {name}\nversion {name}\nlinux /vmlinuz-{name}\n'
                 f'initrd /initramfs-{name}.img $tuned_initrd\noptions {options}\ngrub_users $grub_users\n')

    def getenv(self):
        return dict(line.split('=', 1) for line in self.grubenv.read_text().splitlines())

    def setenv(self, **items):
        self.grubenv.write_text(''.join(f'{k}={v}\n' for k, v in {**self.getenv(), **items}.items() if v is not None))

    def do(self, command):
        return subprocess.run([sys.executable, '-I', TOOL, command], env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def stages(self):
        """Stage 1 and what follows it, up to the kernel. True for a direct start."""
        shutil.rmtree(self.root / 'run', ignore_errors=True)
        direct = self.stage1_takes_images and self.marker.exists() and self.marker.read_text() == ARMED
        self.trial.unlink(missing_ok=True)
        if direct:
            self.marker.write_text(SPENT)
            self.put('proc/device-tree/chosen/aurora,trial', 'm1n1/boot-direct.bin\0')
            return True
        env = self.getenv()
        self.menu = 'menu_show_once' in env or env.get('boot_success') != '1'
        self.setenv(menu_show_once=None, next_entry=None, boot_success=0)
        return False

    def boot(self):
        direct = self.stages()
        self.said = self.do('start')
        return direct

    def login(self):
        self.setenv(boot_success=1)
        self.do('good')

    def good_start(self):
        direct = self.boot()
        self.login()
        return direct, self.do('shutdown')

    def assert_grub(self, menu):
        self.assertFalse(self.boot())
        self.assertEqual(self.menu, menu)

    def test_good_starts_stay_direct(self):
        self.assertEqual(self.good_start(), (False, 'direct start next, with new files\n'))
        self.assertEqual(self.good_start(), (True, 'direct start next\n'))
        self.assertTrue(self.good_start()[0])
        self.assertEqual((self.root / 'boot/efi/m1n1/boot-direct.bin').read_bytes(), AURA + (
            f'boot={UUID};aurora/direct/Image;aurora/direct/board.dtb;aurora/direct/initrd.img\n'
            'chosen.bootargs=root=UUID=1 ro\n').encode())
        self.assertIn(b'one', (self.root / 'boot/efi/aurora/direct/board.dtb').read_bytes())
        self.assertEqual((self.root / 'boot/efi/m1n1/boot-ctxr.bin').read_text(), 'stage 2')

    def test_a_start_that_does_not_reach_linux_is_followed_by_grub(self):
        self.good_start()
        self.assertTrue(self.stages())
        self.assert_grub(menu=True)
        self.assertIn('did not reach Linux (1 in a row)', self.said)
        self.login()
        self.assertEqual(self.do('shutdown'), 'direct start next\n')

    def test_two_failures_with_the_same_files_stop_direct_starts(self):
        self.good_start()
        for _ in range(2):
            self.assertTrue(self.stages())
            self.assertFalse(self.boot())
            self.login()
            said = self.do('shutdown')
        self.assertIn('did not reach Linux', said)
        self.assertFalse(self.good_start()[0])
        self.assertFalse(self.boot())
        self.login()
        self.do('retry')
        self.do('shutdown')
        self.assertTrue(self.boot())
        self.login()
        self.assertNotIn('did not reach', self.do('status'))

    def test_a_stage1_that_takes_no_image_is_not_asked_again(self):
        self.stage1_takes_images = False
        self.good_start()
        self.good_start()
        self.assertIn('2 direct starts with these files did not reach Linux', self.good_start()[1])
        self.assertFalse(self.marker.exists())

    def test_enabled_while_someone_is_logged_in(self):
        self.do('start')
        self.assertIn('direct start next', self.do('shutdown'))
        self.assertTrue(self.boot())
        self.assertIn('not confirmed yet', self.do('status'))

    def test_new_files_are_tried_after_two_failures(self):
        self.good_start()
        for _ in range(2):
            self.stages()
            self.good_start()
        self.kernel('two')
        self.setenv(saved_entry='two')
        self.assertEqual(self.good_start(), (False, 'direct start next, with new files\n'))
        self.assertTrue(self.boot())

    def test_only_failures_in_a_row_with_the_same_files_count(self):
        def fail():
            self.assertTrue(self.stages())
            self.assertFalse(self.boot())
            self.login()
        self.good_start()
        for _ in range(2):  # a good direct start between two failures
            fail()
            self.assertEqual(self.do('shutdown'), 'direct start next\n')
            self.assertTrue(self.good_start()[0])
        fail()
        self.kernel('two')
        self.setenv(saved_entry='two')
        self.do('shutdown')
        fail()
        self.assertEqual(self.do('shutdown'), 'direct start next\n')

    def test_no_login_means_not_good(self):
        self.good_start()
        self.assertTrue(self.boot())
        self.do('good')  # something else wrote grubenv
        self.assertIn('not confirmed', self.do('shutdown'))
        self.assert_grub(menu=True)

    def test_power_cut_after_login(self):
        self.good_start()
        self.assertTrue(self.boot())
        self.login()
        self.assert_grub(menu=False)

    def test_a_new_default_kernel_is_copied(self):
        self.good_start()
        self.boot()
        self.login()
        self.kernel('two')
        self.setenv(saved_entry='two')
        self.assertIn('new files', self.do('shutdown'))
        for name in ('Image', 'board.dtb', 'initrd.img'):
            self.assertIn(b'two', (self.root / 'boot/efi/aurora/direct' / name).read_bytes())
        self.assertTrue(self.boot())

    def test_requests_for_grub(self):
        self.good_start()
        self.boot()
        self.login()
        self.setenv(next_entry='one')
        self.assertIn('asked for', self.do('shutdown'))
        self.assert_grub(menu=False)
        self.login()
        self.do('shutdown')
        self.assertTrue(self.boot())
        self.login()
        self.do('menu')
        self.do('shutdown')
        self.assert_grub(menu=True)

    def test_the_menu_asked_for_after_the_start_was_good(self):
        # "good" runs again at every change of grubenv
        self.good_start()
        self.assertTrue(self.boot())
        self.login()
        self.setenv(menu_show_once=1)
        self.do('good')
        self.assertIn('menu_show_once', self.getenv())
        self.do('shutdown')
        self.assert_grub(menu=True)

    def test_another_trial_is_left_alone(self):
        self.boot()
        self.login()
        self.marker.write_text('armed\nm1n1/boot-ctxr.bin.next\n')
        self.assertIn('left alone', self.do('shutdown'))
        self.do('menu')
        self.assertEqual(self.marker.read_text(), 'armed\nm1n1/boot-ctxr.bin.next\n')

    def test_a_trial_that_is_not_committed_yet_is_left_alone(self):
        self.boot()
        self.login()
        self.marker.write_text('spent\nm1n1/boot-ctxr.bin.next\n')
        self.assertIn('left alone', self.do('shutdown'))
        self.assertEqual(self.marker.read_text(), 'spent\nm1n1/boot-ctxr.bin.next\n')
        self.assert_grub(menu=False)

    def test_an_offline_update_starts_through_grub(self):
        for link in ('system-update', 'etc/system-update'):
            with self.subTest(link):
                self.setUp()
                self.good_start()
                self.assertTrue(self.boot())
                self.login()
                self.put(link, '').unlink()
                (self.root / link).symlink_to('/var/cache/gone')
                self.assertIn('installs updates', self.do('shutdown'))
                self.assertFalse(self.stages())  # the update: neither "start" nor "shutdown" runs in it
                (self.root / link).unlink()
                self.assertFalse(self.boot())
                self.assertEqual(self.said, '')  # not taken for a direct start that failed
                self.login()
                self.assertIn('direct start next', self.do('shutdown'))

    def test_a_waiting_update_gets_a_start_through_grub(self):
        self.env['AURA'] = str(self.put('var/lib/aura.bin', AURA))
        self.env['CONFIG'] = str(self.put('var/lib/aura.conf', ''))
        self.good_start()
        self.assertTrue(self.boot())
        self.login()
        self.due.parent.mkdir(parents=True)
        self.due.touch()  # update-aura in a direct start
        self.assertIn('through GRUB', self.do('status'))
        self.assertIn('needs a start through GRUB', self.do('shutdown'))
        self.env['UPDATE_RESULT'] = '1'
        self.assert_grub(menu=False)
        self.login()
        self.assertIn('needs a start through GRUB', self.do('shutdown'))
        self.env['UPDATE_RESULT'] = '0'
        self.assert_grub(menu=False)
        self.assertFalse(self.due.exists())
        self.assertEqual(self.updates.read_text(), 'run\nrun\n')  # without the AURA of direct starts
        self.login()
        self.assertIn('direct start next', self.do('shutdown'))
        self.assertTrue(self.boot())
        self.assertEqual(self.updates.read_text(), 'run\nrun\n')

    def test_stopping_the_service_allows_nothing(self):
        self.good_start()
        self.assertTrue(self.boot())
        self.login()
        self.env['SYSTEM_STATE'] = 'running'
        self.assertIn('not shutting down', self.do('shutdown'))
        self.assertFalse(self.marker.exists())

    def test_the_owners_settings_come_along(self):
        self.put('etc/aura.conf', 'chosen.aura,serial-console=1')
        self.good_start()
        self.assertIn(b'\nchosen.aura,serial-console=1\nboot=',
                      (self.root / 'boot/efi/m1n1/boot-direct.bin').read_bytes().replace(AURA, b'\n'))

    def test_stage_2_gets_no_line_that_hides_what_to_start(self):
        self.put('etc/aura.conf', '# my settings\n\nmitigations=gofetch\n  display=1080p\nchainload=x;y\nnonsense\n'
                                  'display=2160p\n')
        self.good_start()
        self.assertTrue((self.root / 'boot/efi/m1n1/boot-direct.bin').read_bytes().startswith(
            AURA + b'mitigations=gofetch\ndisplay=2160p\nboot='))

    def test_the_device_tree_for_the_firmware(self):
        mtp, profile = b'apple,t8112-mtp\0', b'apple,j613-25g83-profile\0'
        cases = (
            ('j413', '27.2', 'mBoot-20457.41.3', 'fw27'), ('j413', '27.4 beta', 'mBoot-20457.80.49.0.1', 'fw27'),
            ('j413', '26.6.2', 'mBoot-18000.161.10', 'plain'), ('j413', 'unknown', 'mBoot-30000.1.1', 'plain'),
            ('j613', '26.6.2', 'mBoot-18000.161.10', '25g83'), ('j613', '26.7', 'mBoot-18000.161.10.701.1', '25g83'),
            ('j613', '26.6', 'mBoot-18000.161.9', 'plain'), ('j613', 'unknown', 'mBoot-18000.161.100', 'plain'),
            ('j613', '27.2', 'mBoot-20457.41.3', 'plain'), ('j413', None, None, None), ('j613', None, None, None),
            ('j473', '27.2', 'mBoot-20457.41.3', 'plain'), ('j873g', None, None, 'one'),
        )
        for board, firmware, iboot, expected in cases:
            with self.subTest(f'{board} {firmware}'):
                self.setUp()
                self.tree('one', 't8112-j413', mtp + b'plain')
                self.tree('one', 't8112-j413-fw27', mtp + b'apple,rtkit-keep-running\0fw27')
                self.tree('one', 't8112-j473', mtp + b'plain')
                self.tree('one', 't8112-j473-fw27', mtp + b'fw27')  # Stage 2 sees no difference
                self.tree('one', 't8122-j613', b'plain')
                self.tree('one', 't8122-j613-25g83', profile + b'25g83')
                self.put('proc/device-tree/compatible', f'apple,{board}\0')
                if firmware is not None:
                    self.put('proc/device-tree/chosen/aurora,os-fw-version', firmware + '\0')
                    self.put('proc/device-tree/chosen/aurora,iboot2-version', iboot + '\0')
                said = self.good_start()[1]
                if expected is None:
                    self.assertIn('did not name that of this Mac', said)
                else:
                    self.assertIn('direct start next', said)
                    self.assertTrue((self.root / 'boot/efi/aurora/direct/board.dtb').read_bytes()
                                    .endswith(expected.encode()))

    def test_another_stage_2_for_direct_starts(self):
        self.env['AURA'] = str(self.put('var/lib/aura.bin', b'mine ##aura_ver##1.0.0b24\0'))
        self.good_start()
        self.assertTrue((self.root / 'boot/efi/m1n1/boot-direct.bin').read_bytes().startswith(b'mine'))

    def test_refusals_leave_grub(self):
        def policy():
            self.put('proc/device-tree/chosen/aurora,boot-security/measurement@0/policy', 'enforce\0')
        cases = {
            'not an aura image': lambda: self.put('usr/lib/aurora-boot/aura.bin', 'x'),
            'damaged': lambda: self.put('usr/lib/modules/one/dtb/apple/t8152-j873g.dtb', b'\xd0\x0d\xfe\xedcut'),
            'no device tree for j999': lambda: self.put('proc/device-tree/compatible', 'apple,j999\0'),
            'unknown format': lambda: self.put('boot/initramfs-one.img', ''),
            'no boot entry': lambda: self.setenv(saved_entry='gone'),
            'too long': lambda: (self.kernel('long', 'x' * 1100), self.setenv(saved_entry='long')),
            'more than one initramfs': lambda: self.setenv(tuned_initrd='/more.img'),
            'not the partition': lambda: self.put('proc/device-tree/chosen/aurora,efi-system-partition', 'other'),
            'sets the kernel options': lambda: self.put('etc/aura.conf', 'chosen.bootargs=quiet\n'),
            'signed files only': policy,
        }
        for reason, damage in cases.items():
            with self.subTest(reason):
                self.setUp()
                self.good_start()
                self.assertTrue(self.boot())
                self.login()
                damage()
                self.assertIn(reason, self.do('shutdown'))
                self.assertFalse(self.boot())


if __name__ == '__main__':
    unittest.main()
