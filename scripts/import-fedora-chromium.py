#!/usr/bin/env python3
"""Import Fedora's Chromium recipe into packages/chromium with Aurora's changes.

The recipe is Fedora's dist-git tree for the release branch, byte for byte,
except:

- chromium.spec gets the edits in `edit_spec` (enable VA-API and disable
  V4L2 stateless decode on aarch64, add the heavy-builder marker and an
  Aurora release suffix);
- chromium.conf gets the edit in `edit_conf` (include
  ChromeOSHWVBREncoding and VaapiIgnoreDriverChecks in the default GPU branch
  so VA-API stays active on Apple Silicon under both GL and Vulkan);
- `sources` (Fedora's lookaside list) is kept, and the build fetches those
  archives from Fedora's lookaside cache by their SHA-512.

Fedora 44 is the base directory; a Fedora 45 file that differs goes to f45/.
Run with no arguments to import the current branch heads, or give checkouts.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'packages' / 'chromium'
REPOSITORY = 'https://src.fedoraproject.org/rpms/chromium.git'
RELEASES = {44: 'f44', 45: 'f45'}
SKIP = {'.git', '.gitignore', 'sources'}
AURORA_RELEASE = '.aurora1'
CHANGELOG = """\
* {date} Ryan Murray <ryan@aurorasilicon.org> - {evr}
- Rebuild of Fedora's chromium-{version}-{release}.
- Enable VA-API (use_vaapi=1) and disable V4L2 stateless codec
  (use_v4l2_codec=0) on aarch64 so Chromium decodes H.264, HEVC, VP9 and AV1
  on Apple AVD via libva-v4l2-request instead of stalling in Chromium's
  native V4L2 decoder.
- Add ChromeOSHWVBREncoding and VaapiIgnoreDriverChecks to chromium.conf so
  VA-API decode stays active under Vulkan/WebGPU on Borealis.

"""


def git(*args, cwd=None):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()


def once(text, pattern, replacement, what):
    matches = re.findall(pattern, text, flags=re.M)
    if len(matches) != 1:
        raise SystemExit(f'{what}: expected exactly one match for {pattern!r}, found {len(matches)}')
    return re.sub(pattern, replacement, text, count=1, flags=re.M)


def edit_spec(text, commit, date):
    version_match = re.search(r'^Version:\s+(\S+)$', text, re.M)
    release_match = re.search(r'^Release:\s+(\S+)$', text, re.M)
    if not version_match or not release_match:
        raise SystemExit('chromium.spec: missing Version or Release')
    version, release = version_match[1], release_match[1]
    if not release.endswith('%{?dist}'):
        raise SystemExit(f'chromium.spec: unexpected Release {release}')

    text = ('# aurora-builder: heavy\n'
            '# Imported from Fedora dist-git by scripts/import-fedora-chromium.py; edit that\n'
            '# script, not this file.\n\n') + text

    text = once(
        text,
        r'^%ifarch aarch64\n%if 0%\{\?fedora\} >= 36\n%global use_vaapi 0\n%global use_v4l2_codec 1\n%endif\n%endif$',
        '# Aurora: enable VA-API (libva-v4l2-request -> Apple AVD) on aarch64;\n'
        '# Chromium\'s native V4L2 stateless decoder stalls/resets AVD on HEVC.\n'
        '%ifarch aarch64\n'
        '%if 0%{?fedora} >= 36\n'
        '%global use_vaapi 1\n'
        '%global use_v4l2_codec 0\n'
        '%endif\n'
        '%endif',
        'chromium.spec aarch64 VA-API switch',
    )
    text = once(text, r'^(Release:\s+\S+%\{\?dist\})$', r'\g<1>' + AURORA_RELEASE, 'chromium.spec Release')

    head, marker, history = text.partition('\n%changelog\n')
    if not marker:
        raise SystemExit('chromium.spec: no %changelog')
    rel_base = release.replace('%{?dist}', '')
    entry = CHANGELOG.format(
        date=date,
        version=version,
        release=rel_base,
        evr=f'{version}-{rel_base}{AURORA_RELEASE}',
    )
    return head + marker + entry + history


def edit_conf(text):
    return once(
        text,
        r'^(\s*\*\)\n\s*ENABLE_FEATURES\+=",AcceleratedVideoEncoder)"$',
        r'\g<1>,ChromeOSHWVBREncoding,VaapiIgnoreDriverChecks"',
        'chromium.conf default GPU features',
    )


def checkout(branch, work):
    target = work / branch
    subprocess.run(['git', 'clone', '-q', '--depth=1', '-b', branch, REPOSITORY, str(target)], check=True)
    return target


def files_of(tree, branch, commit, date):
    files = {}
    for path in sorted(tree.iterdir()):
        if path.name in SKIP or not path.is_file():
            if path.is_dir() and path.name != '.git':
                raise SystemExit(f'{tree}: unexpected directory {path.name}')
            continue
        data = path.read_bytes()
        if path.name == 'chromium.spec':
            data = edit_spec(data.decode(), commit, date).encode()
        elif path.name == 'chromium.conf':
            data = edit_conf(data.decode()).encode()
        files[path.name] = (data, path.stat().st_mode & 0o111 != 0)
    files['distgit.json'] = ((json.dumps({
        'repository': REPOSITORY,
        'branch': branch,
        'commit': commit,
        'fetch': {},
    }, indent=2) + '\n').encode(), False)
    files['sources'] = ((tree / 'sources').read_bytes(), False)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--f44', type=Path, help='Fedora 44 dist-git checkout (default: clone f44)')
    parser.add_argument('--f45', type=Path, help='Fedora 45 dist-git checkout (default: clone f45)')
    parser.add_argument('--date', help='changelog date, e.g. "Thu Dec 24 2026" (default: today)')
    parser.add_argument('--check', action='store_true', help='fail if packages/chromium differs instead of writing')
    args = parser.parse_args()
    date = args.date or subprocess.check_output(['date', '+%a %b %d %Y'], text=True).strip()
    with tempfile.TemporaryDirectory() as tmp:
        trees = {}
        for release, branch in RELEASES.items():
            given = getattr(args, branch)
            trees[release] = given.resolve() if given else checkout(branch, Path(tmp))
        commits = {release: git('rev-parse', 'HEAD', cwd=tree) for release, tree in trees.items()}
        if args.date is None and PACKAGE.joinpath('distgit.json').exists():
            old = json.loads(PACKAGE.joinpath('distgit.json').read_text())
            if old['commit'] == commits[44]:
                date = re.search(
                    r'^\* (\w{3} \w{3} \d\d \d{4}) Ryan Murray',
                    PACKAGE.joinpath('chromium.spec').read_text(),
                    re.M,
                )[1]
        base = files_of(trees[44], 'f44', commits[44], date)
        f45 = files_of(trees[45], 'f45', commits[45], date)
        if set(base) - set(f45):
            raise SystemExit(f'f45 lacks {sorted(set(base) - set(f45))}; an overlay cannot remove a file')
        overlay = {name: data for name, data in f45.items() if base.get(name) != data}
    version = re.search(r'^Version:\s+(\S+)$', base['chromium.spec'][0].decode(), re.M)[1]
    wanted = {name: data for name, data in base.items()}
    wanted.update({f'f45/{name}': data for name, data in overlay.items()})
    present = {
        p.relative_to(PACKAGE).as_posix(): (p.read_bytes(), p.stat().st_mode & 0o111 != 0)
        for p in PACKAGE.rglob('*') if p.is_file()
    } if PACKAGE.exists() else {}
    if args.check:
        if present != wanted:
            changed = sorted(
                set(present) ^ set(wanted)
                | {n for n in present.keys() & wanted.keys() if present[n] != wanted[n]}
            )
            raise SystemExit('packages/chromium is not the import of Fedora dist-git: ' + ', '.join(changed))
        print(f'packages/chromium matches f44 {commits[44][:12]} / f45 {commits[45][:12]}')
        return
    for name in set(present) - set(wanted):
        (PACKAGE / name).unlink()
    for name, (data, executable) in wanted.items():
        target = PACKAGE / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if present.get(name) != (data, executable):
            target.write_bytes(data)
            target.chmod(0o755 if executable else 0o644)
    if (PACKAGE / 'f45').is_dir() and not any((PACKAGE / 'f45').iterdir()):
        (PACKAGE / 'f45').rmdir()
    print(f'Imported Chromium {version}: f44 {commits[44][:12]}, f45 {commits[45][:12]}'
          f'{" (overlay: " + ", ".join(sorted(overlay)) + ")" if overlay else ""}')


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main()
