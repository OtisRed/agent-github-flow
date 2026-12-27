"""Checks for the exact-SHA coverage artifact validator."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from child_coverage import python_command

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/validate_coverage_artifact.py'
SHA = 'a' * 40
XML = '''<?xml version="1.0" ?><coverage version="7.13.4"><sources><source>{src}</source></sources>
<packages><package name="p"><classes><class name="m.py" filename="{name}">
<lines><line number="1" hits="{hits}"/></lines></class></classes></package></packages></coverage>'''


class CoverageArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root, self.out = base / 'repo', base / 'coverage'
        (self.root / 'src').mkdir(parents=True)
        (self.root / 'src/m.py').write_text('x = 1\n')
        (self.root / 'src/a.mjs').write_text('export const a = 1;\n')
        self.out.mkdir()
        self.write(revision=SHA + '\n')

    def tearDown(self):
        self.temp.cleanup()

    def write(self, revision=None, name='m.py', hits=1, lcov=None):
        if revision is not None:
            (self.out / 'revision.txt').write_bytes(revision.encode())
        (self.out / 'python-coverage.xml').write_text(
            XML.format(src=self.root / 'src', name=name, hits=hits))
        (self.out / 'node-lcov.info').write_text(
            lcov if lcov is not None else f'TN:\nSF:{self.root / "src/a.mjs"}\nDA:1,1\nend_of_record\n')

    def run_validator(self, *extra, sha=SHA):
        return subprocess.run([*python_command(SCRIPT, '-I'), str(self.out), sha,
                               '--root', str(self.root), *extra], capture_output=True, text=True, timeout=10)

    def test_valid_artifact_with_required_paths(self):
        result = self.run_validator('--require', 'src/m.py', '--require', 'src/a.mjs')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(f'valid for {SHA}', result.stdout)

    def test_revision_must_match_exactly(self):
        for revision in ('b' * 40 + '\n', SHA, SHA + '\n\n', SHA.upper() + '\n', ' ' + SHA + '\n'):
            with self.subTest(revision=revision):
                self.write(revision=revision)
                result = self.run_validator()
                self.assertEqual(result.returncode, 1)
                self.assertIn('revision.txt does not contain exactly', result.stdout)

    def test_expected_sha_must_be_full_lowercase(self):
        for sha in ('a' * 7, 'A' * 40, 'g' * 40):
            with self.subTest(sha=sha):
                self.assertIn('not 40 lowercase hex', self.run_validator(sha=sha).stdout)

    def test_missing_revision_and_reports(self):
        for name in ('revision.txt', 'python-coverage.xml', 'node-lcov.info'):
            with self.subTest(name=name):
                self.write(revision=SHA + '\n')
                (self.out / name).unlink()
                result = self.run_validator()
                self.assertEqual(result.returncode, 1)
                self.assertIn(name, result.stdout)

    def test_reports_paths_missing_from_revision(self):
        self.write(name='gone.py', lcov='SF:src/ghost.mjs\nDA:1,1\nend_of_record\n')
        result = self.run_validator()
        self.assertEqual(result.returncode, 1)
        self.assertIn('python report path missing in revision: src/gone.py', result.stdout)
        self.assertIn('node report path missing in revision: src/ghost.mjs', result.stdout)

    def test_invalid_reports_fail_closed(self):
        (self.out / 'python-coverage.xml').write_text('<coverage')
        (self.out / 'node-lcov.info').write_text('TN:\n')
        result = self.run_validator()
        self.assertIn('python-coverage.xml invalid', result.stdout)
        self.assertIn('node-lcov.info invalid', result.stdout)

    def test_empty_xml_and_unfinished_lcov_fail_closed(self):
        (self.out / 'python-coverage.xml').write_text('<coverage/>', encoding='utf-8')
        (self.out / 'node-lcov.info').write_text('SF:src/a.mjs\nDA:1,1\n', encoding='utf-8')
        result = self.run_validator()
        self.assertEqual(result.returncode, 1)
        self.assertIn('no Python source records', result.stdout)
        self.assertIn('unfinished SF record', result.stdout)

    def test_existing_source_outside_root_is_rejected(self):
        outside = self.root.parent / 'outside.mjs'
        outside.write_text('export {};\n', encoding='utf-8')
        self.write(lcov=f'SF:{outside}\nDA:1,1\nend_of_record\n')
        result = self.run_validator()
        self.assertEqual(result.returncode, 1)
        self.assertIn('node report path missing in revision', result.stdout)

    def test_required_path_must_be_executed(self):
        self.write(hits=0)
        result = self.run_validator('--require', 'src/m.py', '--require', 'spikes/x/receiver.py')
        self.assertIn('required path has no executed lines: src/m.py', result.stdout)
        self.assertIn('required path not reported: spikes/x/receiver.py', result.stdout)


if __name__ == '__main__':
    unittest.main()
