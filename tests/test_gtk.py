"""Tests of the GTK window. They need python3-gi with GTK 3 and a display (xvfb-run in CI) and
are skipped otherwise."""
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import find_fast_core as core  # noqa: E402
import find_fast_gtk as ui  # noqa: E402
from test_core import make_tree, touch  # noqa: E402

HAVE_GTK = bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')) and ui.available()


def pump(seconds=0.0, until=None):
    """Run the GTK main loop for a while, or until until() is true (at most 10 s)."""
    Gtk = ui.Gtk
    end = time.monotonic() + (seconds if until is None else 10)
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until is None


def json_load(path):
    import json
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def key(keyval, state=0):
    return types.SimpleNamespace(keyval=keyval, state=state)


@unittest.skipUnless(HAVE_GTK, 'needs python3-gi, GTK 3 and a display')
class GtkTest(unittest.TestCase):
    apps = 0

    def setUp(self):
        Gio = ui.Gio
        self.tmp = tempfile.mkdtemp(prefix='ff-gtk-')
        self.root = os.path.join(self.tmp, 'root')
        make_tree(self.root)
        config = core.Config(os.path.join(self.tmp, 'config.json'), {'roots': [self.root]})
        self.index = core.Index(config, os.path.join(self.tmp, 'index.bin'), mounts={})
        GtkTest.apps += 1     # every test registers its own id: a session bus refuses a second export
        self.app = ui.Gtk.Application(application_id='io.github.walkwithedi.findfast.test%d.n%d' % (os.getpid(),
                                                                                                GtkTest.apps),
                                      flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.quit_called = False

    def tearDown(self):
        w = getattr(self, 'w', None)
        if w is not None:
            w.stop.set()
            w.index.close()
            w.win.destroy()
        pump(0.05)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def window(self, lang='en', start=True):
        self.w = ui.Window(self.app, self.index, lang)
        self.w.quit = lambda: setattr(self, 'quit_called', True)
        if start:
            self.w.start()
            self.assertTrue(pump(until=lambda: self.index.state == 'ready' and self.w.result is not None
                                 and not self.w.worker.is_alive()))
            pump(0.1)
        return self.w

    def type(self, text):
        before = self.w.searches
        if self.w.entry.get_text() == text:
            self.w.run_search()
        else:
            self.w.entry.set_text(text)
        self.assertTrue(pump(until=lambda: self.w.searches > before and self.w.query == text))
        pump(0.02)

    def names(self):
        return [r[1] for r in self.w.store]

    def test_title_rows_menu_and_language(self):
        w = self.window('zh', start=False)
        self.assertEqual(w.win.get_title(), '秒搜文件')
        self.assertFalse(w.tree.get_headers_visible())
        self.assertEqual(len(w.tree.get_columns()), 2)          # icon with name over folder; size over time
        self.assertEqual([l for l in (i.get_label() for i in w.menu.get_children()) if l],
                         ['打开', '定位', '复制路径', '复制文件', '剪切', '复制 Markdown', '保存 Markdown……', '粘贴',
                          '全选', '取消选择', '移到回收站', '排除所在文件夹', '跳到最新版', '重新扫描'])
        self.assertEqual(sum(isinstance(i, ui.Gtk.SeparatorMenuItem) for i in w.menu.get_children()), 4)
        self.assertEqual([b.get_property('text') for b in w.sort_items], core.sort_labels('zh'))
        w2 = ui.Window(self.app, self.index, 'en')
        self.assertEqual(w2.win.get_title(), 'find-fast')
        w2.win.destroy()

    def test_row_markup(self):
        q = core.parse_query('report')
        main = ui.row_markup('a & Report.pdf', '…/docs', q, 'Newest', ui.MARKS['dark'])
        ok, _attrs, text, _ = ui.Pango.parse_markup(main, -1, '\0')
        self.assertTrue(ok)
        self.assertEqual(text, 'a & Report.pdf  Newest\n…/docs')
        self.assertIn('<span background="#3a3320" foreground="#ffd98a">Report</span>', main)
        self.assertTrue(ui.Pango.parse_markup(ui.meta_markup('1 KB', '<3'), -1, '\0')[0])

    def test_strings_have_same_keys(self):
        self.assertEqual(set(ui.UI['zh']), set(ui.UI['en']))

    def test_search_sort_and_status(self):
        w = self.window()
        self.type('report')
        self.assertEqual(self.names(), ['Report 2024.pdf', 'report-draft.docx', 'report-2019.pdf'])
        self.assertTrue(w.status.get_text().startswith('3 results · '))
        self.assertIn('<span background=', w.store[0][ui.COL_MAIN])
        self.assertEqual(w.sort_label.get_text(), 'Newest first')
        w.sort_items[2].clicked()                       # name A-Z
        pump(0.05)
        self.assertEqual(self.names(), ['Report 2024.pdf', 'report-2019.pdf', 'report-draft.docx'])
        self.assertEqual(w.sort_label.get_text(), 'Name A→Z')
        self.assertTrue(w.sort_items[2].get_property('active'))
        w.set_sort('name', True)
        self.assertEqual(self.names(), ['report-draft.docx', 'report-2019.pdf', 'Report 2024.pdf'])
        # a bad pattern is explained under the box; the list stays
        self.type('regex:(')
        self.assertTrue(w.qerror_box.get_reveal_child())
        self.assertIn('Invalid regular expression', w.qerror.get_text())
        self.assertEqual(len(w.store), 3)
        self.type('report')
        self.assertFalse(w.qerror_box.get_reveal_child())
        self.assertIn('v' + core.VERSION, w.state.get_text())

    def test_filters_and_details(self):
        w = self.window()
        w.win.resize(1200, 700)
        self.type('report')
        self.assertTrue(w.filterbar.get_visible())
        self.assertEqual(w.facets['all'], 3)
        self.assertEqual(w.chip_buttons['doc'].count_label.get_text(), '3')
        self.assertFalse(w.chip_buttons['image'].get_sensitive())
        self.assertFalse(w.chip_buttons['other'].get_visible())
        self.assertEqual(w.cur, 0)                         # the first row is selected and shown in the details
        self.assertTrue(pump(until=lambda: w.preview.get_visible()))
        self.assertEqual(w.pv_name.get_text(), 'Report 2024.pdf')
        self.assertEqual(w.pv_path.get_text(), os.path.join(self.root, 'docs', 'Report 2024.pdf'))
        self.assertEqual(w.pv_values['pv_hit'].get_text(), 'Name')
        self.assertEqual(w.pv_values['pv_type'].get_text(), 'PDF file')
        self.type('report-2019 old')
        self.assertEqual(w.pv_values['pv_hit'].get_text(), 'Name and path')
        self.type('report')
        w.chip_buttons['doc'].set_active(True)
        self.assertEqual(w.type, 'doc')
        self.assertEqual(w.count(), 3)
        self.assertTrue(w.chip_buttons['doc'].get_active())
        w.chip_buttons['doc'].set_active(False)
        self.assertEqual(w.type, 'all')
        w.set_filter(type_='image')                        # nothing of the type: says so, offers a way out
        self.assertEqual(w.count(), 0)
        self.assertTrue(w.empty.get_visible())
        self.assertIn('Type filter is on', w.empty_text.get_text())
        w.set_filter(type_='all')
        w.set_filter(scope=os.path.join(self.root, 'docs', 'old'))
        self.assertEqual(self.names(), ['report-2019.pdf'])
        self.assertTrue(w.scope_buttons[0].get_visible() and w.scope_buttons[0].get_active())
        w.scope_buttons[0].set_active(False)
        self.assertEqual(w.count(), 3)
        # narrow window: no details panel
        w.win.resize(800, 600)
        self.assertTrue(pump(until=lambda: not w.preview.get_visible()))
        # without a row the details show the index
        self.type('nothing-like-this')
        w.win.resize(1200, 700)
        self.assertTrue(pump(until=lambda: w.preview.get_visible()))
        self.assertTrue(w.pv_index.get_visible())
        self.assertEqual(w.pv_index_values['pv_index_entries'].get_text(), '11')

    def test_keys_panel(self):
        w = self.window()
        Gdk = ui.Gdk
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_question)))
        self.assertIsNotNone(w.keys_dialog)
        q, b = next(x for x in w.syntax_buttons if x[0] == 'ext:pdf;docx')
        b.clicked()
        pump(0.1)
        self.assertIsNone(w.keys_dialog)
        self.assertEqual(w.entry.get_text(), 'ext:pdf;docx')
        self.assertTrue(pump(until=lambda: w.query == 'ext:pdf;docx'))
        self.assertFalse(w.on_entry_key(w.entry, key(Gdk.KEY_question)))   # with text: a question mark

    def test_keyboard(self):
        w = self.window()
        self.type('report')
        Gdk = ui.Gdk
        self.assertEqual(w.cur, 0)
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_Down)))     # moves the selection, typing goes on
        self.assertEqual(w.cur, 1)
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_Up)))
        self.assertEqual(w.cur, 0)
        w.on_tree_key(w.tree, key(Gdk.KEY_Down))
        self.assertEqual(w.cur, 1)
        w.on_tree_key(w.tree, key(Gdk.KEY_End))
        self.assertEqual(w.cur, 2)
        w.on_tree_key(w.tree, key(Gdk.KEY_Home))
        self.assertEqual(w.cur, 0)
        w.on_tree_key(w.tree, key(Gdk.KEY_Up))
        self.assertTrue(w.entry.has_focus())
        opened = []
        w.open_uri = opened.append
        w.cur = 1
        w.on_tree_key(w.tree, key(Gdk.KEY_Return))
        self.assertEqual(opened, [ui.file_uri(os.path.join(self.root, 'docs', 'report-draft.docx'))])
        w.show_in_file_manager = lambda p: False
        w.on_tree_key(w.tree, key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK))
        self.assertEqual(opened[-1], ui.file_uri(os.path.join(self.root, 'docs')))
        self.assertTrue(w.status.get_text().startswith('Opened the containing folder'))
        target = os.path.join(self.root, 'docs', 'report-draft.docx')
        w.on_tree_key(w.tree, key(Gdk.KEY_C, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK))
        pump(0.05)
        clip = ui.Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
        self.assertEqual(clip, target)
        self.assertTrue(w.status.get_text().startswith('Path copied'))
        w.on_tree_key(w.tree, key(Gdk.KEY_c, Gdk.ModifierType.CONTROL_MASK))
        pump(0.05)
        self.assertEqual(self.clipboard('x-special/gnome-copied-files'), b'copy\n' + ui.file_uri(target).encode())
        self.assertEqual(self.clipboard('text/uri-list'), ui.file_uri(target).encode() + b'\r\n')
        self.assertEqual(ui.Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text(), target)
        self.assertTrue(w.status.get_text().startswith('File copied'))
        w.on_entry_key(w.entry, key(Gdk.KEY_Escape))
        self.assertEqual(w.entry.get_text(), '')
        self.assertFalse(self.quit_called)
        w.on_entry_key(w.entry, key(Gdk.KEY_Escape))
        self.assertTrue(pump(until=lambda: self.quit_called))

    def test_enter_right_after_typing_opens_the_new_result(self):
        w = self.window()
        self.type('notes')
        opened = []
        w.open_uri = opened.append
        w.entry.set_text('report-2019')          # Enter before the search box's own delay has run
        w.entry.emit('activate')
        self.assertEqual(opened, [ui.file_uri(os.path.join(self.root, 'docs', 'old', 'report-2019.pdf'))])
        searches = w.searches
        pump(0.4)                                # the delayed search does not run it again
        self.assertEqual(w.searches, searches)
        self.assertEqual(w.cur, 0)

    def test_list_keys_work_in_the_search_box(self):
        w = self.window()
        Gdk = ui.Gdk
        self.type('notes')
        located = []
        w.show_in_file_manager = lambda p: located.append(p) or True
        w.entry.set_text('report-2019')
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)))
        self.assertEqual(located, [os.path.join(self.root, 'docs', 'old', 'report-2019.pdf')])
        w.entry.select_region(0, 0)
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_C, Gdk.ModifierType.CONTROL_MASK
                                                    | Gdk.ModifierType.SHIFT_MASK)))
        pump(0.05)
        self.assertEqual(ui.Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text(),
                         os.path.join(self.root, 'docs', 'old', 'report-2019.pdf'))
        w.entry.select_region(0, 3)               # selected text: Ctrl+C is the box's own copy
        self.assertFalse(w.on_entry_key(w.entry, key(Gdk.KEY_c, Gdk.ModifierType.CONTROL_MASK)))

    def test_escape_hides_when_a_global_shortcut_is_set(self):
        w = self.window()
        Gdk = ui.Gdk
        w.apply_keys(dict(w.keys, toggle='<Primary><Alt>space'))
        w.entry.set_text('report')
        w.on_entry_key(w.entry, key(Gdk.KEY_Escape))
        self.assertEqual(w.entry.get_text(), '')
        self.assertTrue(w.win.get_visible())
        w.on_entry_key(w.entry, key(Gdk.KEY_Escape))
        pump(0.2)
        self.assertFalse(w.win.get_visible())
        self.assertFalse(self.quit_called)
        self.assertFalse(w.stop.is_set())         # the index keeps updating while hidden

    def test_rescan_says_whether_it_started(self):
        w = self.window()
        started = []
        w.start_refresh = lambda: started.append(1)
        w.rescan()
        self.assertEqual(started, [1])
        self.assertEqual(w.message[0], 'Rescan started')
        self.assertEqual(w.hint.get_text(), 'Rescan started')     # folded: shown in the search box
        busy = threading.Event()
        w.worker = threading.Thread(target=busy.wait, daemon=True)
        w.worker.start()
        w.rescan()
        self.assertEqual(w.message[0], 'A scan is running; try again later')
        busy.set()
        w.worker.join()

    def test_menu_key_opens_the_menu_at_the_row(self):
        w = self.window()
        self.type('report')
        w.cur = 1
        w.fill()
        pump(0.1)
        w.popup_menu(None)
        pump(0.1)
        self.assertTrue(w.menu.get_visible())
        w.menu.popdown()

    def test_tooltip_is_full_path(self):
        w = self.window()
        long_dir = os.path.join(self.root, 'deep', 'a folder & <more> ' + 'x' * 120)
        touch(os.path.join(long_dir, 'long name & <tag> ' + 'y' * 150 + '.txt'))
        self.index.refresh()
        w.win.resize(500, 300)
        self.type('')
        pump(0.2)
        self.assertTrue(w.tree.get_has_tooltip())
        for j, row in enumerate(w.store):
            full = w.result.path(w.top + j)
            ok, _attrs, text, _accel = ui.Pango.parse_markup(row[ui.COL_TIP], -1, '\0')
            self.assertTrue(ok)
            self.assertEqual(text.split('\n')[0], full)
            self.assertTrue(ui.Pango.parse_markup(row[ui.COL_MAIN], -1, '\0')[0])
        self.assertIn(os.path.join(long_dir, 'long name & <tag> ' + 'y' * 150 + '.txt'),
                      [ui.Pango.parse_markup(r[ui.COL_TIP], -1, '\0')[2].split('\n')[0] for r in w.store])
        if len(w.result) > w.rows:
            w.adj.set_value(1)
            pump(0.05)
            tip = ui.Pango.parse_markup(w.store[0][ui.COL_TIP], -1, '\0')[2]
            self.assertEqual(tip.split('\n')[0], w.result.path(1))

    def wait_ready(self):
        self.assertTrue(pump(until=lambda: self.index.state == 'ready' and not self.w.worker.is_alive()
                             and getattr(self.w, 'pending_scope', None) is None))
        pump(0.1)

    def test_settings_dialog_edits_and_saves(self):
        w = self.window()
        Gdk = ui.Gdk
        # Ctrl+, and the gear button both open the same dialog
        self.assertTrue(self.accel(Gdk.KEY_comma, Gdk.ModifierType.CONTROL_MASK))
        s = w.settings
        self.assertIsNotNone(s)
        w.gear.clicked()
        self.assertIs(w.settings, s)
        other = os.path.join(self.tmp, 'other')
        touch(os.path.join(other, 'from-other-root.txt'))
        s.choose_folder = lambda: other
        s.pick_into('roots')
        s.choose_folder = lambda: os.path.join(self.root, 'docs')
        s.pick_into('exclude')
        s.rule.set_text('*.jpg')
        s.add_rule()
        s.rule.set_text('*.jpg')
        s.add_rule()
        self.assertEqual(s.roots, [self.root, other])
        self.assertEqual(s.exclude.count('*.jpg'), 1)
        self.assertIn(os.path.join(self.root, 'docs'), s.exclude)
        self.assertEqual(len(s.roots_box.get_children()), 2)
        self.assertEqual(s.save(), 'saved')
        self.wait_ready()
        saved = core.Config(os.path.join(self.tmp, 'config.json'))
        self.assertEqual(saved.roots, [self.root, other])
        self.assertIn('*.jpg', saved.exclude)
        self.type('from-other-root')
        self.assertEqual(self.names(), ['from-other-root.txt'])
        self.type('report')
        self.assertEqual(self.names(), [])
        self.type('jpg')
        self.assertEqual(self.names(), [])
        self.assertIsNone(w.settings)

    def test_settings_problems_and_save_anyway(self):
        w = self.window()
        s = w.open_settings()
        while s.roots:
            s.remove('roots', 0)
        self.assertEqual(s.save(), 'blocked')
        self.assertTrue(s.problems.get_visible())
        self.assertFalse(s.anyway.get_visible())
        self.assertTrue(s.problems.get_text().startswith('Save failed'))
        self.assertIs(s.problems.get_parent(), s.dialog.get_content_area())    # outside the scrolled part
        missing = os.path.join(self.tmp, 'not-there')
        s.add('roots', self.root)
        s.add('roots', missing)
        s.add('exclude', '/opt-not-under-root')
        self.assertEqual(s.save(), 'warn')
        self.assertTrue(s.anyway.get_visible())
        text = s.problems.get_text()
        self.assertIn(missing, text)
        self.assertIn('/opt-not-under-root', text)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'config.json')))
        self.assertEqual(s.save(force=True), 'saved')
        self.wait_ready()
        self.assertIn(missing, core.Config(os.path.join(self.tmp, 'config.json')).roots)
        s = w.open_settings()
        s.restore_defaults()
        self.assertEqual(s.roots, core.DEFAULT_ROOTS)
        self.assertFalse(s.hidden.get_active())
        s.dialog.response(ui.Gtk.ResponseType.CANCEL)
        pump(0.05)
        self.assertIsNone(w.settings)

    def test_data_disks_setting(self):
        disk = os.path.join(self.tmp, 'disk')
        os.makedirs(os.path.join(disk, 'archive'))
        with open(os.path.join(disk, 'archive', 'disk-report.pdf'), 'wb') as f:
            f.write(b'x')
        self.index._disks = ([disk], [])
        w = self.window()
        self.wait_ready()
        self.type('disk-report')
        self.assertTrue(pump(until=lambda: w.count() == 1))
        s = w.open_settings()
        self.assertTrue(s.auto_mounts.get_active())
        self.assertIn(disk, s.disks_label.get_text())
        self.assertFalse(s.dirty())
        s.auto_mounts.set_active(False)
        self.assertTrue(s.dirty())
        self.assertEqual(s.save(), 'saved')
        self.wait_ready()
        self.assertFalse(core.Config(os.path.join(self.tmp, 'config.json')).auto_mounts)
        self.assertEqual(self.index.roots(), [self.root])
        self.type('disk-report ')
        self.assertTrue(pump(until=lambda: w.count() == 0))
        s = w.open_settings()
        s.restore_defaults()
        self.assertTrue(s.auto_mounts.get_active())
        s.dialog.destroy()
        self.index._disks = ([], [])
        s = w.open_settings()
        self.assertEqual(s.disks_label.get_text(), ui.t('en', 'set_no_disks'))
        s.dialog.destroy()

    def test_unsaved_settings_are_asked_about_before_an_upgrade(self):
        w = self.window()
        s = w.open_settings()
        chosen, asked = [], []
        s.choose_upgrade = lambda how: chosen.append(how)
        w.confirm = lambda text, detail, ok, cb: (asked.append((text, ok)), cb(False))
        s.upgrade('zip')
        self.assertEqual((chosen, asked), (['zip'], []))          # nothing changed: no question
        s.hidden.set_active(not s.hidden.get_active())
        s.upgrade('zip')
        self.assertEqual(asked, [('Settings have unsaved changes', 'Continue anyway')])
        self.assertEqual(chosen, ['zip'])                          # cancelled
        w.confirm = lambda text, detail, ok, cb: cb(True)
        s.upgrade('dir')
        self.assertEqual(chosen, ['zip', 'dir'])
        s.dialog.destroy()

    def test_long_confirmation_scrolls(self):
        w = self.window()
        w.confirm('Title', '\n'.join('line %d' % i for i in range(40)), 'OK', lambda ok: None)
        pump(0.1)
        sw = w.confirm_scroll
        self.assertLessEqual(sw.get_allocated_height(), ui.CONFIRM_HEIGHT + 2)
        sw.get_toplevel().destroy()

    def test_menu_groups_and_unavailable_exclude(self):
        w = self.window()
        self.type('b.txt')
        w.popup_menu(None)
        self.assertTrue(w.exclude_item.get_visible())
        self.assertFalse(w.exclude_item.get_sensitive())     # its folder is the indexed folder itself
        self.assertIsNotNone(w.exclude_item.get_tooltip_text())
        w.menu.popdown()

    def test_short_search_hint_beside_the_state_text(self):
        w = self.window()
        w.win.resize(260, 1)
        self.assertTrue(pump(until=lambda: w.entry.get_placeholder_text() == 'Search...'))
        self.assertIn('syntax', w.entry.get_tooltip_text())
        w.win.resize(1200, 1)
        self.assertTrue(pump(until=lambda: 'syntax' in w.entry.get_placeholder_text()))

    def test_context_menu_exclude(self):
        w = self.window()
        asked = []
        details = []
        w.confirm = lambda text, detail, ok, cb: (asked.append(text), details.append(detail), cb(True))
        self.type('report-2019')
        w.cur = 0
        w.popup_menu(None)
        self.assertTrue(w.exclude_item.get_visible())
        self.assertEqual(w.exclude_item.get_label(), 'Exclude the containing folder')
        w.menu.popdown()
        w.exclude_current()
        self.assertEqual(asked, ['Exclude %s?' % os.path.join(self.root, 'docs', 'old')])
        self.assertTrue(details[0].startswith('The folder and the 2 entries in it are removed'))
        self.wait_ready()
        self.assertIn(os.path.join(self.root, 'docs', 'old'),
                      [os.path.expanduser(e) for e in core.Config(os.path.join(self.tmp, 'config.json')).exclude])
        self.type('report-2019')
        self.assertEqual(self.names(), [])
        self.type('pics')
        w.cur = 0
        w.popup_menu(None)
        self.assertEqual(w.exclude_item.get_label(), 'Exclude this folder')
        w.menu.popdown()
        self.type('b.txt')
        w.cur = 0
        w.popup_menu(None)
        self.assertFalse(w.exclude_item.get_sensitive())   # its folder is the indexed folder itself
        w.menu.popdown()

    def accel(self, keyval, mods=0):
        """Press a window accelerator."""
        return ui.Gtk.accel_groups_activate(self.w.win, keyval, ui.Gdk.ModifierType(mods))

    def test_similar_versions(self):
        d = os.path.join(self.root, 'v')
        touch(os.path.join(d, '示例方案.docx'), b'', 1700001000)
        touch(os.path.join(d, 'a', '示例方案_v2.docx'), b'', 1700003000)
        touch(os.path.join(d, 'b', '示例方案-终稿.docx'), b'', 1700002000)
        touch(os.path.join(d, '示例方案.pdf'), b'', 1700005000)
        w = self.window()
        self.type('示例方案')
        tags = {r[1]: r[ui.COL_TAG] for r in w.store}
        self.assertEqual(tags, {'示例方案.pdf': '', '示例方案_v2.docx': 'Newest',
                                '示例方案-终稿.docx': 'Newer exists', '示例方案.docx': 'Newer exists'})
        k = self.names().index('示例方案.docx')
        tip = ui.Pango.parse_markup(w.store[k][ui.COL_TIP], -1, '\0')[2].split('\n')
        self.assertEqual(tip[0], os.path.join(d, '示例方案.docx'))
        self.assertEqual(tip[2], '3 similar versions; newest: ' + os.path.join(d, 'a', '示例方案_v2.docx'))
        w.set_sort('name', False)
        pump(0.05)
        self.assertEqual({r[1]: r[ui.COL_TAG] for r in w.store}, tags)
        w.set_filter(type_='doc')                    # filters keep the marks
        self.assertEqual({r[1]: r[ui.COL_TAG] for r in w.store}, tags)      # all four are documents
        w.set_filter(type_='all')
        w.cur = w.top + self.names().index('示例方案.docx')
        w.popup_menu(None)
        self.assertTrue(w.jump_item.get_visible())
        w.menu.popdown()
        w.jump_to_newest()
        self.assertEqual(w.current_path(), os.path.join(d, 'a', '示例方案_v2.docx'))
        w.popup_menu(None)
        self.assertFalse(w.jump_item.get_visible())
        w.menu.popdown()

    def test_versions_grouped_in_background(self):
        touch(os.path.join(self.root, 'v', 'plan.txt'), b'', 1700001000)
        touch(os.path.join(self.root, 'v', 'plan_v2.txt'), b'', 1700002000)
        w = self.window()
        old = ui.VERSIONS_SYNC
        ui.VERSIONS_SYNC = 1
        try:
            self.type('plan')
            self.assertTrue(pump(until=lambda: w.versions is not None))
        finally:
            ui.VERSIONS_SYNC = old
        pump(0.05)
        self.assertEqual({r[1]: r[ui.COL_TAG] for r in w.store}, {'plan_v2.txt': 'Newest', 'plan.txt': 'Newer exists'})

    def test_too_many_results_not_grouped(self):
        w = self.window()
        old = core.VERSION_GROUP_LIMIT
        core.VERSION_GROUP_LIMIT = 3
        try:
            self.type('e')
        finally:
            core.VERSION_GROUP_LIMIT = old
        self.assertTrue(w.versions.skipped)
        self.assertIn('Too many results to mark similar versions', w.status.get_text())

    def clipboard(self, target):
        Gtk, Gdk = ui.Gtk, ui.Gdk
        sd = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_contents(Gdk.Atom.intern(target, False))
        return None if sd is None else sd.get_data()

    def test_detail_buttons_and_copy_folder(self):
        w = self.window()
        self.type('pics')
        located = []
        w.show_in_file_manager = lambda p: located.append(p) or True
        self.assertEqual(w.pv_name.get_text(), 'pics')
        self.assertEqual(w.pv_values['pv_type'].get_text(), 'Folder')
        grids = [c for c in w.pv_item.get_children() if isinstance(c, ui.Gtk.Grid)]
        buttons = {b.get_label(): b for b in grids[-1].get_children()}
        buttons['Locate'].clicked()
        self.assertEqual(located, [os.path.join(self.root, 'pics')])
        buttons['Copy file'].clicked()
        pump(0.05)
        self.assertEqual(self.clipboard('text/uri-list'), ui.file_uri(os.path.join(self.root, 'pics')).encode() + b'\r\n')
        self.type('notes')
        os.remove(os.path.join(self.root, 'docs', 'notes.txt'))
        w.cur = 0
        w.copy_file()
        self.assertTrue(w.status.get_text().startswith('Copy failed: the file no longer exists'))

    def test_ui_state_saved_and_restored(self):
        w = self.window()
        state = os.path.join(self.tmp, 'ui-state.json')
        self.assertEqual(w.state_path, state)
        self.type('report')                 # the list shows, so the height counts
        w.win.resize(700, 420)
        pump(0.3)
        w.set_sort('size', True)
        w.toggle_theme()
        dark = ui.Gtk.Settings.get_default().get_property('gtk-application-prefer-dark-theme')
        w.on_delete()
        self.assertTrue(pump(until=lambda: self.quit_called))
        saved = json_load(state)
        self.assertEqual(oct(os.stat(state).st_mode & 0o777), '0o600')
        self.assertEqual((saved['width'], saved['height']), (700, 420))
        self.assertEqual((saved['sort'], saved['desc']), ('size', True))
        self.assertEqual(saved['dark'], dark)
        self.assertNotIn('columns', saved)
        w.win.destroy()
        w2 = self.w = ui.Window(self.app, self.index, 'en')
        self.assertEqual(w2.win.get_default_size(), (700, 420))
        self.assertEqual((w2.sort, w2.desc), ('size', True))
        self.assertEqual(w2.sort_label.get_text(), 'Largest first')
        w2.toggle_theme()                   # back as it was for the other tests

    def test_settings_pages_and_default_order(self):
        w = self.window()
        self.type('report')
        s = w.open_settings()
        self.assertEqual([s.stack.child_get_property(c, 'title') for c in s.stack.get_children()],
                         ['Indexed folders', 'Exclusions', 'Search', 'Upgrade'])
        self.assertEqual(s.chosen_sort(), ('mtime', True))
        s.sort_combo.set_active(2)
        self.assertEqual(s.save(), 'saved')
        self.assertEqual((w.sort, w.desc), ('name', False))
        self.assertEqual(self.names(), ['Report 2024.pdf', 'report-2019.pdf', 'report-draft.docx'])
        self.assertNotIn('sort', json_load(os.path.join(self.tmp, 'config.json')))   # interface state only

    def test_match_path_setting(self):
        w = self.window()
        self.type('old 2019')
        self.assertEqual(self.names(), ['report-2019.pdf'])
        s = w.open_settings()
        self.assertTrue(s.match_path.get_active())
        s.match_path.set_active(False)
        self.assertEqual(s.save(), 'saved')
        pump(0.05)
        self.assertEqual(self.names(), [])
        self.assertFalse(core.Config(os.path.join(self.tmp, 'config.json')).match_path())
        self.assertEqual(self.index.state, 'ready')            # no rescan for this setting
        s = w.open_settings()
        self.assertFalse(s.match_path.get_active())
        s.sort_combo.set_active(4)
        s.restore_defaults()
        self.assertTrue(s.match_path.get_active())
        self.assertEqual(s.chosen_sort(), core.SORT_CHOICES[0])
        self.assertEqual(s.keys['toggle'], ui.DEFAULT_TOGGLE)
        s.dialog.destroy()

    def test_notice_shown_after_loading(self):
        self.w = ui.Window(self.app, self.index, 'en', notice=('Shortcut note.', 'warn'))
        self.w.quit = lambda: setattr(self, 'quit_called', True)
        self.w.start()
        w = self.w
        self.assertTrue(pump(until=lambda: self.index.state == 'ready' and not w.worker.is_alive()))
        pump(0.2)
        # kept over the searches that follow loading, until the user types
        self.assertEqual(w.hint.get_text(), 'Shortcut note.')
        self.assertIsNone(w.notice)
        self.type('report')
        self.assertTrue(w.status.get_text().startswith('3 results'))

    def test_bad_ui_state_uses_defaults(self):
        state = os.path.join(self.tmp, 'ui-state.json')
        with open(state, 'w') as f:
            f.write('{not json')
        self.assertEqual(ui.load_ui_state(state), {})
        with open(state, 'w') as f:
            f.write('[]')
        self.assertEqual(ui.load_ui_state(state), {})
        import json
        with open(state, 'w') as f:
            json.dump({'width': 'wide', 'height': 500, 'sort': 'colour', 'desc': 1, 'maximized': False,
                       'columns': {'name': 3, 'path': -5, 'bogus': 50}, 'x': 10, 'dark': 'yes',
                       'order': ['name', 'name', 'size', 'mtime']}, f)
        # column widths and order of earlier versions are left out without complaint
        self.assertEqual(ui.load_ui_state(state), {'height': 500, 'maximized': False, 'x': 10})
        w = self.window(start=False)
        self.assertEqual(w.win.get_default_size(), (ui.DEFAULT_SIZE[0], 500))
        self.assertEqual(w.sort, core.DEFAULT_SORT)
        self.assertFalse(w.can_place(-50000, -50000))
        self.assertTrue(w.can_place(0, 0))

    def test_opacity_follows_focus(self):
        w = self.window()
        w.composited = lambda: True
        w.window_active = lambda: False
        # off by default: the window stays opaque without the focus
        self.assertFalse(w.fade_on())
        w.update_opacity()
        self.assertAlmostEqual(ui.Gtk.Widget.get_opacity(w.win), 1.0, places=2)
        w.more.get_popover().show()
        self.assertFalse(w.more_items['fade'].get_property('active'))
        w.more.get_popover().hide()
        w.more_items['fade'].clicked()
        self.assertTrue(w.fade_on())
        self.assertTrue(ui.load_ui_state(w.state_path).get('fade'))
        self.assertAlmostEqual(ui.Gtk.Widget.get_opacity(w.win), ui.UNFOCUSED_OPACITY, places=2)
        w.more.get_popover().show()
        self.assertTrue(w.more_items['fade'].get_property('active'))
        w.more.get_popover().hide()
        w.window_active = lambda: True
        w.update_opacity()
        self.assertAlmostEqual(ui.Gtk.Widget.get_opacity(w.win), 1.0, places=2)
        # the context menu or a dialog of the window does not count as leaving it
        self.type('report')
        w.cur = 0
        w.popup_menu(None)
        w.window_active = lambda: False
        self.assertTrue(w.own_popup_active())
        w.update_opacity()
        self.assertAlmostEqual(ui.Gtk.Widget.get_opacity(w.win), 1.0, places=2)
        w.menu.popdown()
        w.update_opacity()
        self.assertAlmostEqual(ui.Gtk.Widget.get_opacity(w.win), ui.UNFOCUSED_OPACITY, places=2)
        # without a compositor the window stays opaque
        w.composited = lambda: False
        w.update_opacity()
        self.assertAlmostEqual(ui.Gtk.Widget.get_opacity(w.win), 1.0, places=2)

    def test_rows_are_two_lines_high(self):
        w = self.window()
        self.type('report')
        self.assertTrue(pump(until=lambda: w.row_height > 0))
        self.assertGreaterEqual(w.row_height, ui.ROW_HEIGHT - 2)
        self.assertLessEqual(w.row_height, ui.ROW_HEIGHT + 4)

    def height(self):
        pump(0.3)
        return self.w.win.get_size()[1]

    def test_list_folds_under_an_empty_search_box(self):
        w = self.window()
        Gdk = ui.Gdk
        self.assertFalse(w.expanded)
        self.assertFalse(w.list_area.get_visible())
        self.assertFalse(w.bar.get_visible())
        self.assertTrue(w.hint.get_visible())
        self.assertLessEqual(abs(self.height() - ui.FOLDED_HEIGHT), 2)
        self.assertEqual(w.hint.get_text(), '11 items')
        self.assertIn('v' + core.VERSION, w.entry.get_tooltip_text())
        # typing unfolds to the remembered height; no match still unfolds and says so
        self.type('report')
        self.assertTrue(w.expanded and w.list_area.get_visible() and w.bar.get_visible())
        self.assertGreater(self.height(), 500)
        self.assertFalse(w.empty.get_visible())
        w.win.resize(800, 450)
        self.assertEqual(self.height(), 450)
        self.type('nothing-like-this')
        self.assertTrue(w.expanded)
        self.assertTrue(w.empty.get_visible())
        self.assertEqual(w.empty_title.get_text(), 'Nothing matches "nothing-like-this"')
        # Escape: clear and fold, then close; the folded height is not remembered
        w.on_entry_key(w.entry, key(Gdk.KEY_Escape))
        self.assertTrue(pump(until=lambda: w.expanded is False))
        self.assertLess(self.height(), 120)
        self.assertFalse(self.quit_called)
        self.type('report')
        self.assertEqual(self.height(), 450)
        self.type('')
        pump(0.2)
        w.on_entry_key(w.entry, key(Gdk.KEY_Escape))
        self.assertTrue(pump(until=lambda: self.quit_called))
        import json
        with open(w.state_path, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['height'], 450)

    def test_messages_show_in_the_folded_box(self):
        w = self.window()
        self.assertFalse(w.expanded)
        w.show_message('Something failed: reason.', 'bad', seconds=1)
        self.assertEqual(w.hint.get_text(), 'Something failed: reason.')
        self.assertTrue(w.hint.get_style_context().has_class('error'))
        self.assertTrue(pump(until=lambda: w.hint.get_text() == '11 items'))
        self.assertFalse(w.hint.get_style_context().has_class('error'))

    def test_maximised_window_does_not_fold(self):
        w = self.window()
        w.maximized = True
        w.apply_layout()
        self.assertTrue(w.expanded)
        self.assertTrue(w.list_area.get_visible())
        w.maximized = False
        w.apply_layout()
        self.assertFalse(w.expanded)

    def press(self, widget_handler, keyval, mods=0):
        return widget_handler(None, key(keyval, ui.Gdk.ModifierType(mods)))

    def test_shortcuts_recorded_saved_and_used(self):
        import test_keys
        w = self.window()
        Gdk = ui.Gdk
        fake = test_keys.gnome()
        w.hotkey = ui.DesktopHotkey(run=fake.run, env={'XDG_CURRENT_DESKTOP': 'GNOME'}, which=fake.which)
        s = w.open_settings()
        self.assertEqual(s.key_buttons['copy_path'].get_label(), ui.Gtk.accelerator_get_label(
            *ui.Gtk.accelerator_parse('<Primary><Shift>c')))
        self.assertFalse(s.copy_command.get_visible())
        # record Alt+L for locate; a fixed key and a plain letter are refused
        s.record('locate')
        self.assertTrue(self.press(s.on_key, Gdk.KEY_Return))
        self.assertIn('cannot be a shortcut', s.problems.get_text())
        self.assertEqual(s.keys['locate'], '<Primary>Return')
        s.record('locate')
        self.press(s.on_key, Gdk.KEY_q)
        self.assertIn('would take over typing', s.problems.get_text())
        s.record('locate')
        self.press(s.on_key, Gdk.KEY_Alt_L, Gdk.ModifierType.MOD1_MASK)     # a modifier alone waits
        self.assertEqual(s.recording, 'locate')
        self.press(s.on_key, Gdk.KEY_l, Gdk.ModifierType.MOD1_MASK)
        self.assertEqual(s.keys['locate'], '<Alt>l')
        s.record('open')
        self.press(s.on_key, Gdk.KEY_Escape)                                # Esc cancels recording
        self.assertIsNone(s.recording)
        self.assertEqual(s.keys['open'], '')
        # the same keys twice cannot be saved
        s.record('rescan')
        self.press(s.on_key, Gdk.KEY_l, Gdk.ModifierType.MOD1_MASK)
        self.assertEqual(s.save(), 'blocked')
        self.assertIn('same shortcut', s.problems.get_text())
        s.set_key('rescan', 'F6')
        # a global shortcut already used by the desktop is listed first
        s.set_key('toggle', '<Super>t')
        self.assertEqual(s.save(), 'warn')
        self.assertIn('Terminal', s.problems.get_text())
        s.set_key('toggle', '<Primary><Alt>f')
        self.assertEqual(s.save(), 'saved')
        saved = core.Config(os.path.join(self.tmp, 'config.json')).other['keys']
        self.assertEqual(saved['locate'], '<Alt>l')
        self.assertEqual(saved['rescan'], 'F6')
        self.assertEqual(saved['toggle'], '<Primary><Alt>f')
        self.assertNotIn('copy_file', saved)                                # defaults are not written
        where = ui.DesktopHotkey.GNOME_ENTRY + ':' + ui.DesktopHotkey.GNOME_PATH
        self.assertEqual(fake.values[(where, 'binding')], "'<Primary><Alt>f'")
        self.assertIn('--toggle', fake.values[(where, 'command')])
        # the new keys work at once; the old ones no longer do
        self.type('report')
        located = []
        w.show_in_file_manager = lambda p: located.append(p) or True
        w.cur = 0
        self.assertTrue(w.on_tree_key(w.tree, key(Gdk.KEY_l, Gdk.ModifierType.MOD1_MASK)))
        self.assertEqual(len(located), 1)
        w.on_tree_key(w.tree, key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK))
        self.assertEqual(len(located), 1)
        refreshed = []
        w.start_refresh = lambda: refreshed.append(1)
        w.apply_keys(w.keys)
        self.assertTrue(self.accel(Gdk.KEY_F6))
        self.assertFalse(self.accel(Gdk.KEY_F5))
        self.assertEqual(refreshed, [1])
        # clearing the global shortcut removes it from the desktop again
        s = w.open_settings()
        s.set_key('toggle', '')
        self.assertEqual(s.save(), 'saved')
        self.assertNotIn((where, 'binding'), fake.values)

    def test_shortcuts_on_an_unknown_desktop(self):
        import test_keys
        w = self.window()
        fake = test_keys.gnome()
        w.hotkey = ui.DesktopHotkey(run=fake.run, env={'XDG_CURRENT_DESKTOP': 'XFCE'}, which=fake.which)
        s = w.open_settings()
        self.assertTrue(s.copy_command.get_visible())
        self.assertIn('--toggle', s.key_note.get_text())
        s.copy_toggle_command()
        self.assertIn('--toggle', ui.Gtk.Clipboard.get(ui.Gdk.SELECTION_CLIPBOARD).wait_for_text())
        s.set_key('toggle', '<Primary><Alt>f')
        self.assertEqual(s.save(), 'saved')
        self.assertFalse(any(c[1] == 'set' for c in fake.calls))
        self.assertEqual(core.Config(os.path.join(self.tmp, 'config.json')).other['keys']['toggle'], '<Primary><Alt>f')

    def test_toggle(self):
        w = self.window()
        active = [True]
        w.window_active = lambda: active[0]
        w.toggle()
        self.assertFalse(w.win.get_visible())               # in front: hidden
        w.entry.set_text('report')
        w.toggle()
        self.assertTrue(w.win.get_visible())                # hidden: shown with the text selected
        self.assertEqual(w.entry.get_selection_bounds(), (0, 6))
        active[0] = False
        w.toggle()
        self.assertTrue(w.win.get_visible())                # behind another window: brought forward
        self.assertFalse(self.quit_called)

    def test_toggle_action_of_the_application(self):
        app = ui.build_app(self.index, 'en')
        self.assertIsNotNone(app.lookup_action('toggle'))

    def test_open_without_a_program_for_the_file(self):
        w = self.window()
        self.type('notes')
        GLib, Gio = ui.GLib, ui.Gio

        def refuse(uri):
            raise GLib.Error.new_literal(Gio.io_error_quark(), 'No application is registered',
                                         int(Gio.IOErrorEnum.NOT_SUPPORTED))
        w.open_uri = refuse
        w.open_current()
        self.assertTrue(w.message[0].startswith('Open failed: no program is set to open this kind of file.'))

        def fail(uri):
            raise OSError('broken')
        w.open_uri = fail
        w.open_current()
        self.assertEqual(w.message[0], 'Open failed: broken. Try opening it from a file manager.')

    def test_open_missing_file(self):
        w = self.window()
        self.type('notes')
        os.remove(os.path.join(self.root, 'docs', 'notes.txt'))
        w.open_uri = lambda uri: self.fail('should not open')
        w.cur = 0
        w.open_current()
        self.assertTrue(w.status.get_text().startswith('Open failed'))

    def test_live_update(self):
        w = self.window()
        if self.index.watcher is None:
            self.skipTest('inotify unavailable')
        self.assertTrue(pump(until=lambda: self.index.watcher.watched() >= 4))
        self.type('fresh-file')
        self.assertEqual(len(w.store), 0)
        touch(os.path.join(self.root, 'pics', 'fresh-file.txt'))
        self.assertTrue(pump(until=lambda: self.names() == ['fresh-file.txt']))

    def test_rows_fit_the_area(self):
        w = self.window()
        self.type('')
        w.win.resize(800, 300)
        pump(0.3)
        self.assertTrue(pump(until=lambda: len(w.store) == min(w.rows, len(w.result))))
        self.assertLessEqual(w.rows * w.row_height, w.area_height)
        self.assertEqual(len(w.store), min(w.rows, 11))

    def test_million_entries_scroll_and_sort(self):
        import bench
        w = self.window(start=False)
        self.index.base = core.build_base(bench.synthetic_records(1000000))
        self.index._reset_overlay()
        self.index.state = 'ready'
        w.run_search()
        pump(0.3)
        n = len(w.result)
        self.assertGreater(n, 999999)
        self.assertEqual(w.adj.get_upper(), n)
        timings = {}
        t = time.perf_counter()
        w.adj.set_value(n // 2)
        timings['scroll to middle'] = time.perf_counter() - t
        self.assertEqual(w.top, n // 2)
        t = time.perf_counter()
        w.on_tree_key(w.tree, key(ui.Gdk.KEY_End))
        timings['End'] = time.perf_counter() - t
        self.assertEqual(w.cur, n - 1)
        self.assertEqual(len(w.store), w.rows)
        for col in ('name', 'size', 'path', 'mtime'):
            t = time.perf_counter()
            w.set_sort(col, False)
            timings['sort ' + col] = time.perf_counter() - t
            self.assertEqual(len(w.result), n)
        t = time.perf_counter()
        w.set_filter(type_='doc')
        timings['type filter'] = time.perf_counter() - t
        w.set_filter(type_='all')
        self.type('report')
        t = time.perf_counter()
        w.on_tree_key(w.tree, key(ui.Gdk.KEY_End))
        timings['End in result'] = time.perf_counter() - t
        t = time.perf_counter()
        w.fill()
        timings['fill'] = time.perf_counter() - t
        sys.stderr.write('\n' + ', '.join('%s %.0f ms' % (k, v * 1000) for k, v in timings.items()) + '\n')
        for k, v in timings.items():
            self.assertLess(v, 0.5, k)


    # ------------------------------------------------------------ several rows, batch operations

    def wait_job(self):
        self.assertTrue(pump(until=lambda: self.w.job is None))
        pump(0.05)

    def click(self, row, state=0, kind=None):
        """A left click on visible row row, as the tree would get it."""
        Gtk, Gdk = ui.Gtk, ui.Gdk
        w = self.w
        rect = w.tree.get_background_area(Gtk.TreePath.new_from_indices([row - w.top]), w.row_col)
        ev = types.SimpleNamespace(x=rect.x + 40, y=rect.y + rect.height / 2, button=1, state=state,
                                   type=kind or Gdk.EventType.BUTTON_PRESS)
        w.on_button(w.tree, ev)
        w.on_button_release(w.tree, types.SimpleNamespace(button=1))

    def test_shift_ctrl_select_all_and_status(self):
        w = self.window()
        Gdk = ui.Gdk
        self.type('report')
        self.assertEqual(w.count(), 3)
        self.assertEqual(w.sel.count(), 1)
        self.assertFalse(w.pv_multi.get_visible())
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_Down, Gdk.ModifierType.SHIFT_MASK)))
        self.assertEqual((w.cur, w.sel.count()), (1, 2))
        self.assertIn('2 selected', w.status.get_text())
        self.assertTrue(w.pv_multi.get_visible())
        self.assertFalse(w.pv_item.get_visible())
        self.assertEqual(w.pv_multi_title.get_text(), '2 selected')
        self.assertIn('2 files, 0 folders', w.pv_multi_text.get_text())
        self.assertEqual(len(w.tree.get_selection().get_selected_rows()[1]), 2)
        w.copy_path()
        pump(0.05)
        self.assertEqual(ui.Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text().split('\n'),
                         w.selected_paths())
        self.assertEqual(w.status.get_text(), '2 paths copied')
        self.assertFalse(w.on_entry_key(w.entry, key(Gdk.KEY_a, Gdk.ModifierType.CONTROL_MASK)))   # text
        self.assertTrue(w.on_tree_key(w.tree, key(Gdk.KEY_a, Gdk.ModifierType.CONTROL_MASK)))
        self.assertTrue(w.sel.is_all(3))
        w.on_tree_key(w.tree, key(Gdk.KEY_space, Gdk.ModifierType.CONTROL_MASK))     # takes the focused row out
        self.assertEqual(w.sel.count(), 2)
        self.assertNotIn(w.cur, w.sel)
        w.on_tree_key(w.tree, key(Gdk.KEY_Down))                                   # a plain move: one row
        self.assertEqual(w.sel.count(), 1)
        w.select_all()
        w.select_none()
        self.assertEqual(w.sel.ranges, [(w.cur, w.cur + 1)])
        w.select_all()
        self.type('re')                       # another search starts again with the first row
        self.assertEqual((w.cur, w.sel.count()), (0, 1))
        self.assertNotIn('selected', w.status.get_text())

    def test_clicks_with_ctrl_and_shift(self):
        w = self.window()
        Gdk = ui.Gdk
        self.type('report')
        pump(0.1)
        self.click(0)
        self.click(2, Gdk.ModifierType.CONTROL_MASK)
        self.assertEqual(list(w.sel.rows()), [0, 2])
        self.click(1, Gdk.ModifierType.SHIFT_MASK)            # from the anchor (row 2)
        self.assertEqual(list(w.sel.rows()), [1, 2])
        rect = w.tree.get_background_area(ui.Gtk.TreePath.new_from_indices([2]), w.row_col)
        w.on_button(w.tree, types.SimpleNamespace(x=40, y=rect.y + 5, button=1, state=0,
                                                  type=Gdk.EventType.BUTTON_PRESS))
        self.assertEqual(w.sel.count(), 2)                    # a selected row: a drag would take both
        uris = []
        sd = types.SimpleNamespace(get_target=lambda: types.SimpleNamespace(name=lambda: 'text/uri-list'),
                                   set_uris=uris.extend)
        w.on_drag_data_get(w.tree, None, sd, 0, 0)
        self.assertEqual(uris, [ui.file_uri(p) for p in w.selected_paths()])
        w.on_button_release(w.tree, types.SimpleNamespace(button=1))
        self.assertEqual(list(w.sel.rows()), [2])            # no drag: the plain click selects it alone
        menus = []
        w.popup_menu = menus.append
        w.sel.set_rows([0, 2])
        w.on_button(w.tree, types.SimpleNamespace(x=40, y=rect.y + 5, button=3, state=0,
                                                  type=Gdk.EventType.BUTTON_PRESS))
        self.assertEqual((len(menus), list(w.sel.rows())), (1, [0, 2]))   # right-click in the selection keeps it
        rect1 = w.tree.get_background_area(ui.Gtk.TreePath.new_from_indices([1]), w.row_col)
        w.on_button(w.tree, types.SimpleNamespace(x=40, y=rect1.y + 5, button=3, state=0,
                                                  type=Gdk.EventType.BUTTON_PRESS))
        self.assertEqual(list(w.sel.rows()), [1])

    def test_selection_kept_over_refresh_and_filters(self):
        w = self.window()
        self.type('report')
        w.sel.set_range(0, 2)
        chosen = set(w.selected_paths())
        w.run_search(keep=True)               # a file change or another order: the same rows stay
        self.assertEqual(set(w.selected_paths()), chosen)
        self.assertEqual(w.sel.count(), 3)
        w.sel.set_rows([0, 1])
        kept = set(w.selected_paths())
        w.set_filter(type_='doc')
        self.assertEqual(set(w.selected_paths()), kept & {w.result.path(w.rk(i)) for i in range(w.count())})
        w.set_sort('name', False)
        self.assertEqual(set(w.selected_paths()), kept & {w.result.path(w.rk(i)) for i in range(w.count())})

    def test_several_rows_open_locate_and_copy_files(self):
        w = self.window()
        self.type('report')
        opened, located, asked = [], [], []
        w.open_uri = opened.append
        w.show_in_file_manager = lambda p: located.append(p) or True
        w.confirm = lambda text, detail, ok, cb: asked.append(text) or cb(True)
        w.select_all()
        paths = w.selected_paths()
        w.open_current()
        self.assertEqual(opened, [ui.file_uri(p) for p in paths])
        self.assertEqual(asked, [])                          # up to OPEN_MANY at once without asking
        w.open_folder()
        self.assertEqual(located, [paths])
        w.copy_file()
        pump(0.05)
        self.assertEqual(self.clipboard('x-special/gnome-copied-files'),
                         ('copy\n' + '\n'.join(ui.file_uri(p) for p in paths)).encode())
        self.assertEqual(w.status.get_text().split(';')[0], '3 items copied')
        ui.OPEN_MANY, old = 2, ui.OPEN_MANY
        try:
            w.open_current()
        finally:
            ui.OPEN_MANY = old
        self.assertEqual(asked, ['Open 3 items?'])

    def md_files(self):
        touch(os.path.join(self.root, 'mdx', 'mdx-a.txt'), 'hello\n# Title\n'.encode())
        touch(os.path.join(self.root, 'mdx', 'mdx-b.py'), b'print(1)\n')
        touch(os.path.join(self.root, 'mdx', 'mdx-c.bin'), b'\0\1\2')

    def test_copy_markdown(self):
        self.md_files()
        w = self.window()
        self.type('mdx-')
        w.select_all()
        details = []
        w.show_details = lambda title, text: details.append((title, text))
        w.on_tree_key(w.tree, key(ui.Gdk.KEY_M, ui.Gdk.ModifierType.CONTROL_MASK | ui.Gdk.ModifierType.SHIFT_MASK))
        self.wait_job()
        text = ui.Gtk.Clipboard.get(ui.Gdk.SELECTION_CLIPBOARD).wait_for_text()
        self.assertIn('# mdx-a.txt\n\nPath: ' + os.path.join(self.root, 'mdx', 'mdx-a.txt'), text)
        self.assertIn('hello\n## Title', text)                 # headings one level down
        self.assertIn('```python\nprint(1)\n```', text)
        self.assertNotIn('mdx-c.bin', text)
        self.assertEqual(w.status.get_text(), 'Markdown of 2 files copied, 1 skipped')
        w.status_btn.clicked()
        self.assertEqual(details, [('1 files were not converted',
                                    os.path.join(self.root, 'mdx', 'mdx-c.bin') + ': not a text file')])

    def test_copy_markdown_limit_cancel_and_save(self):
        self.md_files()
        w = self.window()
        self.type('mdx-')
        w.select_all()
        old = ui.md.CLIPBOARD_LIMIT
        ui.md.CLIPBOARD_LIMIT = 120
        try:
            w.copy_md()
            self.wait_job()
        finally:
            ui.md.CLIPBOARD_LIMIT = old
        self.assertIn('not copied', w.status.get_text())
        target = os.path.join(self.tmp, 'out.md')
        w.pick_save = lambda name, cb: (self.assertTrue(name.endswith('.md')), cb(target))
        w.save_md()
        self.wait_job()
        with open(target, encoding='utf-8') as f:
            saved = f.read()
        self.assertEqual(saved.count('\n---\n'), 1)
        self.assertTrue(w.status.get_text().startswith('Markdown of 2 files saved'))
        w.pick_save = lambda name, cb: cb(None)               # cancelled in the dialog: nothing runs
        w.save_md()
        self.assertIsNone(w.job)
        gate = threading.Event()
        real = ui.md.body_of
        ui.md.body_of = lambda p: gate.wait(5) and real(p)
        try:
            w.copy_md()
            self.assertTrue(pump(until=lambda: w.status_btn.get_visible()))
            self.assertEqual(w.status_btn.get_label(), 'Cancel')
            self.assertTrue(w.status.get_text().startswith('Converting 1/3'))
            w.copy_md()                                       # one file operation at a time
            self.assertTrue(w.status.get_text().startswith('The previous operation is still running'))
            w.status_btn.clicked()
            gate.set()
            self.wait_job()
        finally:
            ui.md.body_of = real
        self.assertEqual(w.status.get_text(), 'Cancelled; nothing was copied or saved')

    def test_trash(self):
        w = self.window()
        trashed, asked = [], []

        def fake_trash(path):
            if path.endswith('notes.txt'):
                raise ui.GLib.Error('no Trash here')
            trashed.append(path)
            shutil.move(path, os.path.join(self.tmp, os.path.basename(path)))
        w.trash_file = fake_trash
        w.confirm = lambda text, detail, ok, cb: asked.append((text, detail, ok)) or cb(True)
        self.type('b.txt')
        self.assertFalse(w.on_entry_key(w.entry, key(ui.Gdk.KEY_Delete)))    # Delete edits the search box
        w.on_tree_key(w.tree, key(ui.Gdk.KEY_Delete))                         # one file: no question
        self.wait_job()
        self.assertEqual(asked, [])
        self.assertEqual(trashed, [os.path.join(self.root, 'b.txt')])
        self.assertEqual(w.status.get_text(), 'Moved to the Trash: b.txt')
        self.assertEqual(w.count(), 0)                        # gone from the index at once
        self.type('docs')
        w.set_filter(type_='folder')
        name = os.path.basename(w.current_path())
        w.trash()                                             # a folder: asked
        self.assertEqual(asked[0][0], 'Move %s to the Trash?' % name)
        self.assertIn('everything in it', asked[0][1])
        self.wait_job()
        self.type('.txt')
        w.select_all()
        n = w.sel.count()
        w.trash()
        self.wait_job()
        self.assertEqual(asked[1][0], 'Move %d items to the Trash?' % n)
        self.assertIn('notes.txt', asked[1][1]) if n <= ui.NAMES_SHOWN else None

    def test_trash_partial_failure_lists_reasons(self):
        w = self.window()
        details = []
        w.show_details = lambda title, text: details.append((title, text))
        w.confirm = lambda text, detail, ok, cb: cb(True)

        def fake_trash(path):
            if path.endswith('notes.txt'):
                raise ui.GLib.Error('no Trash here')
        w.trash_file = fake_trash
        self.type('.txt')
        w.select_all()
        w.trash()
        self.wait_job()
        self.assertTrue(w.status.get_text().endswith('1 failed'))
        w.status_btn.clicked()
        self.assertEqual(details[0][1], os.path.join(self.root, 'docs', 'notes.txt') + ': no Trash here')

    def test_real_trash_goes_to_the_trash_folder(self):
        data = os.path.join(self.tmp, 'data')
        victim = os.path.join(self.tmp, 'victim.txt')
        touch(victim, b'x')
        import subprocess
        code = ('import sys; sys.path.insert(0, %r); import find_fast_gtk as ui; ui.load_gi(); '
                'ui.Window.trash_file(None, %r)' % (ROOT, victim))
        r = subprocess.run([sys.executable, '-c', code], env=dict(os.environ, XDG_DATA_HOME=data),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(victim))
        self.assertTrue(os.path.exists(os.path.join(data, 'Trash', 'files', 'victim.txt')))
        self.assertTrue(os.path.exists(os.path.join(data, 'Trash', 'info', 'victim.txt.trashinfo')))

    def test_cut_and_paste(self):
        w = self.window()
        Gdk = ui.Gdk
        notes = os.path.join(self.root, 'docs', 'notes.txt')
        self.type('notes')
        w.entry.select_region(0, 2)
        self.assertFalse(w.on_entry_key(w.entry, key(Gdk.KEY_x, Gdk.ModifierType.CONTROL_MASK)))  # the text
        w.entry.select_region(0, 0)
        self.assertTrue(w.on_entry_key(w.entry, key(Gdk.KEY_x, Gdk.ModifierType.CONTROL_MASK)))
        pump(0.05)
        self.assertEqual(self.clipboard('x-special/gnome-copied-files'), b'cut\n' + ui.file_uri(notes).encode())
        self.assertFalse(w.store[0][ui.COL_LIVE])                        # drawn dimmed
        self.assertIn('1 items cut; select the target folder and press Ctrl+V', w.status.get_text())
        self.type('pics')
        self.assertIn('items cut', w.status.get_text())                  # kept over searches
        self.assertFalse(w.on_entry_key(w.entry, key(Gdk.KEY_v, Gdk.ModifierType.CONTROL_MASK)))  # text paste
        w.popup_menu(None)
        self.assertTrue(w.menu_items['paste'].get_visible())
        self.assertEqual(w.menu_items['paste'].get_label(), 'Paste into pics')
        w.menu.popdown()
        located = []
        w.show_in_file_manager = lambda p: located.append(p) or True
        w.on_tree_key(w.tree, key(Gdk.KEY_v, Gdk.ModifierType.CONTROL_MASK))
        self.wait_job()
        moved = os.path.join(self.root, 'pics', 'notes.txt')
        self.assertTrue(os.path.exists(moved))
        self.assertFalse(os.path.exists(notes))
        self.assertEqual(w.status.get_text(), '1 items moved to pics')
        self.assertEqual(w.cut_paths, set())
        w.status_btn.clicked()
        self.assertEqual(located, [moved])
        self.type('notes')
        self.assertEqual(w.selected_paths(), [moved])                   # the index knows at once

    def test_copy_paste_clash_and_refusals(self):
        w = self.window()
        chosen = []
        w.choose = lambda text, detail, options, cb: chosen.append((text, detail)) or cb(self.answer)
        self.type('IMG_0001')
        w.copy_file()
        self.answer = 'number'
        w.paste()                                             # into its own folder: a numbered copy
        self.wait_job()
        self.assertEqual(chosen, [('1 items in pics have the same names', 'IMG_0001.jpg')])
        self.assertTrue(os.path.exists(os.path.join(self.root, 'pics', 'IMG_0001 (2).jpg')))
        self.answer = 'skip'
        w.paste()
        self.wait_job()
        self.assertFalse(os.path.exists(os.path.join(self.root, 'pics', 'IMG_0001 (3).jpg')))
        self.assertTrue(w.status.get_text().endswith(', 1 skipped, 0 failed'))
        self.answer = None                                    # cancelled
        w.paste()
        self.assertIsNone(w.job)
        self.type('pics')
        w.cut()
        self.type('IMG_0001')                                 # a file inside the folder that was cut
        w.paste()
        self.assertTrue(w.status.get_text().startswith('Paste failed: a folder cannot go into itself'))
        ui.Gtk.Clipboard.get(ui.Gdk.SELECTION_CLIPBOARD).set_text('plain text', -1)
        pump(0.1)
        self.assertEqual(w.cut_paths, set())                  # another owner: nothing waits to be pasted
        w.paste()
        self.assertTrue(w.status.get_text().startswith('Paste failed: there are no files on the clipboard'))


RELEASE = ['find_fast.py', 'find_fast_core.py', 'find_fast_gtk.py', 'find_fast_web.py', 'find_fast.html',
           'find_fast_md.py', 'find_fast_ops.py', 'doc2kb_core.py', 'DOC2KB_CORE_VERSION',
           '秒搜文件.desktop', 'install.sh', 'tool_upgrade.py', 'upgrade-keep.txt', 'TOOL_UPGRADE_VERSION',
           'README.md', 'README.zh-CN.md', 'LICENSE', 'CHANGELOG.md', 'VERSION']


def release_zip(path, top='find-fast'):
    import stat
    import zipfile
    with zipfile.ZipFile(path, 'w') as z:
        for n in RELEASE:
            src = os.path.join(ROOT, n)
            zi = zipfile.ZipInfo(top + '/' + n)
            zi.create_system = 3
            zi.external_attr = (stat.S_IFREG | stat.S_IMODE(os.stat(src).st_mode)) << 16
            with open(src, 'rb') as f:
                z.writestr(zi, f.read())
    return path


@unittest.skipUnless(HAVE_GTK, 'needs python3-gi, GTK 3 and a display')
class GtkUpgradeTest(unittest.TestCase):
    """Upgrade and Roll back in Settings, on a copy of the tool with an older VERSION."""
    tearDown = GtkTest.tearDown
    window = GtkTest.window

    def setUp(self):
        GtkTest.setUp(self)
        self.tool = os.path.join(self.tmp, 'apps', 'find-fast')
        os.makedirs(self.tool)
        for n in RELEASE:
            shutil.copy2(os.path.join(ROOT, n), os.path.join(self.tool, n))
        with open(os.path.join(ROOT, 'CHANGELOG.md'), encoding='utf-8') as f:
            self.old = [line[3:].strip() for line in f if line.startswith('## ')][1]
        with open(os.path.join(self.tool, 'VERSION'), 'w') as f:
            f.write(self.old + '\n')
        self.new = core.VERSION
        self.zip = release_zip(os.path.join(self.tmp, 'find-fast-new.zip'))
        self.saved_dir = ui.TOOL_DIR
        ui.TOOL_DIR = self.tool
        self.addCleanup(setattr, ui, 'TOOL_DIR', self.saved_dir)

    def run_upgrade(self, w, how, answer=True):
        asked, alerts, messages = [], [], []
        w.confirm = lambda text, detail, ok, cb: (asked.append((text, detail, ok)), cb(answer))
        w.alert = lambda text, detail: alerts.append((text, detail))
        real = w.show_message
        w.show_message = lambda text, kind, seconds=4: (messages.append((text, kind)), real(text, kind, seconds))[1]
        s = w.open_settings()
        pump(0.05)
        return s, asked, alerts, messages

    def test_upgrade_then_roll_back(self):
        w = self.window('zh')
        s, asked, alerts, messages = self.run_upgrade(w, 'zip')
        self.assertIn('当前版本 v' + self.old, s.upgrade_state.get_text())
        self.assertIn('还没有上一版', s.upgrade_state.get_text())
        self.assertEqual([b.get_label() for b in s.upgrade_buttons], ['从 zip 升级……', '从解压好的目录升级……', '退回上一版'])
        self.assertFalse(s.rollback_button.get_sensitive())
        s.choose_upgrade = lambda how: self.zip
        s.upgrade_buttons[0].clicked()
        self.assertTrue(pump(until=lambda: getattr(self.app, 'restart_after_upgrade', False)))
        self.assertEqual(alerts, [])
        text, detail, ok = asked[0]
        self.assertEqual(ok, '升级到 v' + self.new)
        self.assertIn('当前版本 v%s → 新版本 v%s（升级）' % (self.old, self.new), detail)
        self.assertIn('更新说明', detail)
        self.assertIn('升级后窗口用新版重新打开', detail)
        shown = [m for m, _ in messages]
        self.assertIn('正在检查……', shown)
        self.assertIn('正在解压新版……', shown)
        self.assertTrue(any('已升级到 v' + self.new in m for m in shown), shown)
        self.assertTrue(w.entry.get_sensitive())        # the search box stays usable
        self.assertTrue(pump(until=lambda: self.quit_called))
        with open(os.path.join(self.tool, 'VERSION')) as f:
            self.assertEqual(f.read().strip(), self.new)
        prev = os.path.join(self.tmp, 'apps', '.find-fast.上一版')
        with open(os.path.join(prev, 'VERSION')) as f:
            self.assertEqual(f.read().strip(), self.old)
        # roll back from a fresh window
        self.w.win.destroy()
        self.app.restart_after_upgrade = False
        self.quit_called = False
        w = self.window('zh')
        s, asked, alerts, messages = self.run_upgrade(w, 'rollback')
        self.assertTrue(s.rollback_button.get_sensitive())
        self.assertIn('上一版 v' + self.old, s.upgrade_state.get_text())
        s.rollback_button.clicked()
        self.assertTrue(pump(until=lambda: getattr(self.app, 'restart_after_upgrade', False)))
        self.assertIn('会把当前 v%s 换成上一版 v%s' % (self.new, self.old), asked[0][1])
        self.assertEqual(asked[0][2], '退回到 v' + self.old)
        with open(os.path.join(self.tool, 'VERSION')) as f:
            self.assertEqual(f.read().strip(), self.old)

    def test_refused_and_cancelled(self):
        w = self.window('en')
        s, asked, alerts, messages = self.run_upgrade(w, 'zip', answer=False)
        self.assertEqual(s.upgrade_buttons[0].get_label(), 'Upgrade from a zip…')
        bad = release_zip(os.path.join(self.tmp, 'bad.zip'), top='other')
        s.choose_upgrade = lambda how: bad
        s.upgrade_buttons[0].clicked()
        self.assertTrue(pump(until=lambda: alerts))
        self.assertIn('not a release of this tool', alerts[0][1])
        self.assertFalse(w.upgrading)
        self.assertTrue(s.upgrade_buttons[0].get_sensitive())
        s.choose_upgrade = lambda how: self.zip
        s.upgrade_buttons[1].clicked()
        self.assertTrue(pump(until=lambda: asked))
        pump(0.1)
        self.assertFalse(w.upgrading)                 # cancelled: nothing changed
        with open(os.path.join(self.tool, 'VERSION')) as f:
            self.assertEqual(f.read().strip(), self.old)
        self.assertFalse(getattr(self.app, 'restart_after_upgrade', False))

if __name__ == '__main__':
    unittest.main()
