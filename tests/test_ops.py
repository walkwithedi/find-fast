"""Tests of find_fast_ops: clipboard formats of copied and cut files, and pasting."""
import errno
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import find_fast_ops as ops  # noqa: E402


def touch(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


class ClipboardFormats(unittest.TestCase):
    def test_round_trip(self):
        paths = ['/tmp/a b/报告.docx', '/tmp/c%d.txt']
        data = ops.copied_files_data('cut', paths)
        self.assertTrue(data.startswith(b'cut\nfile:///tmp/a%20b/'))
        self.assertEqual(ops.parse_copied_files(data), ('cut', paths))
        self.assertEqual(ops.parse_uri_list(ops.uri_list_data(paths)), paths)
        self.assertTrue(ops.uri_list_data(paths).endswith(b'\r\n'))

    def test_other_content(self):
        self.assertEqual(ops.parse_copied_files(b'hello\nfile:///x'), (None, []))
        self.assertEqual(ops.parse_copied_files(b'copy\n'), (None, []))
        self.assertEqual(ops.parse_uri_list('# comment\r\nfile://localhost/a\r\nhttp://example.com/b\r\n'), ['/a'])
        self.assertIsNone(ops.uri_path('file://otherhost/a'))


class Paste(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='ff-ops-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = os.path.join(self.tmp, 'src')
        self.dst = os.path.join(self.tmp, 'dst')
        touch(os.path.join(self.src, 'a.txt'), b'A')
        touch(os.path.join(self.src, 'dir', 'inner.txt'), b'I')
        touch(os.path.join(self.dst, 'a.txt'), b'old')
        os.symlink('a.txt', os.path.join(self.src, 'link'))

    def p(self, *parts):
        return os.path.join(self.tmp, *parts)

    def test_names_and_inside(self):
        self.assertEqual(ops.numbered_name('a.txt', 2), 'a (2).txt')
        self.assertEqual(ops.numbered_name('v1.0', 3, is_dir=True), 'v1.0 (3)')
        self.assertEqual(ops.numbered_name('.bashrc', 2), '.bashrc (2)')
        self.assertTrue(ops.inside('/a/b', '/a/b'))
        self.assertTrue(ops.inside('/a/b', '/a/b/c'))
        self.assertFalse(ops.inside('/a/b', '/a/bc'))
        self.assertEqual(ops.free_name(self.dst, 'a.txt'), 'a (2).txt')

    def test_plan(self):
        plan = ops.plan_paste([self.p('src', 'a.txt'), self.p('src', 'dir'), self.p('src', 'gone')], self.dst, 'cut')
        self.assertEqual(plan['clash'], [self.p('src', 'a.txt')])
        self.assertEqual(plan['items'], [self.p('src', 'dir')])
        self.assertEqual(plan['gone'], [self.p('src', 'gone')])
        plan = ops.plan_paste([self.p('src', 'dir')], self.p('src', 'dir', 'deeper'), 'copy')
        self.assertEqual(plan['refused'], [self.p('src', 'dir')])
        plan = ops.plan_paste([self.p('src', 'a.txt')], self.src, 'cut')
        self.assertEqual(plan['same'], [self.p('src', 'a.txt')])

    def test_move_with_numbering(self):
        res = ops.paste([self.p('src', 'a.txt'), self.p('src', 'dir'), self.p('src', 'link')], self.dst, 'cut')
        self.assertEqual(res['failed'], [])
        self.assertEqual([d for _, d in res['done']],
                         [self.p('dst', 'a (2).txt'), self.p('dst', 'dir'), self.p('dst', 'link')])
        with open(self.p('dst', 'a.txt'), 'rb') as f:
            self.assertEqual(f.read(), b'old')                 # nothing replaced
        self.assertTrue(os.path.islink(self.p('dst', 'link')))
        self.assertFalse(os.path.exists(self.p('src', 'dir')))
        self.assertEqual(ops.touched_folders(res['done']), [self.dst, self.src])

    def test_copy_skip_clash(self):
        res = ops.paste([self.p('src', 'a.txt'), self.p('src', 'dir')], self.dst, 'copy', clash='skip')
        self.assertEqual(res['skipped'], [self.p('src', 'a.txt')])
        self.assertTrue(os.path.exists(self.p('dst', 'dir', 'inner.txt')))
        self.assertTrue(os.path.exists(self.p('src', 'dir', 'inner.txt')))

    def test_copy_into_its_own_folder(self):
        res = ops.paste([self.p('src', 'a.txt'), self.p('src', 'a.txt')], self.src, 'copy')
        self.assertEqual([d for _, d in res['done']], [self.p('src', 'a (2).txt')])

    def test_move_across_file_systems(self):
        real = os.rename

        def cross(a, b):
            if a.startswith(self.src):
                raise OSError(errno.EXDEV, 'Invalid cross-device link')
            return real(a, b)
        with mock.patch('os.rename', cross):
            res = ops.paste([self.p('src', 'dir'), self.p('src', 'a.txt')], self.dst, 'cut')
        self.assertEqual(len(res['done']), 2)
        self.assertTrue(os.path.exists(self.p('dst', 'dir', 'inner.txt')))
        self.assertFalse(os.path.exists(self.p('src', 'dir')))
        self.assertFalse(os.path.exists(self.p('src', 'a.txt')))

    def test_cancel_removes_a_partial_copy(self):
        touch(self.p('src', 'dir', 'second.txt'))
        calls = []

        def cancel():
            calls.append(1)
            return len(calls) > 2       # stops inside the copy of the folder
        res = ops.paste([self.p('src', 'dir')], self.dst, 'copy', cancel=cancel)
        self.assertTrue(res['cancelled'])
        self.assertEqual(res['done'], [])
        self.assertFalse(os.path.exists(self.p('dst', 'dir')))
        self.assertTrue(os.path.exists(self.p('src', 'dir', 'second.txt')))

    def test_failure_keeps_the_original(self):
        with mock.patch('shutil.copy2', side_effect=OSError(errno.ENOSPC, 'No space left on device')):
            res = ops.paste([self.p('src', 'dir')], self.dst, 'copy')
        self.assertEqual(res['failed'], [(self.p('src', 'dir'), 'No space left on device')])
        self.assertFalse(os.path.exists(self.p('dst', 'dir')))


if __name__ == '__main__':
    unittest.main()
