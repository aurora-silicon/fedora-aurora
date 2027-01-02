"""aurora-direct-boot against a fake Mac: what the stages do, then what the services do."""
import fcntl
import os
from pathlib import Path
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(os.environ.get('DIRECT_BOOT_TOOL', Path(__file__).resolve().parent / 'aurora-direct-boot'))
UPDATER = TOOL.with_name('bootchain.py')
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
    # The device of the partition with this PARTUUID, if it is the one mounted there
    'findmnt': f'''import os, sys
esp = os.environ["AURORA_DIRECT_BOOT_ROOT"] + "/boot/efi"
if sys.argv[1:] != ["-nro", "SOURCE", "-S", "PARTUUID={UUID}", "-M", esp]:
    sys.exit(1)
print("/dev/esp")''',
    'blockdev': 'import sys; sys.exit(sys.argv[1:] != ["--flushbufs", "/dev/esp"])',
    # A job for one of these targets is waiting
    'systemctl': '''import os, sys
if sys.argv[1:4] != ["show", "-P", "Job"]:
    sys.exit(1)
print(*("27039" if unit == os.environ["JOB"] else "" for unit in sys.argv[4:]), sep="\\n\\n")''',
}

# Runs the tool, names each step that changes something, and kills it before the step with this number
STEPS = '''import builtins, os, signal, subprocess, sys
tool, last = sys.argv[1], int(sys.argv[2])
steps = 0
def before(module, name, describe):
    real = getattr(module, name)
    def call(*args, **options):
        global steps
        step = describe(*args)
        if step:
            steps += 1
            if steps == last:
                os.kill(os.getpid(), signal.SIGKILL)
            print(step)
        return real(*args, **options)
    setattr(module, name, call)
before(os, "unlink", lambda path: f"remove {os.path.basename(path)}")
before(os, "sync", lambda: "sync")
before(os, "fsync", lambda fd: "fsync")  # by now the file is written, and before that it is empty
before(subprocess, "run", lambda cmd, **options: " ".join(cmd[:2]))
before(builtins, "open", lambda path, mode="r": "w" in mode and f"write {os.path.basename(path)}")
sys.argv[1:] = ["shutdown"]
exec(compile(open(tool).read(), tool, "exec"), {"__name__": "__main__"})
'''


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
        self.env = {**os.environ, 'AURORA_DIRECT_BOOT_ROOT': str(self.root), 'JOB': 'reboot.target',
                    'PATH': f'{self.bin}:{os.environ["PATH"]}'}
        for name in ('AURA', 'M1N1', 'CONFIG', 'DTBS'):
            self.env.pop(name, None)
        self.grubenv = self.put('boot/grub2/grubenv', '')
        self.marker = self.put('boot/efi/m1n1/boot-ctxr.bin', 'stage 2').parent.parent / 'aura-try'
        self.put('usr/lib/aurora-boot/aura.bin', AURA)
        self.put('usr/libexec/aurora/bootchain.py', UPDATER.read_bytes())
        self.put('proc/device-tree/compatible', 'apple,j873g\0apple,t8152\0')
        self.put('proc/device-tree/chosen/aurora,efi-system-partition', UUID.upper() + '\0')
        self.put('proc/device-tree/chosen/aura,stage1-version', '1.0.0b23\0')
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

    def do(self, command, **options):
        return subprocess.run([sys.executable, '-I', TOOL, command], env=self.env, check=True,
                              capture_output=True, text=True, **options).stdout

    def stages(self):
        """Stage 1 and what follows it, up to the kernel. True for a direct start."""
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

    def login(self):
        """Someone was logged in for two minutes."""
        self.setenv(boot_success=1)

    def good_start(self):
        direct = self.stages()
        self.login()
        return direct, self.do('shutdown')

    def assert_grub(self, menu):
        self.assertFalse(self.stages())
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

    def test_a_start_that_was_not_good_is_followed_by_grub_with_its_menu(self):
        for hang in ('before Linux', 'later, and someone presses the power button'):
            with self.subTest(hang):
                self.setUp()
                self.good_start()
                self.assertTrue(self.stages())
                if hang != 'before Linux':
                    self.assertIn('not confirmed as good', self.do('shutdown'))
                self.assert_grub(menu=True)
                self.assertIn('not good: 1 (limit 2', self.do('status'))
                self.login()
                self.assertEqual(self.do('shutdown'), 'direct start next\n')

    def test_a_power_cut_after_a_start_was_good(self):
        self.good_start()
        self.assertTrue(self.stages())
        self.login()
        self.assert_grub(menu=False)

    def test_two_in_a_row_stop_direct_starts(self):
        self.good_start()
        for _ in range(2):
            self.assertTrue(self.stages())
            said = self.good_start()[1]
        self.assertIn('2 direct starts in a row with these files were not good', said)
        self.assertEqual(self.good_start()[0], False)
        self.do('retry')
        self.do('shutdown')
        self.assertTrue(self.good_start()[0])
        self.assertNotIn('not good', self.do('status'))

    def test_a_good_direct_start_or_new_files_begin_anew(self):
        self.good_start()
        for _ in range(3):
            self.assertTrue(self.stages())
            self.assertEqual(self.good_start(), (False, 'direct start next\n'))
            self.assertEqual(self.good_start(), (True, 'direct start next\n'))
        self.stages(), self.good_start(), self.stages(), self.good_start()
        self.kernel('two')
        self.setenv(saved_entry='two')
        self.assertEqual(self.good_start(), (False, 'direct start next, with new files\n'))
        self.assertTrue(self.stages())

    def test_a_stage1_that_takes_no_image(self):
        self.put('proc/device-tree/chosen/aura,stage1-version', '1.0.0b3\0')
        self.assertIn('does not take an image', self.good_start()[1])
        self.assertFalse(self.marker.exists())
        self.put('proc/device-tree/chosen/aura,stage1-version', '1.0.0b23\0')
        self.stage1_takes_images = False  # although it says so
        for _ in range(3):
            said = self.good_start()[1]
        self.assertIn('were not good', said)
        self.assertFalse(self.marker.exists())

    def test_requests_for_grub(self):
        self.good_start()
        for ask in (lambda: self.setenv(next_entry='one'), lambda: self.setenv(menu_show_once=1),
                    lambda: self.setenv(menu_show_once_timeout=5), lambda: self.do('menu'),
                    lambda: self.put('run/systemd/reboot-to-boot-loader-menu', '5000000')):
            self.assertTrue(self.stages())
            self.login()
            ask()
            self.assertIn('GRUB was asked for', self.do('shutdown'))
            shutil.rmtree(self.root / 'run')
            self.setenv(menu_show_once_timeout=None)
            self.assertEqual(self.good_start(), (False, 'direct start next\n'))

    def test_update_aura_at_work(self):
        self.good_start()
        self.assertTrue(self.stages())
        self.login()
        with open(self.root / 'run/lock/update-aura.lock', 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn('update-aura is at work', self.do('shutdown'))
        self.assert_grub(menu=False)

    def test_a_waiting_update_gets_a_start_through_grub(self):
        self.good_start()
        self.assertTrue(self.stages())
        self.login()
        self.due.parent.mkdir(parents=True)
        self.due.touch()  # update-aura in a direct start
        self.assertIn('through GRUB', self.do('status'))
        self.assertIn('needs a start through GRUB', self.do('shutdown'))
        self.assert_grub(menu=False)

    def test_aurora_stage2_commit_runs_the_waiting_update(self):
        script = TOOL.with_name('aurora-stage2-commit').read_text()
        for path, stand_in in (('/usr/sbin/update-aura', f'{self.bin}/update-aura'),
                               ('/var/lib/', f'{self.root}/var/lib/'), ('/proc/', f'{self.root}/proc/'),
                               ('python3 /usr/libexec/aurora/bootchain.py', 'true')):
            self.assertIn(path, script)
            script = script.replace(path, stand_in)
        (self.bin / 'update-aura').write_text('#!/bin/sh\necho "$*;"\n[ -n "$*" ] || eval "$RESULT"\n')
        (self.bin / 'update-aura').chmod(0o755)
        self.due.parent.mkdir(parents=True)

        def commit(result, code=0):
            done = subprocess.run(['sh', '-c', script], env={**self.env, 'RESULT': result},
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, code)
            return done.stdout.split()
        self.assertEqual(commit('exit 0'), ['--commit;'])
        self.due.touch()
        self.put('proc/device-tree/chosen/aurora,trial', 'm1n1/boot-direct.bin\0')
        self.assertEqual(commit('exit 0'), ['--commit;'])
        self.trial.unlink()
        self.assertTrue(self.due.exists())
        self.assertEqual(commit('kill $PPID', -signal.SIGTERM), ['--commit;', ';'])
        self.assertTrue(self.due.exists())  # the shutdown came first: the next start does it
        self.assertEqual(commit('exit 1', 1), ['--commit;', ';'])
        self.assertFalse(self.due.exists())  # refused, as in any start through GRUB
        self.due.touch()
        self.assertEqual(commit('exit 0'), ['--commit;', ';'])
        self.assertFalse(self.due.exists())

    def test_an_offline_update_starts_through_grub(self):
        for link in ('system-update', 'etc/system-update'):
            with self.subTest(link):
                self.setUp()
                self.good_start()
                self.assertTrue(self.stages())
                self.login()
                self.put(link, '').unlink()
                (self.root / link).symlink_to('/var/cache/gone')
                self.assertIn('installs updates', self.do('shutdown'))
                self.assertFalse(self.stages())

    def test_another_esp_is_left_alone(self):
        self.good_start()
        self.put('proc/device-tree/chosen/aurora,efi-system-partition', 'other')
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.do('menu')
        self.assertIn('is not the partition', error.exception.stderr)
        self.assertEqual(self.marker.read_text(), ARMED)

    def test_status_without_root(self):
        self.assertIn('not direct | good', self.do('status'))
        (self.bin / 'grub2-editenv').write_text('#!/bin/sh\nexit 1\n')
        self.assertIn('not direct | only root', self.do('status'))
        self.assertFalse((self.root / 'run').exists())

    def test_a_new_default_kernel_is_copied(self):
        self.good_start()
        self.stages()
        self.login()
        self.kernel('two')
        self.setenv(saved_entry='two')
        self.assertIn('new files', self.do('shutdown'))
        for name in ('Image', 'board.dtb', 'initrd.img'):
            self.assertIn(b'two', (self.root / 'boot/efi/aurora/direct' / name).read_bytes())
        self.assertTrue(self.stages())

    def on_the_esp(self):
        return [(self.root / 'boot/efi/aurora/direct' / name).read_bytes()
                for name in ('Image', 'initrd.img', 'board.dtb')]

    def files_of(self, kernel):
        return [(self.root / name).read_bytes() for name in (
            f'boot/vmlinuz-{kernel}', f'boot/initramfs-{kernel}.img',
            f'usr/lib/modules/{kernel}/dtb/apple/t8152-j873g.dtb')]

    def shutdown_up_to(self, step):
        return subprocess.run([sys.executable, '-I', '-c', STEPS, TOOL, str(step)], env=self.env,
                              capture_output=True, text=True)

    def new_kernel_after_two_bad_starts(self):
        self.good_start()  # armed: the marker has to go before the files change
        self.put('var/lib/aurora-direct-boot/count', '2')
        self.kernel('two')
        self.setenv(saved_entry='two', boot_success=1)

    def test_a_shutdown_that_is_cut_off_at_any_step(self):
        self.new_kernel_after_two_bad_starts()
        shutil.copytree(self.root, self.root.with_name('before'))
        for step in range(1, 100):
            with self.subTest(step):
                shutil.rmtree(self.root)
                shutil.copytree(self.root.with_name('before'), self.root)
                done = self.shutdown_up_to(step).returncode == 0
                if self.marker.exists() and self.marker.read_text() == ARMED:
                    self.assertIn(self.on_the_esp(), [self.files_of('one'), self.files_of('two')])
                # Whatever is left, the next good start allows a direct one again
                self.stages()
                self.login()
                self.assertIn('direct start next', self.do('shutdown'))
            if done:
                break
        self.assertGreater(step, 30)
        self.assertTrue(done)

    def test_the_order_on_the_disk(self):
        self.new_kernel_after_two_bad_starts()
        files = ('Image', 'initrd.img', 'board.dtb', 'boot-direct.bin')
        steps = [step for step in self.shutdown_up_to(0).stdout.splitlines()
                 if step in ('sync', 'blockdev --flushbufs') or step.endswith((*files, 'aura-try'))]
        flush = ['sync', 'blockdev --flushbufs']
        # FAT has no journal: what was freed is free on the disk before its blocks are used again
        self.assertEqual(steps[:3], ['remove aura-try'] + flush)
        self.assertCountEqual(steps[3:6], [f'remove {name}' for name in files[:3]])
        self.assertEqual(steps[6:8], flush)
        self.assertCountEqual(steps[8:11], [f'write {name}' for name in files[:3]])
        self.assertEqual(steps[11:], flush + ['write aura-try'] + flush)

    def test_another_trial_is_left_alone(self):
        self.stages()
        self.login()
        self.marker.write_text('armed\nm1n1/boot-ctxr.bin.next\n')
        self.assertIn('left alone', self.do('shutdown'))
        self.do('menu')
        self.assertEqual(self.marker.read_text(), 'armed\nm1n1/boot-ctxr.bin.next\n')

    def test_a_trial_that_is_not_committed_yet_is_left_alone(self):
        self.stages()
        self.login()
        self.marker.write_text('spent\nm1n1/boot-ctxr.bin.next\n')
        self.assertIn('no direct start: aura-try has a Stage 2 trial', self.do('shutdown'))
        self.assertIn('aura-try has a Stage 2 trial', self.do('status'))
        self.assertEqual(self.marker.read_text(), 'spent\nm1n1/boot-ctxr.bin.next\n')
        self.assert_grub(menu=False)

    def test_only_a_start_through_stage_1_is_allowed(self):
        for job in ('poweroff.target', 'halt.target'):
            self.env['JOB'] = job
            self.assertIn('direct start next', self.good_start()[1])
        for job in ('', 'kexec.target', 'soft-reboot.target'):
            with self.subTest(job):
                self.marker.write_text(ARMED)
                self.env['JOB'] = job
                self.assertIn('does not restart or power off', self.do('shutdown'))
                self.assertFalse(self.marker.exists())
        self.marker.write_text(ARMED)
        (self.bin / 'systemctl').write_text('#!/bin/sh\nexit 1\n')
        self.assertIn('does not restart or power off', self.do('shutdown'))
        self.assertFalse(self.marker.exists())

    def lines(self):
        """What follows Stage 2 in the image for direct starts."""
        return (self.root / 'boot/efi/m1n1/boot-direct.bin').read_bytes().removeprefix(AURA).splitlines()

    def test_the_owners_settings_come_along(self):
        self.put('etc/m1n1.conf', 'chosen.old=1')
        self.good_start()
        self.assertEqual(self.lines()[:-2], [b'chosen.old=1'])
        self.put('etc/aura.conf', '# mine\n\nmitigations=gofetch\n  display=1080p\nchainload=x;y\ndisplay=2160p')
        self.good_start()
        self.assertEqual(self.lines()[:-2], [b'mitigations=gofetch', b'display=2160p'])

    def test_grubs_default_from_its_other_files(self):
        self.kernel('two')
        for path, content in (('etc/default/grub', 'GRUB_DEFAULT="two"\n'),
                              ('boot/grub2/custom.cfg', 'set default="two"\n')):
            with self.subTest(path):
                self.put(path, content)
                self.good_start()
                self.assertIn(b'two', (self.root / 'boot/efi/aurora/direct/Image').read_bytes())
                self.put(path, content.replace('two', '1'))  # its second entry, whichever that is
                self.assertIn("default '1' is no boot entry", self.good_start()[1])
                self.put(path, '')

    def test_a_boot_directory_on_the_root_file_system(self):
        entry = self.root / 'boot/loader/entries/one.conf'
        entry.write_text(entry.read_text().replace(' /vmlinuz', ' /boot/vmlinuz').replace(' /init', ' /boot/init'))
        self.assertIn('direct start next', self.good_start()[1])

    def test_a_write_that_fails(self):
        self.good_start()
        self.kernel('two')
        self.setenv(saved_entry='two')
        self.assertTrue(self.stages())
        self.login()
        # The kernel is the first file, and the first that is too long
        said = self.do('shutdown', preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (200, 200)))
        self.assertIn('no direct start: [Errno 27]', said)
        self.assertEqual(self.good_start(), (False, 'direct start next, with new files\n'))
        self.assertEqual((self.root / 'boot/efi/aurora/direct/Image').read_bytes(),
                         (self.root / 'boot/vmlinuz-two').read_bytes())

    def test_another_stage_2_for_direct_starts(self):
        self.put('var/lib/aura.bin', b'mine ##aura_ver##1.0.0b24\0')
        self.env['AURA'] = '/var/lib/aura.bin'
        self.good_start()
        self.assertTrue((self.root / 'boot/efi/m1n1/boot-direct.bin').read_bytes().startswith(b'mine'))

    def test_refusals_leave_grub(self):
        def policy():
            self.put('proc/device-tree/chosen/aurora,boot-security/measurement@0/policy', 'enforce\0')
        cases = {
            'not an aura image': lambda: self.put('usr/lib/aurora-boot/aura.bin', 'x'),
            'damaged': lambda: self.put('usr/lib/modules/one/dtb/apple/t8152-j873g.dtb', b'\xd0\x0d\xfe\xedcut'),
            'no device tree for j999': lambda: self.put('proc/device-tree/compatible', 'apple,j999\0'),
            'only Stage 2 can choose': lambda: self.tree('one', 't8152-j873g-fw28', b''),
            'unknown format': lambda: self.put('boot/initramfs-one.img', ''),
            'no boot entry': lambda: self.setenv(saved_entry='gone'),
            'boot entry: Stage 2 cannot read the line': lambda: (
                self.kernel('long', 'x' * 1100), self.setenv(saved_entry='long')),
            'more than one initramfs': lambda: self.setenv(tuned_initrd='/more.img'),
            'has a line twice': lambda: self.put('boot/loader/entries/one.conf', (
                self.root / 'boot/loader/entries/one.conf').read_text() + 'initrd /more.img\n'),
            "only GRUB knows '$extra'": lambda: self.kernel('one', 'ro $extra'),
            'not the partition': lambda: self.put('proc/device-tree/chosen/aurora,efi-system-partition', 'other'),
            'sets the kernel options': lambda: self.put('etc/aura.conf', 'chosen.bootargs=quiet\n'),
            # Stage 2 would lose what follows them: what to start, and the ESP that Stage 1 names
            'cannot read the line': lambda: self.put('etc/aura.conf', f'chosen.long={"x" * 1025}\n'),
            'more than 8 "chosen." lines': lambda: self.put('etc/aura.conf', ''.join(
                f'chosen.{n}=1\n' for n in range(9))),
            'signed files only': policy,
            'other device trees': lambda: self.env.update(DTBS='/boot/mine'),
            "only GRUB knows '$kernelopts'": lambda: self.kernel('one', '$kernelopts'),
        }
        for reason, damage in cases.items():
            with self.subTest(reason):
                self.setUp()
                self.good_start()
                self.assertTrue(self.stages())
                self.login()
                damage()
                self.assertIn(reason, self.do('shutdown'))
                self.assertFalse(self.stages())


if __name__ == '__main__':
    unittest.main()
