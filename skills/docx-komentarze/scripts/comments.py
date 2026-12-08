#!/usr/bin/env python3
"""List comments or apply a small JSON plan to a DOCX with existing comments."""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from lxml import etree as ET

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
W14 = 'http://schemas.microsoft.com/office/word/2010/wordml'
W15 = 'http://schemas.microsoft.com/office/word/2012/wordml'
NS = {'w': W, 'w14': W14, 'w15': W15}


def tag(name):
    return f'{{{W}}}{name}'


def content(element):
    return ''.join(element.xpath('.//w:t/text()', namespaces=NS))


def read_package(path):
    with ZipFile(path) as archive:
        infos = archive.infolist()
        parts = {item.filename: archive.read(item.filename) for item in infos}
    if 'word/comments.xml' not in parts:
        parts['word/comments.xml'] = ET.tostring(ET.Element(tag('comments'), nsmap={'w': W}), encoding='UTF-8', xml_declaration=True)
        infos.append(ZipInfo('word/comments.xml'))
        rel_name = 'word/_rels/document.xml.rels'
        rel_ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
        rels = ET.fromstring(parts[rel_name])
        used = {element.get('Id') for element in rels}
        number = 1
        while f'rId{number}' in used:
            number += 1
        rel = ET.SubElement(rels, f'{{{rel_ns}}}Relationship')
        rel.set('Id', f'rId{number}')
        rel.set('Type', 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments')
        rel.set('Target', 'comments.xml')
        parts[rel_name] = ET.tostring(rels, encoding='UTF-8', xml_declaration=True)
        type_name = '[Content_Types].xml'
        type_ns = 'http://schemas.openxmlformats.org/package/2006/content-types'
        types = ET.fromstring(parts[type_name])
        override = ET.SubElement(types, f'{{{type_ns}}}Override')
        override.set('PartName', '/word/comments.xml')
        override.set('ContentType', 'application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml')
        parts[type_name] = ET.tostring(types, encoding='UTF-8', xml_declaration=True)
    return infos, parts


def comment_id(comment):
    return comment.get(tag('id'))


def find_paragraph(document, snippet):
    found = [p for p in document.xpath('./w:body/w:p', namespaces=NS) if snippet in content(p)]
    if len(found) != 1:
        raise ValueError(f'Expected one paragraph for {snippet!r}, found {len(found)}')
    return found[0]


def marker(name, cid):
    element = ET.Element(tag(name))
    element.set(tag('id'), cid)
    return element


def anchor(paragraph, cid):
    paragraph.insert(1 if paragraph.find(tag('pPr')) is not None else 0, marker('commentRangeStart', cid))
    paragraph.append(marker('commentRangeEnd', cid))
    run = ET.SubElement(paragraph, tag('r'))
    run.append(marker('commentReference', cid))


def list_comments(parts):
    document = ET.fromstring(parts['word/document.xml'])
    comments = ET.fromstring(parts['word/comments.xml'])
    extended = ET.fromstring(parts['word/commentsExtended.xml']) if 'word/commentsExtended.xml' in parts else None
    result = []
    for comment in comments:
        cid = comment_id(comment)
        starts = document.xpath('.//w:commentRangeStart[@w:id=$id]', namespaces=NS, id=cid)
        paragraphs = comment.findall(tag('p'))
        pid = paragraphs[-1].get(f'{{{W14}}}paraId') if paragraphs else None
        state = extended.xpath('./w15:commentEx[@w15:paraId=$pid]/@w15:done', namespaces=NS, pid=pid) if extended is not None and pid else []
        result.append({'id': cid, 'author': comment.get(tag('author')), 'date': comment.get(tag('date')),
                       'resolved': state == ['1'], 'paragraphs': [content(p) for p in paragraphs],
                       'anchor': content(starts[0].getparent()) if starts else None})
    return result


def remove_instruction(document, comments, extended, cid):
    found = comments.xpath('./w:comment[@w:id=$id]', namespaces=NS, id=cid)
    if len(found) != 1 or found[0].get(tag('author'), '').lower() != 'guest user':
        raise ValueError(f'{cid} is not a unique Guest user comment')
    comment = found[0]
    paragraphs = comment.findall(tag('p'))
    pid = paragraphs[-1].get(f'{{{W14}}}paraId') if paragraphs else None
    if extended is not None and pid:
        if extended.xpath('./w15:commentEx[@w15:paraIdParent=$pid]', namespaces=NS, pid=pid):
            raise ValueError('Cannot remove an instruction with replies')
        for item in extended.xpath('./w15:commentEx[@w15:paraId=$pid]', namespaces=NS, pid=pid):
            extended.remove(item)
    for node in document.xpath('.//w:commentRangeStart[@w:id=$id] | .//w:commentRangeEnd[@w:id=$id] | .//w:commentReference[@w:id=$id]', namespaces=NS, id=cid):
        parent = node.getparent()
        parent.remove(node)
        if parent.tag == tag('r') and len(parent) == 0:
            parent.getparent().remove(parent)
    comments.remove(comment)


def apply_plan(parts, plan):
    actions = plan['comments']
    author = plan.get('author')
    initials = plan.get('initials')
    if actions and any(not isinstance(value, str) or not value.strip() for value in (author, initials)):
        raise ValueError('New comments require author and initials in the plan')
    document = ET.fromstring(parts['word/document.xml'])
    comments = ET.fromstring(parts['word/comments.xml'])
    extended = ET.fromstring(parts['word/commentsExtended.xml']) if 'word/commentsExtended.xml' in parts else None
    body = document.find(tag('body'))
    expected = [content(p) for p in body.findall(tag('p'))]
    for cid in plan.get('delete_guest_ids', []):
        remove_instruction(document, comments, extended, str(cid))
    used_para_ids = set(comments.xpath('//@w14:paraId', namespaces=NS))
    next_para = 0x60000000
    next_id = max((int(comment_id(c)) for c in comments), default=-1) + 1
    for action in actions:
        target = find_paragraph(document, action['anchor_contains'])
        lines = action['paragraphs']
        if not lines or any(not re.match(r'^[A-ZĄĆĘŁŃÓŚŹŻ0-9][A-ZĄĆĘŁŃÓŚŹŻ0-9 /—-]*:\s+\S', line) for line in lines):
            raise ValueError('Each comment paragraph must have a capitalized TITLE: text')
        removed = []
        for snippet in action.get('remove_paragraphs', []):
            p = find_paragraph(document, snippet)
            if p is target or p.xpath('.//w:commentRangeStart | .//w:commentRangeEnd | .//w:commentReference | .//w:bookmarkStart | .//w:bookmarkEnd', namespaces=NS):
                raise ValueError('Cannot remove target or paragraph with another comment or bookmark')
            removed.append(p)
        if len(set(map(id, removed))) != len(removed):
            raise ValueError('Same paragraph selected twice')
        cid = str(next_id)
        next_id += 1
        comment = ET.SubElement(comments, tag('comment'))
        for key, value in [('id', cid), ('author', author), ('initials', initials),
                           ('date', datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))]:
            comment.set(tag(key), value)
        for index, line in enumerate(lines):
            if index:
                blank = ET.SubElement(comment, tag('p'))
                while f'{next_para:08X}' in used_para_ids:
                    next_para += 1
                blank_id = f'{next_para:08X}'
                next_para += 1
                used_para_ids.add(blank_id)
                blank.set(f'{{{W14}}}paraId', blank_id)
            p = ET.SubElement(comment, tag('p'))
            while f'{next_para:08X}' in used_para_ids:
                next_para += 1
            pid = f'{next_para:08X}'
            next_para += 1
            used_para_ids.add(pid)
            p.set(f'{{{W14}}}paraId', pid)
            run = ET.SubElement(p, tag('r'))
            ET.SubElement(run, tag('t')).text = line
        if extended is not None:
            ex = ET.SubElement(extended, f'{{{W15}}}commentEx')
            ex.set(f'{{{W15}}}paraId', pid)
            ex.set(f'{{{W15}}}done', '0')
        anchor(target, cid)
        for p in removed:
            expected.remove(content(p))
            body.remove(p)
    if [content(p) for p in body.findall(tag('p'))] != expected:
        raise ValueError('Unexpected document text change')
    for comment in comments:
        cid = comment_id(comment)
        for kind in ('commentRangeStart', 'commentRangeEnd', 'commentReference'):
            if len(document.xpath('.//w:' + kind + '[@w:id=$id]', namespaces=NS, id=cid)) != 1:
                raise ValueError(f'Invalid comment anchor {cid} {kind}')
    for name, root in [('word/document.xml', document), ('word/comments.xml', comments)]:
        parts[name] = ET.tostring(root, encoding='UTF-8', xml_declaration=True, standalone=True)
    if extended is not None:
        parts['word/commentsExtended.xml'] = ET.tostring(extended, encoding='UTF-8', xml_declaration=True, standalone=True)


def main():
    parser = argparse.ArgumentParser(description='Read comments or apply a JSON plan. Example: {"author": "Example Editor", "initials": "EE", "delete_guest_ids": ["15"], "comments": [{"anchor_contains": "unique target", "paragraphs": ["PYTANIE: Text", "WĄTKI: Text"], "remove_paragraphs": ["unique old note"]}]}')
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('list')
    listing.add_argument('docx', type=Path)
    apply = commands.add_parser('apply')
    apply.add_argument('docx', type=Path)
    apply.add_argument('plan', type=Path)
    apply.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    source_hash = hashlib.sha256(args.docx.read_bytes()).hexdigest()
    infos, parts = read_package(args.docx)
    if hashlib.sha256(args.docx.read_bytes()).hexdigest() != source_hash:
        raise ValueError('Source changed while it was being read')
    if args.command == 'list':
        print(json.dumps(list_comments(parts), ensure_ascii=False, indent=2))
        return
    if args.docx.resolve() == args.out.resolve() or args.out.exists():
        raise ValueError('Output must be a new path different from the source')
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    apply_plan(parts, plan)
    if hashlib.sha256(args.docx.read_bytes()).hexdigest() != source_hash:
        raise ValueError('Source changed while processing the plan')
    with ZipFile(args.out, 'x') as archive:
        for item in infos:
            archive.writestr(item, parts[item.filename])
    with ZipFile(args.out) as archive:
        if archive.testzip() is not None:
            raise ValueError('Output ZIP validation failed')
    print(json.dumps({'source_sha256': source_hash, 'output': str(args.out), 'comments': len(plan['comments'])}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
