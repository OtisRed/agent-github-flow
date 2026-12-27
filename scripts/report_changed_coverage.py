"""Report changed-line coverage from two artifacts, without a coverage gate."""
import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from validate_coverage_artifact import lcov_files, python_files, validate

HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@')


def git(root, *args):
    return subprocess.run(
        ['git', '-C', str(root), '--literal-pathspecs', *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout


def changed_lines(root, base, head):
    paths = git(root, 'diff', '--name-only', '-z', '--diff-filter=AMT', '--no-renames',
                base, head).decode('utf-8').split('\0')
    changed = {}
    for path in filter(None, paths):
        patch = git(root, 'diff', '--no-color', '--no-ext-diff', '--no-textconv',
                    '--no-renames', '-U0', base, head, '--', path)
        lines = set()
        for row in patch.decode('utf-8', errors='replace').splitlines():
            if match := HUNK.match(row):
                start, count = int(match[1]), int(match[2] or 1)
                lines.update(range(start, start + count))
        if lines:
            changed[path] = lines
    return changed


def read_artifact(artifact, sha, root, reported_root):
    errors = validate(artifact, sha, root, check_paths=False)
    if errors:
        raise ValueError(f'{sha}: {"; ".join(errors)}')
    files = {
        **python_files(artifact / 'python-coverage.xml', root, line_details=True),
        **lcov_files(artifact / 'node-lcov.info', root, line_details=True),
    }
    if reported_root:
        prefix = reported_root.rstrip('/') + '/'
        return {name.removeprefix(prefix): rows for name, rows in files.items()}
    return files


def classify(path, lines, coverage):
    measured = coverage.get(path, {})
    return {
        'hit': sorted(n for n in lines if measured.get(n, 0) > 0),
        'missed': sorted(n for n in lines if measured.get(n) == 0),
        'unmeasured': sorted(lines - measured.keys()),
    }


def report(root, base_sha, head_sha, base_artifact, head_artifact, reported_root=None):
    base = read_artifact(base_artifact, base_sha, root, reported_root)
    head = read_artifact(head_artifact, head_sha, root, reported_root)
    new = changed_lines(root, base_sha, head_sha)
    old = changed_lines(root, head_sha, base_sha)
    counts = Counter(hit=0, missed=0, unmeasured=0)
    files = []
    for path in sorted(new.keys() | old.keys()):
        before = classify(path, old.get(path, set()), base)
        after = classify(path, new.get(path, set()), head)
        counts.update({kind: len(lines) for kind, lines in after.items()})
        files.append({'path': path, 'base_changed': before, 'head_changed': after})
    return {
        'base': base_sha,
        'head': head_sha,
        'comparison': 'descriptive-only: historical artifacts omit a runtime profile',
        'head_totals': dict(counts),
        'files': files,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base_sha')
    parser.add_argument('head_sha')
    parser.add_argument('base_artifact', type=Path)
    parser.add_argument('head_artifact', type=Path)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--reported-root', help='Absolute source prefix in both CI reports')
    args = parser.parse_args()
    try:
        details = report(args.root, args.base_sha, args.head_sha,
                         args.base_artifact, args.head_artifact, args.reported_root)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'changed coverage unavailable: {error}\n')
    print(json.dumps(details, indent=2))


if __name__ == '__main__':
    main()
