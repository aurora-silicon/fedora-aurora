#!/usr/bin/env python3
"""Verify RPM signatures against an isolated single-key RPM trust database."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
FINGERPRINT = re.compile(r'[0-9a-f]{40}')
KEY_FINGERPRINT_LINE = re.compile(r'\bkey fingerprint:\s*([0-9a-f]{40})\b', re.I)
SIGNATURE_OK_LINE = re.compile(r'\bsignature\b.*:\s*OK\s*$', re.I)
FAILURE_LINE = re.compile(r'\b(?:NOT OK|NOKEY|MISSING KEYS|BAD)\b', re.I)
DEFAULT_BATCH_MAX_BYTES = 65536
DEFAULT_BATCH_MAX_ITEMS = 512


def normalize_fingerprint(value):
    normalized = (value or '').strip().lower()
    if not FINGERPRINT.fullmatch(normalized):
        raise ValueError(f'invalid signing key fingerprint: {value!r}')
    return normalized


def chunk_paths(paths, *, max_bytes=DEFAULT_BATCH_MAX_BYTES, max_items=DEFAULT_BATCH_MAX_ITEMS):
    """Yield Path lists bounded safely below ARG_MAX and `max_items`."""
    if max_bytes <= 0 or max_items <= 0:
        raise ValueError('batch limits must be positive')
    batch = []
    used_bytes = 0
    for item in paths:
        path = Path(item)
        item_bytes = len(str(path).encode('utf-8')) + 1
        if batch and (len(batch) >= max_items or used_bytes + item_bytes > max_bytes):
            yield batch
            batch = []
            used_bytes = 0
        batch.append(path)
        used_bytes += item_bytes
    if batch:
        yield batch


def _split_lines(output):
    """Split command output strictly on ASCII LF (stripping optional CR), never Unicode line breaks."""
    lines = output.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    return [line[:-1] if line.endswith('\r') else line for line in lines]


def _is_unsafe_path_char(ch):
    code = ord(ch)
    if code < 32 or code == 127:
        return True
    category = unicodedata.category(ch)
    if category[0] == 'C' or category in ('Zl', 'Zp'):
        return True
    return len((ch + 'x').splitlines()) > 1


def _validate_path_chars(path, *, label='RPM path'):
    text = os.fspath(path)
    if any(_is_unsafe_path_char(ch) for ch in text):
        raise ValueError(f'unsafe {label} with control characters: {text!r}')
    return path


def query_rpms(paths, queryformat, *, check_output=None,
               max_bytes=DEFAULT_BATCH_MAX_BYTES, max_items=DEFAULT_BATCH_MAX_ITEMS):
    """Run batched `rpm -qp --qf` queries for single-line scalar tags, returning one row per path."""
    targets = [_validate_path_chars(Path(item), label='RPM path') for item in paths]
    if not targets:
        return []
    output_runner = check_output or subprocess.check_output
    qf = queryformat if queryformat.endswith('\n') else f'{queryformat}\n'
    rows = []
    for batch in chunk_paths(targets, max_bytes=max_bytes, max_items=max_items):
        output = output_runner(
            ['rpm', '-qp', '--qf', qf, '--', *(os.fspath(path) for path in batch)],
            text=True,
        )
        batch_rows = _split_lines(output)
        if len(batch_rows) != len(batch):
            raise ValueError(
                f'rpm -qp returned {len(batch_rows)} record(s) for {len(batch)} RPM(s)'
            )
        rows.extend(batch_rows)
    return rows


def _validate_rpm_path(item):
    path = _validate_path_chars(Path(item), label='RPM path')
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'unsafe RPM path: {path}')
    return path


def _verify_signature_lines(path, lines, expected):
    signature_ok = False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if any(_is_unsafe_path_char(ch) for ch in line):
            raise ValueError(f'unexpected control character in rpmkeys --checksig output for {path.name}')
        if FAILURE_LINE.search(line):
            raise ValueError(f'RPM signature check failed for {path.name}: {line}')
        if SIGNATURE_OK_LINE.search(line):
            match = KEY_FINGERPRINT_LINE.search(line)
            if not match:
                raise ValueError(f'RPM signature lacks key fingerprint for {path.name}: {line}')
            actual = match.group(1).lower()
            if actual != expected:
                raise ValueError(f'RPM signed by {actual}, expected {expected}: {path.name}')
            signature_ok = True
    if not signature_ok:
        raise ValueError(f'RPM lacks a valid signature from {expected}: {path.name}')


def _verify_batch_output(batch, output, expected):
    expected_headers = {f'{os.fspath(path)}:': path for path in batch}
    seen_headers = {}
    sections = {}
    current = None
    next_idx = 0
    for raw_line in _split_lines(output):
        if not raw_line.strip(' \t'):
            continue
        if raw_line in seen_headers:
            raise ValueError(f'duplicate rpmkeys --checksig entry for {seen_headers[raw_line].name}')
        if next_idx < len(batch) and raw_line == f'{os.fspath(batch[next_idx])}:':
            current = batch[next_idx]
            seen_headers[raw_line] = current
            sections[current] = []
            next_idx += 1
        elif raw_line in expected_headers or raw_line[0] not in (' ', '\t'):
            raise ValueError(f'unexpected rpmkeys --checksig output: {raw_line.strip()}')
        else:
            if current is None:
                raise ValueError(
                    f'unexpected rpmkeys --checksig output before package header: {raw_line.strip()}'
                )
            sections[current].append(raw_line.strip())
    for path in batch:
        if f'{os.fspath(path)}:' not in seen_headers:
            raise ValueError(f'rpmkeys --checksig omitted {path.name}')
    for path in batch:
        _verify_signature_lines(path, sections[path], expected)


def _verify_rpm_batch(batch, database, expected, output_runner):
    if len(batch) == 1:
        verify_rpm_signature(batch[0], database, expected, check_output=output_runner)
        return
    try:
        output = output_runner(
            ['rpmkeys', '--dbpath', str(database), '--checksig', '--verbose', '--',
             *(os.fspath(path) for path in batch)],
            text=True,
        )
    except subprocess.CalledProcessError as error:
        if isinstance(error.output, str) and error.output.strip():
            _verify_batch_output(batch, error.output, expected)
        mid = len(batch) // 2
        _verify_rpm_batch(batch[:mid], database, expected, output_runner)
        _verify_rpm_batch(batch[mid:], database, expected, output_runner)
        raise error
    _verify_batch_output(batch, output, expected)


def init_trust_db(database, public_key, expected_fingerprint, *, run=None, check_output=None):
    """Import only `public_key` into an isolated RPM DB and verify its sole fingerprint."""
    expected = normalize_fingerprint(expected_fingerprint)
    public_key = _validate_path_chars(Path(public_key), label='public key path')
    if public_key.is_symlink() or not public_key.is_file():
        raise ValueError(f'unsafe public key path: {public_key}')
    runner = run or (lambda *args, **kwargs: subprocess.run(args, check=True, **kwargs))
    output_runner = check_output or subprocess.check_output
    runner('rpmkeys', '--dbpath', str(database), '--import', '--', os.fspath(public_key))
    listing = output_runner(['rpmkeys', '--dbpath', str(database), '--list'], text=True)
    listed = []
    for line in _split_lines(listing):
        line = line.strip()
        if not line:
            continue
        if any(_is_unsafe_path_char(ch) for ch in line):
            raise ValueError(f'unexpected rpmkeys --list output: {line!r}')
        token = line.split(None, 1)[0].lower()
        if not FINGERPRINT.fullmatch(token):
            raise ValueError(f'unexpected rpmkeys --list output: {line}')
        listed.append(token)
    if listed != [expected]:
        raise ValueError(f'isolated RPM trust DB holds {listed}, expected only [{expected}]')


def verify_rpm_signature(path, database, expected_fingerprint, *, check_output=None):
    """Verify an RPM has a valid signature from `expected_fingerprint` in `database`."""
    expected = normalize_fingerprint(expected_fingerprint)
    path = _validate_rpm_path(path)
    output_runner = check_output or subprocess.check_output
    output = output_runner(
        ['rpmkeys', '--dbpath', str(database), '--checksig', '--verbose', '--', os.fspath(path)],
        text=True,
    )
    _verify_batch_output([path], output, expected)


def verify_rpm_signatures(paths, database, expected_fingerprint, *, check_output=None,
                          max_bytes=DEFAULT_BATCH_MAX_BYTES, max_items=DEFAULT_BATCH_MAX_ITEMS):
    """Verify all RPMs in `paths` in safe batches against `database`."""
    expected = normalize_fingerprint(expected_fingerprint)
    validated = [_validate_rpm_path(item) for item in paths]
    if not validated:
        return 0
    unique_targets = list(dict.fromkeys(validated))
    output_runner = check_output or subprocess.check_output
    for batch in chunk_paths(unique_targets, max_bytes=max_bytes, max_items=max_items):
        _verify_rpm_batch(batch, database, expected, output_runner)
    return len(validated)


def verify_rpms(paths, public_key, expected_fingerprint, *, skip_source=False, run=None, check_output=None):
    """Verify all binary RPMs in `paths` using a fresh isolated RPM database."""
    targets = []
    for item in paths:
        path = Path(item)
        if skip_source and path.name.endswith(('.src.rpm', '.nosrc.rpm')):
            continue
        targets.append(path)
    if not targets:
        raise ValueError('no RPMs supplied for signature verification')
    with tempfile.TemporaryDirectory(prefix='aurora-rpm-trust-') as temporary:
        init_trust_db(Path(temporary), public_key, expected_fingerprint, run=run, check_output=check_output)
        verify_rpm_signatures(targets, Path(temporary), expected_fingerprint, check_output=check_output)
    return len(targets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', type=Path, default=ROOT / 'keys/RPM-GPG-KEY-aurora')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--fingerprint')
    group.add_argument('--fingerprint-file', type=Path, default=ROOT / 'keys/fingerprint.txt')
    parser.add_argument('--skip-source', action='store_true',
                        help='skip .src.rpm and .nosrc.rpm inputs')
    parser.add_argument('rpms', nargs='+', type=Path)
    args = parser.parse_args()
    fingerprint = args.fingerprint if args.fingerprint is not None else args.fingerprint_file.read_text().strip()
    count = verify_rpms(args.rpms, args.key, fingerprint, skip_source=args.skip_source)
    print(f'Verified {count} RPM signature(s) against isolated key {normalize_fingerprint(fingerprint)}')


if __name__ == '__main__':
    main()
