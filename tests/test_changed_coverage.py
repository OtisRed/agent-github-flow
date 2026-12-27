"""Synthetic Git histories and coverage reports for the changed-line report."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from child_coverage import python_command

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'report_changed_coverage.py'


class ChangedCoverageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'repo'
        self.root.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.email', 'synthetic@example.org')
        self.git('config', 'user.name', 'Synthetic')
        (self.root / 'file name.py').write_text('x = 1\ny = 2\n', encoding='utf-8')
        (self.root / 'node.mjs').write_text('export const name = 1;\n', encoding='utf-8')
        self.base = self.commit('base')
        (self.root / 'file name.py').write_text('x = 2\ny = 2\nz = 4\n', encoding='utf-8')
        (self.root / 'node.mjs').write_text('export const name = 2;\n', encoding='utf-8')
        (self.root / 'not measured.sh').write_text('echo hi\n', encoding='utf-8')
        self.head = self.commit('head')
        self.base_art = self.artifact('base', self.base)
        self.head_art = self.artifact('head', self.head)

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.root), *args], check=True,
                              capture_output=True, encoding='utf-8', timeout=20).stdout.strip()

    def commit(self, title):
        self.git('add', '.')
        self.git('-c', 'commit.gpgsign=false', 'commit', '-qm', title)
        return self.git('rev-parse', 'HEAD')

    def artifact(self, name, sha):
        directory = self.root.parent / name
        directory.mkdir()
        (directory / 'revision.txt').write_bytes((sha + '\n').encode())
        (directory / 'python-coverage.xml').write_text(
            '<coverage><class filename="file name.py"><line number="1" hits="1"/>'
            '<line number="2" hits="1"/><line number="3" hits="0"/>'
            '</class></coverage>', encoding='utf-8',
        )
        (directory / 'node-lcov.info').write_text(
            'SF:/runner/source/node.mjs\nDA:1,0\nend_of_record\n', encoding='utf-8',
        )
        return directory

    def run_report(self):
        return subprocess.run(
            [*python_command(SCRIPT, '-B'), self.base, self.head, str(self.base_art),
             str(self.head_art), '--root', str(self.root), '--reported-root', '/runner/source'],
            capture_output=True, encoding='utf-8', timeout=30,
        )

    def test_diff_distinguishes_hit_missed_and_unmeasured(self):
        result = self.run_report()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['head_totals'], {'hit': 1, 'missed': 2, 'unmeasured': 1})
        files = {file['path']: file for file in report['files']}
        self.assertEqual(files['file name.py']['base_changed']['hit'], [1])
        self.assertEqual(files['file name.py']['head_changed']['missed'], [3])
        self.assertEqual(files['node.mjs']['head_changed']['missed'], [1])
        self.assertEqual(files['not measured.sh']['head_changed']['unmeasured'], [1])
        self.assertIn('descriptive-only', report['comparison'])

    def test_wrong_base_artifact_rejects_even_when_head_matches(self):
        (self.base_art / 'revision.txt').write_bytes((self.head + '\n').encode())
        result = self.run_report()
        self.assertEqual(result.returncode, 1)
        self.assertIn('revision.txt', result.stderr)
