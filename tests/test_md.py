"""Tests of find_fast_md: the contents of files as one Markdown text."""
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import find_fast_md as md  # noqa: E402

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def docx(path, paragraphs):
    """A minimal Word document: [(text, style or None)]."""
    body = ''.join('<w:p>%s<w:r><w:t>%s</w:t></w:r></w:p>'
                   % ('<w:pPr><w:pStyle w:val="%s"/></w:pPr>' % st if st else '', text) for text, st in paragraphs)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml',
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/'
                   'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr('word/document.xml', '<?xml version="1.0"?><w:document xmlns:w="%s"><w:body>%s</w:body>'
                                        '</w:document>' % (W, body))


class Markdown(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='ff-md-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode('utf-8'))
        return path

    def test_demote_and_fence(self):
        self.assertEqual(md.demote('# A\ntext #1\n```\n# code\n```\n###### six\n ## B'),
                         '## A\ntext #1\n```\n# code\n```\n###### six\n ### B')
        self.assertEqual(md.fenced('a ``` b', 'py'), '````py\na ``` b\n````')

    def test_sections_text_code_and_skips(self):
        a = self.write('a.md', '# Title\n\nbody\n')
        b = self.write('b.py', 'print(1)\n')
        c = self.write('c.unknownext', '中文内容'.encode('gb18030'))
        d = self.write('d.bin', b'\0\1')
        e = self.write('e.png', b'x')
        res = md.to_markdown([a, b, c, d, e, self.tmp, os.path.join(self.tmp, 'gone.txt')], 'zh')
        text = res['text']
        self.assertEqual(res['done'], [a, b, c])
        self.assertEqual([(os.path.basename(p), why) for p, why, _ in res['skipped']],
                         [('d.bin', 'binary'), ('e.png', 'image'), (os.path.basename(self.tmp), 'folder'),
                          ('gone.txt', 'gone')])
        self.assertTrue(text.startswith('# a.md\n\n路径：%s  \n修改时间：' % a))
        self.assertIn('\n\n## Title\n\nbody', text)
        self.assertIn('```python\nprint(1)\n```', text)
        self.assertIn('```\n中文内容\n```', text)
        self.assertEqual(text.count('\n\n---\n\n'), 2)
        res = md.to_markdown([b], 'en')
        self.assertIn('\nPath: %s  \nModified: ' % b, res['text'])

    def test_big_text_is_skipped(self):
        big = self.write('big.txt', 'x')
        with mock.patch.object(md, 'TEXT_LIMIT', 0):
            res = md.to_markdown([big])
        self.assertEqual(res['skipped'], [(big, 'too_big', '0')])

    def test_word_document_through_doc2kb(self):
        path = os.path.join(self.tmp, '报告.docx')
        docx(path, [('总体情况', 'Heading1'), ('第一段文字。', None)])
        res = md.to_markdown([path], 'zh')
        self.assertEqual(res['skipped'], [])
        self.assertIn('# 报告.docx\n\n路径：', res['text'])
        self.assertIn('## 总体情况', res['text'])
        self.assertIn('第一段文字。', res['text'])
        broken = self.write('broken.docx', b'not a zip')
        res = md.to_markdown([broken])
        self.assertEqual(res['skipped'][0][1], 'failed')
        with mock.patch.object(md, 'doc2kb_core', None):
            res = md.to_markdown([path])
        self.assertEqual(res['skipped'][0][1], 'no_core')
        pdf = self.write('a.pdf', b'%PDF-1.4')
        with mock.patch('shutil.which', return_value=None):
            res = md.to_markdown([pdf])
        self.assertEqual(res['skipped'][0][1], 'pdftotext')

    def test_limit_progress_and_cancel(self):
        paths = [self.write('%d.txt' % i, 'line %d\n' % i) for i in range(4)]
        one = len(md.to_markdown(paths[:1])['text'].encode('utf-8'))
        res = md.to_markdown(paths, limit=one * 2 + len('\n\n---\n\n'))
        self.assertEqual(res['done'], paths[:2])
        self.assertEqual(res['left'], paths[2:])
        seen = []
        res = md.to_markdown(paths, progress=lambda i, n, p: seen.append((i, n)), cancel=lambda: len(seen) >= 2)
        self.assertTrue(res['cancelled'])
        self.assertEqual((seen, res['done']), ([(0, 4), (1, 4)], paths[:2]))


if __name__ == '__main__':
    unittest.main()
