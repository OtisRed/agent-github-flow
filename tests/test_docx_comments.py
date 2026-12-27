"""Tests for skills/docx-komentarze/scripts/comments.py using synthetic DOCX files."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / 'skills' / 'docx-komentarze' / 'scripts' / 'comments.py'
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
W14 = 'http://schemas.microsoft.com/office/word/2010/wordml'
W15 = 'http://schemas.microsoft.com/office/word/2012/wordml'

TYPES = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
         '<Default Extension="xml" ContentType="application/xml"/>'
         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
         '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/></Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/></Relationships>')
DOCUMENT = (f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W}"><w:body>'
            '<w:p><w:commentRangeStart w:id="0"/><w:r><w:t>Alpha target paragraph</w:t></w:r><w:commentRangeEnd w:id="0"/>'
            '<w:r><w:commentReference w:id="0"/></w:r></w:p>'
            '<w:p><w:commentRangeStart w:id="1"/><w:r><w:t>Beta guest paragraph</w:t></w:r><w:commentRangeEnd w:id="1"/>'
            '<w:r><w:commentReference w:id="1"/></w:r></w:p>'
            '<w:p><w:r><w:t>Gamma old note</w:t></w:r></w:p>'
            '<w:p><w:bookmarkStart w:id="9" w:name="b"/><w:r><w:t>Delta bookmarked</w:t></w:r><w:bookmarkEnd w:id="9"/></w:p>'
            '</w:body></w:document>')
COMMENTS = (f'<?xml version="1.0" encoding="UTF-8"?><w:comments xmlns:w="{W}" xmlns:w14="{W14}">'
            '<w:comment w:id="0" w:author="Real Author" w:initials="RA" w:date="2026-01-01T00:00:00Z"><w:p w14:paraId="00000001"><w:r><w:t>Keep me</w:t></w:r></w:p></w:comment>'
            '<w:comment w:id="1" w:author="Guest user" w:initials="GU" w:date="2026-01-01T00:00:00Z"><w:p><w:r><w:t>Do this</w:t></w:r></w:p></w:comment>'
            '</w:comments>')
EXTENDED = (f'<w15:commentsEx xmlns:w15="{W15}">'
            '<w15:commentEx w15:paraId="00000001" w15:done="1"/></w15:commentsEx>')
EXTRA = {'customXml/item1.xml': b'<x>unrelated</x>', 'word/media/blob.bin': bytes(range(256))}


def make_docx(path):
    with ZipFile(path, 'w') as archive:
        archive.writestr('[Content_Types].xml', TYPES)
        archive.writestr('word/_rels/document.xml.rels', RELS)
        archive.writestr('word/document.xml', DOCUMENT)
        archive.writestr('word/comments.xml', COMMENTS)
        archive.writestr('word/commentsExtended.xml', EXTENDED)
        for name, data in EXTRA.items():
            archive.writestr(name, data)


def run(*args):
    return subprocess.run(
        [sys.executable, '-B', '-X', 'utf8', str(SCRIPT), *map(str, args)],
        capture_output=True, encoding='utf-8', timeout=30,
    )


class DocxCommentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / 'in.docx'
        make_docx(self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, data):
        path = self.dir / 'plan.json'
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def test_list_reports_comments_and_anchors(self):
        result = run('list', self.src)
        self.assertEqual(result.returncode, 0, result.stderr)
        listed = json.loads(result.stdout)
        self.assertEqual([c['id'] for c in listed], ['0', '1'])
        self.assertEqual(listed[0]['author'], 'Real Author')
        self.assertEqual(listed[0]['anchor'], 'Alpha target paragraph')
        self.assertEqual(listed[1]['paragraphs'], ['Do this'])
        self.assertTrue(listed[0]['resolved'])
        self.assertFalse(listed[1]['resolved'])


    def test_apply_adds_comment_preserving_body_and_unrelated_parts(self):
        out = self.dir / 'out.docx'
        plan = self.plan({'author': 'Example Editor', 'initials': 'EE', 'delete_guest_ids': ['1'],
                          'comments': [{'anchor_contains': 'Alpha target', 'paragraphs': ['PYTANIE: Why?', 'WĄTKI: Gamma old note'],
                                        'remove_paragraphs': ['Gamma old note']}]})
        before = self.src.read_bytes()
        result = run('apply', self.src, plan, '--out', out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.src.read_bytes(), before)
        with ZipFile(out) as archive:
            self.assertIsNone(archive.testzip())
            for name, data in EXTRA.items():
                self.assertEqual(archive.read(name), data)
            self.assertEqual(archive.read('[Content_Types].xml').decode(), TYPES)
        reread = run('list', out)
        self.assertEqual(reread.returncode, 0, reread.stderr)
        listed = json.loads(reread.stdout)
        self.assertEqual(len(listed), 2)
        self.assertEqual(listed[0]['paragraphs'], ['Keep me'])
        self.assertTrue(listed[0]['resolved'])
        self.assertEqual(listed[1]['author'], 'Example Editor')
        self.assertEqual(listed[1]['paragraphs'], ['PYTANIE: Why?', '', 'WĄTKI: Gamma old note'])
        self.assertEqual(listed[1]['anchor'], 'Alpha target paragraph')
        with ZipFile(out) as archive:
            text = archive.read('word/document.xml').decode()
        for kept in ('Alpha target paragraph', 'Beta guest paragraph', 'Delta bookmarked'):
            self.assertIn(kept, text)
        self.assertNotIn('Gamma old note', text)
        with ZipFile(out) as archive:
            self.assertNotIn('Do this', archive.read('word/comments.xml').decode())


if __name__ == "__main__":
    unittest.main()
