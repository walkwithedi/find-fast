"""Tests of the selection model of the window (find_fast_gtk.Selection); no GTK needed."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import find_fast_gtk as ui  # noqa: E402


class SelectionTest(unittest.TestCase):
    def test_one_toggle_and_ranges(self):
        s = ui.Selection()
        self.assertEqual((s.count(), s.first()), (0, -1))
        s.set_one(3)
        s.toggle(5)
        s.toggle(4)
        self.assertEqual(s.ranges, [(3, 6)])          # neighbours merge into one range
        self.assertEqual(s.anchor, 4)
        s.toggle(4)
        self.assertEqual(s.ranges, [(3, 4), (5, 6)])
        self.assertIn(5, s)
        self.assertNotIn(4, s)
        self.assertEqual(list(s.rows()), [3, 5])
        s.set_one(-1)
        self.assertEqual(s.count(), 0)

    def test_shift_range_from_the_anchor(self):
        s = ui.Selection()
        s.set_one(7)
        s.set_range(s.anchor, 2)
        self.assertEqual((s.ranges, s.anchor), ([(2, 8)], 7))
        s.set_range(s.anchor, 9)
        self.assertEqual(s.ranges, [(7, 10)])

    def test_all_is_one_range(self):
        s = ui.Selection()
        s.select_all(1000000)
        self.assertEqual(s.ranges, [(0, 1000000)])
        self.assertTrue(s.is_all(1000000))
        self.assertFalse(s.is_all(999999))
        s.remove(0)
        s.remove(500)
        s.remove(999999)
        self.assertEqual(s.ranges, [(1, 500), (501, 999999)])
        self.assertEqual(s.count(), 999997)
        s.select_all(0)
        self.assertEqual(s.ranges, [])

    def test_set_rows(self):
        s = ui.Selection()
        s.set_rows([9, 1, 2, 3, 5, 3, -1])
        self.assertEqual(s.ranges, [(1, 4), (5, 6), (9, 10)])
        s.add(4)
        self.assertEqual(s.ranges, [(1, 6), (9, 10)])


if __name__ == '__main__':
    unittest.main()
