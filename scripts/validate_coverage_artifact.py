"""Validate an exact-revision coverage artifact before it is trusted.

Usage: validate_coverage_artifact.py DIR SHA [--root ROOT] [--require PATH ...]
Exit 0 only when revision.txt names SHA, both reports parse, every reported
source exists under ROOT, and every --require path has executed lines.
"""
import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SHA = re.compile(r'[0-9a-f]{40}')


def _relative(name, root):
    if not name or Path(name).parts.count('..'):
        return None
    try:
        return (root / name).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def python_files(xml_path, root, *, line_details=False):
    tree = ET.parse(xml_path)
    if tree.getroot().tag != 'coverage':
        raise ValueError('python-coverage.xml: root element is not <coverage>')
    sources = [s.text.strip() for s in tree.iter('source') if s.text and s.text.strip()]
    files = {}
    for cls in tree.iter('class'):
        name = cls.get('filename') or ''
        joined = [str(Path(s) / name) for s in sources]
        resolved = [r for r in (_relative(c, root) for c in [name] + joined) if r]
        rel = next((r for r in resolved if (root / r).is_file()),
                   next((r for r in (_relative(c, root) for c in joined) if r), resolved[0] if resolved else name))
        counts = files.setdefault(rel, {})
        for line in cls.iter('line'):
            number, hits = int(line.attrib['number']), int(line.attrib['hits'])
            counts[number] = counts.get(number, 0) + hits
    if not files:
        raise ValueError('no Python source records')
    if line_details:
        return files
    return {path: sum(hits > 0 for hits in rows.values()) for path, rows in files.items()}


def lcov_files(lcov_path, root, *, line_details=False):
    files, current = {}, None
    for raw in lcov_path.read_text(encoding='utf-8').splitlines():
        if raw.startswith('SF:'):
            if current is not None or not raw[3:]:
                raise ValueError('incomplete SF record')
            current = _relative(raw[3:], root) or raw[3:]
            files.setdefault(current, {})
        elif raw.startswith('DA:') and current is not None:
            fields = raw[3:].split(',')
            number, hits = int(fields[0]), int(fields[1])
            counts = files[current]
            counts[number] = counts.get(number, 0) + hits
        elif raw == 'end_of_record':
            current = None
    if current is not None:
        raise ValueError('unfinished SF record')
    if not files:
        raise ValueError('no SF records')
    if line_details:
        return files
    return {path: sum(hits > 0 for hits in rows.values()) for path, rows in files.items()}


def validate(directory, sha, root, required=(), *, check_paths=True):
    directory, root, errors = Path(directory), Path(root), []
    if not SHA.fullmatch(sha):
        return [f'expected SHA is not 40 lowercase hex: {sha!r}']
    revision = directory / 'revision.txt'
    try:
        if revision.read_bytes() != (sha + '\n').encode():
            errors.append(f'revision.txt does not contain exactly {sha}')
    except OSError as error:
        errors.append(f'revision.txt unreadable: {error.strerror}')
    reports = {}
    for label, name, reader in (('python', 'python-coverage.xml', python_files),
                                ('node', 'node-lcov.info', lcov_files)):
        path = directory / name
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f'{name} missing or empty')
            continue
        try:
            reports[label] = reader(path, root)
        except (OSError, ET.ParseError, ValueError, IndexError, KeyError) as error:
            errors.append(f'{name} invalid: {error}')
            continue
        for rel in sorted(reports[label]):
            if check_paths and (_relative(rel, root) is None or not (root / rel).is_file()):
                errors.append(f'{label} report path missing in revision: {rel}')
    merged = {}
    for files in reports.values():
        for rel, hits in files.items():
            merged[rel] = merged.get(rel, 0) + hits
    for rel in required:
        if rel not in merged:
            errors.append(f'required path not reported: {rel}')
        elif merged[rel] == 0:
            errors.append(f'required path has no executed lines: {rel}')
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('directory')
    parser.add_argument('sha')
    parser.add_argument('--root', default='.')
    parser.add_argument('--require', action='append', default=[])
    args = parser.parse_args(argv)
    errors = validate(args.directory, args.sha, args.root, args.require)
    for error in errors:
        print(f'coverage artifact: {error}')
    if not errors:
        print(f'coverage artifact: valid for {args.sha}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
