#!/usr/bin/env python3
"""find-fast GTK3 window (system python3-gi).

The result list is virtual: a Gtk.TreeView whose ListStore holds only the rows that fit on
screen, refilled from the search result as the separate scroll bar moves, so the number of
results is not limited. A row shows the name over its folder (matches marked) with the size and
time at the right; the details of the selected row and its actions are in a panel beside the
list. Type filters and folder suggestions narrow a result without searching again. Keyboard:
type to search; Down moves into the list; Up/Down, Page Up/Down, Home/End move; Enter opens;
Menu or Shift+F10 opens the context menu; ? in an empty search box shows the shortcuts and the
search syntax; Esc clears the search box, and when it is empty closes the window. Default shortcuts, changeable in Settings:
Ctrl+Enter locates the item in the file manager; Ctrl+C copies the file itself, Ctrl+Shift+C its
path; Ctrl+X cuts and Ctrl+V (in the list) pastes files into the folder of the focused row;
Ctrl+Shift+M copies the contents as Markdown; Delete (in the list) moves to the Trash; F5 rescans;
Ctrl+, opens the settings; Ctrl+L goes to the search box. A global shortcut set in Settings runs
`--toggle` through the desktop's custom shortcuts.

Several rows can be selected (Ctrl and Shift clicks, Shift with the moving keys, Ctrl+A in the
list); the selection (Selection) is kept as ranges of view rows, apart from the tree, which only
shows it for the visible rows. Every action works on all selected rows. File operations and the
Markdown conversion run in a background thread, one at a time, with a Cancel button in the status bar.
"""
import bisect
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

import find_fast_core as core
import find_fast_md as md
import find_fast_ops as ops

try:
    import tool_upgrade
except ImportError:     # without the upgrade module everything else still works
    tool_upgrade = None

log = logging.getLogger('find_fast_gtk')
APP_ID = 'io.github.walkwithedi.findfast'
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))   # the folder an upgrade replaces (tests change it)
UPGRADE_MAIN = ('find_fast.py', 'find_fast_core.py', 'find_fast_gtk.py', 'find_fast_web.py', 'find_fast.html')
RESCAN_EVERY = 300              # seconds between rescans when inotify cannot watch every folder
NOTICE_SECONDS = 30             # how long a start-up notice stays in the status bar
CHANGE_THROTTLE = 1.0           # seconds between result refreshes caused by file changes
WHEEL_ROWS = 3
CONFIRM_LINES, CONFIRM_CHARS = 12, 600    # a confirmation text beyond these scrolls
CONFIRM_HEIGHT = 360
OPEN_MANY = 10                  # opening more items than this at once is confirmed first
NAMES_SHOWN = 5                 # names listed in a confirmation; the rest are counted
KEEP_SELECTED = 50000           # a larger selection is not carried over when the result changes
KEEP_SCAN = 200000              # nor into a result larger than this (rows are compared by path)
SUM_LIMIT = 100000              # sizes of larger selections are not added up in the details panel
HINT_GAP = 80       # pixels kept free between the search hint and the state text: icons and margins

UI = {
    'zh': {
        'search': '搜索文件名或所在文件夹……（按 ? 查看语法）',
        'open': '打开', 'open_folder': '定位', 'copy_path': '复制路径', 'copy_file': '复制文件', 'rescan': '重新扫描',
        'locate_tip': '在文件管理器中打开所在文件夹并选中',
        'located_folder': '已打开所在文件夹，文件管理器不支持自动选中',
        'copied_file': '已复制文件：{path}，可在文件管理器或其他程序中粘贴',
        'copy_gone': '复制失败：文件已不存在。请重新扫描后再试。',
        'loading': '正在载入索引……',
        'first_scan': '首次建立索引：{dirs} 个文件夹，{files} 个条目……',
        'scanning': '正在更新索引：{dirs} 个文件夹……',
        'copied': '已复制路径：{path}',
        'copy_failed': '复制失败：剪贴板不可用。请在「路径」列选中后手动复制。',
        'open_failed': '打开失败：{error}。请在文件管理器中打开试试。',
        'open_no_app': '打开失败：没有找到能打开这类文件的程序。请在文件管理器中右键它，在「打开方式」里选一个程序。',
        'rescan_started': '已开始重新扫描', 'rescan_busy': '正在扫描，稍后再试',
        'search_short': '搜索……',
        'unsaved_q': '设置里有未保存的修改',
        'unsaved_detail': '完成后窗口会以新版重新打开，设置里这些修改不会保存。要保留，先点「取消」，保存设置后再操作。',
        'unsaved_go': '仍然继续',
        'gone': '打开失败：文件已不存在。索引将在下次扫描时更新。',
        'unreadable': '{count} 个文件夹无法读取',
        'hint_entries': '共 {count} 项', 'hint_scanning': '索引中 {pct}%',
        'hint_first': '索引中，已有 {count} 项',
        'ver_newest': '最新', 'ver_older': '有更新版', 'jump_newest': '跳到最新版',
        'ver_tip': '同组共 {count} 个类似版本，最新：{path}',
        'ver_skipped': '结果过多，未标出类似版本',
        'settings': '设置', 'set_roots': '索引的文件夹', 'set_exclude': '排除规则', 'set_search': '搜索',
        'set_sort': '默认排序', 'set_syntax': '语法速查', 'more_unfold': '展开结果列表',
        'about_text': '秒搜文件 {version}：全盘文件名搜索。', 'syn_names': '多个词同时匹配（只看文件名）',
        'keys_select': '选择', 'keys_page': '翻页', 'keys_first_last': '首条 / 末条', 'keys_esc': '清空搜索 / 隐藏窗口',
        'keys_menu': '右键菜单', 'keys_panel': '本面板', 'keys_back': '回到搜索框',
        'exclude_root': '这是索引的文件夹本身，请在「设置」里删除它',
        'index_tip': '输入文件名的一部分即可搜索；按 ? 查看快捷键与语法。',
        'set_exclude_hint': '名称规则，如 node_modules、*.tmp', 'set_hidden': '索引隐藏文件和文件夹',
        'add_folder': '添加文件夹……', 'add': '添加', 'remove': '删除', 'remove_item': '删除 {item}',
        'defaults': '恢复默认', 'cancel': '取消', 'save': '保存', 'save_anyway': '仍然保存',
        'set_blocked': '保存失败：{reason}。请先添加一个文件夹。',
        'set_warn': '保存前请确认以下几项，确认无误后点「仍然保存」：',
        'choose_folder': '选择文件夹',
        'exclude_this': '排除此文件夹', 'exclude_parent': '排除所在文件夹',
        'exclude_q': '排除 {path}？', 'exclude_btn': '排除',
        'exclude_detail': '这个文件夹及其中的 {count} 个条目会从索引中移除，以后也不再索引。可在「设置」的「排除规则」里删除这条规则来恢复。',
        'applying': '正在按新设置更新索引……', 'applied': '已按新设置更新索引',
        'save_failed': '保存失败：{error}。请检查设置文件夹是否可写。',
        'keys': '快捷键', 'key_none': '未设置', 'key_press': '请按组合键……（Esc 取消）', 'key_clear': '清除',
        'key_clear_item': '清除「{action}」的快捷键',
        'key_toggle': '唤起或隐藏窗口（全局，写入系统快捷键）', 'key_locate': '定位', 'key_open': '打开所选（回车始终可用）',
        'key_copy_file': '复制文件', 'key_copy_path': '复制路径', 'key_settings': '打开设置', 'key_rescan': '重新扫描',
        'key_focus': '聚焦搜索框',
        'key_fixed': '{key} 是列表操作用的固定键（方向键、回车、Esc 等），不能设置为快捷键',
        'key_plain': '{key} 没有 Ctrl、Alt 或 Super，会和输入冲突；请加上修饰键，或用 F1 至 F12、Delete',
        'key_dup': '保存失败：「{a}」与「{b}」的快捷键相同。请改掉其中一个。',
        'key_taken': '{key} 已被桌面快捷键「{name}」占用',
        'key_manual': '没有找到可写入的桌面快捷键设置（需要麒麟 UKUI 或 GNOME，以及 gsettings）。唤起快捷键请在系统设置的自定义快捷键里添加，命令填：{command}',
        'key_moved': '工具没有用 install.sh 安装，唤起快捷键指向当前目录；移动工具目录后需重新设置。',
        'copy_command': '复制命令',
        'hotkey_written': '已写入系统快捷键：{key}', 'hotkey_removed': '已删除系统里的唤起快捷键',
        'hotkey_failed': '保存失败：写入系统快捷键时出错（{error}）。请在系统设置的自定义快捷键里手动添加，命令填：{command}',
        'set_match_path': '搜索词也匹配路径（所在文件夹的名称）',
        'set_auto_mounts': '自动包含所有本地数据盘', 'set_disks': '当前识别到：{disks}',
        'set_no_disks': '当前没有识别到数据盘', 'more_fade': '失焦时半透明',
        'hotkey_default_set': '已设置唤起快捷键 {key}：随时按下即可打开或隐藏窗口，可在「设置」→「快捷键」里修改',
        'hotkey_default_taken': '设置默认唤起快捷键失败：{key} 已被桌面快捷键「{name}」占用。'
                                '请在「设置」→「快捷键」→「唤起或隐藏窗口」里换一个组合键。',
        'hotkey_default_manual': '设置默认唤起快捷键失败：没有找到可写入的桌面快捷键设置。'
                                 '请在系统设置的自定义快捷键里手动添加，命令填：{command}',
        'hotkey_default_failed': '设置默认唤起快捷键失败：写入系统快捷键时出错（{error}）。'
                                 '请在「设置」→「快捷键」→「唤起或隐藏窗口」里重新设置。',
        'set_upgrade': '升级', 'upgrade_zip': '从 zip 升级……', 'upgrade_dir': '从解压好的目录升级……',
        'rollback': '退回上一版',
        'upgrade_hint': '新版在原位置替换，桌面链接、菜单项和唤起键不变；旧版留作上一版，可随时退回。',
        'upgrade_now': '当前版本 {cur}，上一版 {prev}', 'upgrade_now_none': '当前版本 {cur}，还没有上一版',
        'pick_zip': '选择新版的 zip 文件', 'pick_dir': '选择解压好的 find-fast 目录', 'zip_filter': 'zip 文件',
        'pick': '选择', 'upgrade_title': '升级秒搜文件',
        'upgrade_versions': '当前版本 {cur} → 新版本 {new}（{kind}）', 'upgrade_notes': '更新说明：',
        'upgrade_keep': '会保留的文件：{files}', 'upgrade_none': '无',
        'upgrade_extras': '多出来的文件（不带到新版，随旧目录留在上一版里，不删除）：{files}',
        'upgrade_more': '……共 {n} 个', 'upgrade_restart_note': '升级后窗口用新版重新打开。',
        'upgrade_refused': '不能升级：{why}。请换一个新版的 zip 或目录。',
        'upgrade_failed_title': '升级没有完成', 'rollback_failed_title': '退回没有完成',
        'rollback_title': '退回上一版',
        'rollback_q': '会把当前 {cur} 换成上一版 {prev}，当前版本留作上一版，可再次退回。退回后窗口重新打开。',
        'rollback_ok': '退回到 {prev}', 'ok': '好',
        'upgrade_missing': '升级模块 tool_upgrade.py 缺失，请重新解压完整的工具目录',
        'cut': '剪切', 'paste': '粘贴', 'paste_into': '粘贴到「{name}」', 'copy_md': '复制 Markdown',
        'save_md': '保存 Markdown……', 'trash': '移到回收站', 'select_all': '全选', 'select_none': '取消选择',
        'view': '查看', 'selected': '已选 {count} 项',
        'pv_multi_detail': '文件 {files} 个，文件夹 {dirs} 个', 'pv_multi_size': '文件共 {size}',
        'copied_paths': '已复制 {count} 个路径',
        'copied_files': '已复制 {count} 项，可在文件管理器中粘贴，或在本窗口选中目标文件夹后粘贴',
        'cut_note': '已剪切 {count} 项，选中目标文件夹后按 {key} 粘贴',
        'cut_note_menu': '已剪切 {count} 项，在目标文件夹上右键选「粘贴到」',
        'open_many_q': '打开 {count} 项？', 'open_many_detail': '会用各自的默认程序逐个打开这 {count} 项。',
        'open_many_btn': '打开 {count} 项', 'open_some_failed': '已打开 {ok} 项，{bad} 项打开失败',
        'trash_q': '把 {count} 项移到回收站？', 'trash_q_one': '把「{name}」移到回收站？',
        'trash_more': '等 {count} 项', 'trash_dirs': '含 {count} 个文件夹及其中全部内容。',
        'trash_dir_one': '这是一个文件夹，其中全部内容会一起移入。',
        'trash_restore': '可在文件管理器的回收站里还原。', 'trash_btn': '移到回收站',
        'trashing': '正在移到回收站 {i}/{n}……', 'trashed': '已移到回收站：{name}',
        'trashed_n': '已把 {count} 项移到回收站',
        'trash_partial': '已把 {ok} 项移到回收站，{bad} 项失败',
        'trash_failed': '移到回收站失败：{error}。这个位置可能没有回收站，请在文件管理器中处理。',
        'trash_fail_title': '{count} 项没有移到回收站',
        'md_progress': '正在转换 {i}/{n}：{name}……', 'md_copied': '已复制 {count} 个文件的 Markdown',
        'md_skipped': '，跳过 {count} 个', 'md_left': '；内容超过 {mb} MB，其余 {count} 个没有复制，可用「保存 Markdown……」保存',
        'md_none': '复制 Markdown 失败：所选文件都不能转换。点「查看」了解原因。',
        'md_none_save': '保存失败：所选文件都不能转换。点「查看」了解原因。',
        'md_saved': '已保存 Markdown（{count} 个文件）：{path}',
        'md_save_failed': '保存失败：{error}。请换一个位置再试。',
        'md_many_q': '转换 {count} 个文件？', 'md_many_detail': '文件较多，转换需要一些时间，期间可在状态栏取消。',
        'md_many_btn': '转换', 'md_cancelled': '已取消，没有复制或保存任何内容',
        'md_fail_title': '{count} 个文件没有转换', 'md_save_title': '保存 Markdown', 'md_filter': 'Markdown 文件',
        'md_default_name': 'Markdown 汇总', 'md_left_reason': '超过剪贴板上限，没有复制',
        'skip_folder': '文件夹不转换', 'skip_image': '图片不转换', 'skip_archive': '压缩包请先解压',
        'skip_media': '音视频不转换', 'skip_binary': '不是文本文件', 'skip_too_big': '文本文件超过 {detail} MB',
        'skip_pdftotext': '读取 PDF 需要 pdftotext（poppler-utils），本机没有安装',
        'skip_no_core': '缺少同目录的 doc2kb_core.py，请重新解压完整的工具目录',
        'skip_failed': '转换失败：{detail}', 'skip_empty': '没有取出文字（可能是扫描件或图片）',
        'skip_gone': '文件已不存在', 'skip_unreadable': '无法读取：{detail}',
        'paste_none': '粘贴失败：剪贴板里没有文件。请先剪切或复制文件。',
        'paste_no_target': '粘贴失败：没有选中目标。请先搜索并选中目标文件夹或其中的文件。',
        'paste_inside': '粘贴失败：不能把文件夹放进它自己或其中的文件夹。请换一个目标文件夹。',
        'paste_gone': '粘贴失败：剪贴板里的文件已不存在。请重新剪切或复制。',
        'paste_same': '这些项已在「{folder}」里，没有移动',
        'paste_clash_q': '「{folder}」里已有 {count} 项同名', 'keep_both': '保留两者（加序号）', 'skip_these': '跳过这些',
        'pasting_cut': '正在移动 {i}/{n}……', 'pasting_copy': '正在复制 {i}/{n}……',
        'moved': '已移动 {count} 项到「{folder}」', 'copied_into': '已复制 {count} 项到「{folder}」',
        'paste_more': '，跳过 {skipped} 项，{bad} 项失败', 'paste_fail_title': '{count} 项没有完成',
        'paste_cancelled': '已取消；已完成 {count} 项', 'reason_inside': '不能放进它自己或其中的文件夹',
        'reason_gone': '已不存在', 'reason_skipped': '同名，已跳过', 'reason_same': '已在目标文件夹里',
        'job_busy': '正在处理上一个操作，请等它完成或在状态栏取消',
        'key_cut': '剪切', 'key_paste': '粘贴文件（只在结果列表里）', 'key_copy_md': '复制 Markdown',
        'key_trash': '移到回收站（只在结果列表里）',
        'keys_extend': '扩展选择', 'keys_toggle_sel': '加选或取消当前项', 'keys_click': 'Ctrl+点击 / Shift+点击',
        'keys_click_what': '多选',
    },
    'en': {
        'search': 'Search names and folders... (press ? for the syntax)',
        'open': 'Open', 'open_folder': 'Locate', 'copy_path': 'Copy path', 'copy_file': 'Copy file', 'rescan': 'Rescan',
        'locate_tip': 'Open the containing folder in the file manager and select the item',
        'located_folder': 'Opened the containing folder; the file manager cannot select the item',
        'copied_file': 'File copied: {path}; paste it in a file manager or another program',
        'copy_gone': 'Copy failed: the file no longer exists. Rescan and try again.',
        'loading': 'Loading the index...',
        'first_scan': 'Building the index: {dirs} folders, {files} entries...',
        'scanning': 'Updating the index: {dirs} folders...',
        'copied': 'Path copied: {path}',
        'copy_failed': 'Copy failed: the clipboard is unavailable. Select the path and copy it by hand.',
        'open_failed': 'Open failed: {error}. Try opening it from a file manager.',
        'open_no_app': 'Open failed: no program is set to open this kind of file. Right-click it in a file manager '
                       'and choose a program under Open With.',
        'rescan_started': 'Rescan started', 'rescan_busy': 'A scan is running; try again later',
        'search_short': 'Search...',
        'unsaved_q': 'Settings have unsaved changes',
        'unsaved_detail': 'The window opens again with the new version afterwards and these changes are not saved. '
                          'To keep them, choose Cancel, save the settings, then try again.',
        'unsaved_go': 'Continue anyway',
        'gone': 'Open failed: the file no longer exists. The index is updated at the next scan.',
        'unreadable': '{count} folders unreadable',
        'hint_entries': '{count} items', 'hint_scanning': 'Indexing {pct}%',
        'hint_first': 'Indexing, {count} items so far',
        'ver_newest': 'Newest', 'ver_older': 'Newer exists', 'jump_newest': 'Go to the newest version',
        'ver_tip': '{count} similar versions; newest: {path}',
        'ver_skipped': 'Too many results to mark similar versions',
        'settings': 'Settings', 'set_roots': 'Indexed folders', 'set_exclude': 'Exclusions', 'set_search': 'Search',
        'set_sort': 'Default order', 'set_syntax': 'Syntax', 'more_unfold': 'Unfold the result list',
        'about_text': 'find-fast {version}: file name search over the whole disk.',
        'syn_names': 'Words must all match (names only)',
        'keys_select': 'Select', 'keys_page': 'Page', 'keys_first_last': 'First / last',
        'keys_esc': 'Clear the search / hide the window', 'keys_menu': 'Context menu', 'keys_panel': 'This panel',
        'keys_back': 'Back to the search box',
        'exclude_root': 'This is an indexed folder itself; remove it in Settings',
        'index_tip': 'Type part of a file name to search; press ? for shortcuts and syntax.',
        'set_exclude_hint': 'Name rule, such as node_modules or *.tmp', 'set_hidden': 'Index hidden files and folders',
        'add_folder': 'Add folder...', 'add': 'Add', 'remove': 'Remove', 'remove_item': 'Remove {item}',
        'defaults': 'Restore defaults', 'cancel': 'Cancel', 'save': 'Save', 'save_anyway': 'Save anyway',
        'set_blocked': 'Save failed: {reason}. Add a folder first.',
        'set_warn': 'Check these before saving; if they are as intended, choose Save anyway:',
        'choose_folder': 'Choose a folder',
        'exclude_this': 'Exclude this folder', 'exclude_parent': 'Exclude the containing folder',
        'exclude_q': 'Exclude {path}?', 'exclude_btn': 'Exclude',
        'exclude_detail': 'The folder and the {count} entries in it are removed from the index and no longer indexed. '
                          'Remove the rule under Exclusions in Settings to undo this.',
        'applying': 'Updating the index for the new settings...', 'applied': 'Index updated for the new settings',
        'save_failed': 'Save failed: {error}. Check that the settings folder is writable.',
        'keys': 'Shortcuts', 'key_none': 'None', 'key_press': 'Press the keys... (Esc cancels)', 'key_clear': 'Clear',
        'key_clear_item': 'Clear the shortcut of {action}',
        'key_toggle': 'Show or hide the window (global, a system shortcut)', 'key_locate': 'Locate',
        'key_open': 'Open the selected item (Enter always works)', 'key_copy_file': 'Copy file',
        'key_copy_path': 'Copy path', 'key_settings': 'Open settings', 'key_rescan': 'Rescan',
        'key_focus': 'Go to the search box',
        'key_fixed': '{key} is used by the list (arrows, Enter, Esc and the like) and cannot be a shortcut',
        'key_plain': '{key} has no Ctrl, Alt or Super and would take over typing; add a modifier or use F1 to F12 '
                     'or Delete',
        'key_dup': 'Save failed: {a} and {b} have the same shortcut. Change one of them.',
        'key_taken': '{key} is already a desktop shortcut ({name})',
        'key_manual': 'No desktop shortcut settings this tool can write to were found (UKUI or GNOME with gsettings '
                      'is needed). Add the show-or-hide shortcut as a custom shortcut in the system settings, with '
                      'the command: {command}',
        'key_moved': 'The tool was not installed with install.sh, so the shortcut points at this folder; set it '
                     'again after moving the folder.',
        'copy_command': 'Copy command',
        'hotkey_written': 'System shortcut saved: {key}', 'hotkey_removed': 'Show-or-hide shortcut removed from the system',
        'hotkey_failed': 'Save failed: the system shortcut could not be written ({error}). Add it by hand as a '
                         'custom shortcut in the system settings, with the command: {command}',
        'set_match_path': 'Search words also match the path (names of the folders above)',
        'set_auto_mounts': 'Include all local data disks automatically', 'set_disks': 'Found now: {disks}',
        'set_no_disks': 'No data disk found now', 'more_fade': 'Translucent when not focused',
        'hotkey_default_set': 'Show-or-hide shortcut set to {key}: press it anywhere to open or hide the window; '
                              'change it under Settings > Shortcuts',
        'hotkey_default_taken': 'Setting the default show-or-hide shortcut failed: {key} is already a desktop '
                                'shortcut ({name}). Choose other keys under Settings > Shortcuts > Show or hide.',
        'hotkey_default_manual': 'Setting the default show-or-hide shortcut failed: no desktop shortcut settings '
                                 'this tool can write to were found. Add it as a custom shortcut in the system '
                                 'settings, with the command: {command}',
        'hotkey_default_failed': 'Setting the default show-or-hide shortcut failed: the system shortcut could not '
                                 'be written ({error}). Set it again under Settings > Shortcuts > Show or hide.',
        'set_upgrade': 'Upgrade', 'upgrade_zip': 'Upgrade from a zip…', 'upgrade_dir': 'Upgrade from an unpacked folder…',
        'rollback': 'Roll back to previous version',
        'upgrade_hint': 'The new version replaces this one in place; desktop links, the menu entry and the '
                        'show-or-hide shortcut stay as they are, and the old version is kept for rolling back.',
        'upgrade_now': 'Current version {cur}, previous {prev}', 'upgrade_now_none': 'Current version {cur}, no previous version yet',
        'pick_zip': 'Choose the new release zip', 'pick_dir': 'Choose the unpacked find-fast folder', 'zip_filter': 'Zip files',
        'pick': 'Choose', 'upgrade_title': 'Upgrade find-fast',
        'upgrade_versions': 'Current version {cur} → new version {new} ({kind})', 'upgrade_notes': 'Changes:',
        'upgrade_keep': 'Files kept: {files}', 'upgrade_none': 'none',
        'upgrade_extras': 'Extra files (not carried over; they stay with the previous version, nothing is deleted): {files}',
        'upgrade_more': '… {n} in all', 'upgrade_restart_note': 'The window opens again on the new version.',
        'upgrade_refused': 'Cannot upgrade: {why}. Choose another release zip or folder.',
        'upgrade_failed_title': 'The upgrade did not finish', 'rollback_failed_title': 'The roll-back did not finish',
        'rollback_title': 'Roll back to previous version',
        'rollback_q': 'The current {cur} is replaced by the previous {prev}; the current version becomes the '
                      'previous one, so this can be undone. The window opens again afterwards.',
        'rollback_ok': 'Roll back to {prev}', 'ok': 'OK',
        'upgrade_missing': 'The upgrade module tool_upgrade.py is missing; unpack the whole tool folder again',
        'cut': 'Cut', 'paste': 'Paste', 'paste_into': 'Paste into {name}', 'copy_md': 'Copy Markdown',
        'save_md': 'Save Markdown…', 'trash': 'Move to Trash', 'select_all': 'Select all', 'select_none': 'Select none',
        'view': 'Details', 'selected': '{count} selected',
        'pv_multi_detail': '{files} files, {dirs} folders', 'pv_multi_size': 'Files: {size} in all',
        'copied_paths': '{count} paths copied',
        'copied_files': '{count} items copied; paste them in a file manager, or select a target folder here and paste',
        'cut_note': '{count} items cut; select the target folder and press {key} to paste',
        'cut_note_menu': '{count} items cut; right-click the target folder and choose Paste into',
        'open_many_q': 'Open {count} items?', 'open_many_detail': 'Each of the {count} items opens in its default program.',
        'open_many_btn': 'Open {count} items', 'open_some_failed': '{ok} opened, {bad} could not be opened',
        'trash_q': 'Move {count} items to the Trash?', 'trash_q_one': 'Move {name} to the Trash?',
        'trash_more': 'and {count} more', 'trash_dirs': 'This includes {count} folders with everything in them.',
        'trash_dir_one': 'This is a folder; everything in it goes too.',
        'trash_restore': 'They can be restored from the Trash in a file manager.', 'trash_btn': 'Move to Trash',
        'trashing': 'Moving to the Trash {i}/{n}...', 'trashed': 'Moved to the Trash: {name}',
        'trashed_n': '{count} items moved to the Trash',
        'trash_partial': '{ok} items moved to the Trash, {bad} failed',
        'trash_failed': 'Move to Trash failed: {error}. This place may have no Trash; handle it in a file manager.',
        'trash_fail_title': '{count} items were not moved to the Trash',
        'md_progress': 'Converting {i}/{n}: {name}...', 'md_copied': 'Markdown of {count} files copied',
        'md_skipped': ', {count} skipped', 'md_left': '; over {mb} MB, so {count} more were not copied; use Save Markdown… for them',
        'md_none': 'Copy Markdown failed: none of the selected files can be converted. Choose Details for the reasons.',
        'md_none_save': 'Save failed: none of the selected files can be converted. Choose Details for the reasons.',
        'md_saved': 'Markdown of {count} files saved: {path}',
        'md_save_failed': 'Save failed: {error}. Choose another place and try again.',
        'md_many_q': 'Convert {count} files?', 'md_many_detail': 'That takes a while; it can be cancelled in the status bar.',
        'md_many_btn': 'Convert', 'md_cancelled': 'Cancelled; nothing was copied or saved',
        'md_fail_title': '{count} files were not converted', 'md_save_title': 'Save Markdown', 'md_filter': 'Markdown files',
        'md_default_name': 'Markdown', 'md_left_reason': 'over the clipboard limit, not copied',
        'skip_folder': 'folders are not converted', 'skip_image': 'pictures are not converted',
        'skip_archive': 'unpack archives first', 'skip_media': 'audio and video are not converted',
        'skip_binary': 'not a text file', 'skip_too_big': 'text file over {detail} MB',
        'skip_pdftotext': 'reading PDF needs pdftotext (poppler-utils), which is not installed',
        'skip_no_core': 'doc2kb_core.py is missing; unpack the whole tool folder again',
        'skip_failed': 'conversion failed: {detail}', 'skip_empty': 'no text found (a scan or a picture?)',
        'skip_gone': 'the file no longer exists', 'skip_unreadable': 'cannot be read: {detail}',
        'paste_none': 'Paste failed: there are no files on the clipboard. Cut or copy files first.',
        'paste_no_target': 'Paste failed: nothing is selected. Search for the target folder, or a file in it, and select it.',
        'paste_inside': 'Paste failed: a folder cannot go into itself or a folder inside it. Choose another target.',
        'paste_gone': 'Paste failed: the files on the clipboard no longer exist. Cut or copy them again.',
        'paste_same': 'These items are in {folder} already; nothing was moved',
        'paste_clash_q': '{count} items in {folder} have the same names', 'keep_both': 'Keep both (numbered)',
        'skip_these': 'Skip these',
        'pasting_cut': 'Moving {i}/{n}...', 'pasting_copy': 'Copying {i}/{n}...',
        'moved': '{count} items moved to {folder}', 'copied_into': '{count} items copied to {folder}',
        'paste_more': ', {skipped} skipped, {bad} failed', 'paste_fail_title': '{count} items were not done',
        'paste_cancelled': 'Cancelled; {count} items were done', 'reason_inside': 'cannot go into itself',
        'reason_gone': 'no longer exists', 'reason_skipped': 'same name, skipped', 'reason_same': 'already in the target folder',
        'job_busy': 'The previous operation is still running; wait for it or cancel it in the status bar',
        'key_cut': 'Cut', 'key_paste': 'Paste files (in the result list only)', 'key_copy_md': 'Copy Markdown',
        'key_trash': 'Move to Trash (in the result list only)',
        'keys_extend': 'Extend the selection', 'keys_toggle_sel': 'Add or remove the current item',
        'keys_click': 'Ctrl+click / Shift+click', 'keys_click_what': 'Select several',
    },
}
# clipboard formats offered by "copy file": file managers paste the file, other programs the path
COPY_FILE_TARGETS = ('x-special/gnome-copied-files', 'text/uri-list', 'UTF8_STRING', 'text/plain;charset=utf-8',
                     'text/plain', 'TEXT', 'STRING')
UNFOCUSED_OPACITY = 0.7         # window opacity while another program has the focus, when turned on in the
                                # "more" menu (off by default; needs a compositor)
DEFAULT_SIZE = (1080, 640)
EXPANDED_MIN = 150              # a smaller window height is not remembered as the unfolded height
FOLDED_HEIGHT = 90              # the window under an empty search box: the search row alone
MIN_WIDTH = 480
PREVIEW_MIN_WIDTH = 960         # narrower windows hide the details panel
PREVIEW_WIDTH = 340
HINTS_MIN_WIDTH = 860           # narrower windows hide the key hints of the status bar
ROW_HEIGHT = 48                 # a result row: the name over its folder
META_WIDTH = 116                # the size and time at the right of a row
PULSE_MS = 100                  # the scan progress line moves this often
# theme icons by type; the first one the icon theme has is used
TYPE_ICONS = {
    'folder': ('folder',), 'doc': ('x-office-document', 'text-x-generic'), 'image': ('image-x-generic',),
    'archive': ('package-x-generic', 'application-x-archive'), 'code': ('text-x-script', 'text-x-generic'),
    'audio': ('audio-x-generic',), 'video': ('video-x-generic',), 'other': ('text-x-generic',),
}
# highlight colours in Pango markup (no theme colour can be named there): light and dark themes
MARKS = {'light': ('#ffe9a8', '#14181d'), 'dark': ('#3a3320', '#ffd98a')}
# sizes and spacing only; every colour is the theme's own
CSS = b"""
entry.ff-search { min-height: 40px; font-size: 115%; }
progressbar.ff-scan, progressbar.ff-scan trough, progressbar.ff-scan progress {
  min-height: 2px; min-width: 2px; border: none; border-radius: 0; padding: 0; margin: 0;
}
progressbar.ff-scan trough { background-image: none; background-color: transparent; box-shadow: none; }
button.ff-chip { min-height: 24px; padding: 0 8px; }
button.ff-chip label.ff-n { opacity: 0.65; }
.ff-preview { padding: 14px 16px; }
.ff-preview-name { font-weight: bold; }
.ff-statusbar { min-height: 26px; border-top: 1px solid alpha(currentColor, 0.15); padding: 0 8px; }
label.ff-dot { color: @success_color; }
label.ff-dot.warning { color: @warning_color; }
label.ff-dot.error { color: @error_color; }
.ff-empty-title { font-weight: bold; font-size: 115%; }
.ff-qerror { color: @error_color; }
"""


# ---------------------------------------------------------------- shortcuts
#
# Window shortcuts are kept in config.json under "keys" as GTK accelerator names (such as
# <Primary><Shift>c); an empty string means none. "toggle" is the global shortcut, written into
# the desktop's own custom shortcuts, which runs `find-fast --toggle`.

KEY_DEFAULTS = {
    'locate': '<Primary>Return', 'open': '', 'copy_file': '<Primary>c', 'copy_path': '<Primary><Shift>c',
    'cut': '<Primary>x', 'paste': '<Primary>v', 'copy_md': '<Primary><Shift>m', 'trash': 'Delete',
    'settings': '<Primary>comma', 'rescan': 'F5', 'focus': '<Primary>l', 'toggle': '',
}
DEFAULT_TOGGLE = '<Primary><Alt>space'     # written into the desktop once when no global shortcut was ever set
KEY_ORDER = ('toggle', 'locate', 'open', 'copy_file', 'copy_path', 'cut', 'paste', 'copy_md', 'trash', 'settings',
             'rescan', 'focus')
# act on the selected rows (or the first one)
LIST_KEYS = ('locate', 'open', 'copy_file', 'copy_path', 'cut', 'paste', 'copy_md', 'trash')
COPY_KEYS = ('copy_file', 'copy_path', 'cut')     # in the search box these leave selected text to the box
LIST_ONLY_KEYS = ('paste',)     # never from the search box: there Ctrl+V pastes text
EDIT_KEYS = ('delete',)         # keys without a modifier that do not type: allowed, but only in the list
FIXED_KEYS = {'up', 'down', 'left', 'right', 'return', 'kp_enter', 'escape', 'page_up', 'page_down',
              'home', 'end', 'tab', 'iso_left_tab'}
_MOD_NAMES = {'primary': 'Primary', 'control': 'Primary', 'ctrl': 'Primary', 'ctl': 'Primary', 'shift': 'Shift',
              'alt': 'Alt', 'mod1': 'Alt', 'super': 'Super', 'mod4': 'Super', 'meta': 'Meta', 'hyper': 'Hyper'}
_MOD_ORDER = ('Primary', 'Shift', 'Alt', 'Super', 'Meta', 'Hyper')


def canonical_accel(accel):
    """A comparable form of an accelerator name: modifiers in a fixed order, key in lower case;
    '' for none, None when it cannot be read."""
    if not isinstance(accel, str):
        return None
    accel = accel.strip()
    if not accel:
        return ''
    mods = set()
    pos = 0
    for m in re.finditer(r'<([^<>]+)>', accel):
        if m.start() != pos:
            return None
        name = _MOD_NAMES.get(m.group(1).lower())
        if name is None:
            return None
        mods.add(name)
        pos = m.end()
    key = accel[pos:].strip()
    if not key or '<' in key or '>' in key:
        return None
    return ''.join('<%s>' % m for m in _MOD_ORDER if m in mods) + key.lower()


def is_fixed_key(accel):
    """Arrows, Enter, Esc and other keys the list uses, without Ctrl, Alt or Super."""
    c = canonical_accel(accel)
    if not c:
        return False
    key = re.sub(r'<[^>]+>', '', c)
    return key in FIXED_KEYS and not any(m in c for m in ('<Primary>', '<Alt>', '<Super>'))


def load_keys(config):
    """{action: accelerator} from the settings, defaults for missing or unreadable ones."""
    keys = dict(KEY_DEFAULTS)
    stored = config.other.get('keys')
    if stored is None:
        return keys
    if not isinstance(stored, dict):
        log.warning('settings: "keys" is not an object; default shortcuts used')
        return keys
    for action, accel in stored.items():
        if action not in KEY_DEFAULTS:
            continue
        c = canonical_accel(accel)
        if c is None or is_fixed_key(accel) or not plain_key_ok(accel):
            log.warning('settings: bad shortcut %r for %s; the default is used', accel, action)
            continue
        keys[action] = accel.strip()
    return keys


def plain_key_ok(accel):
    """A shortcut needs Ctrl, Alt or Super, or a function key: a plain key would take over typing.
    Delete is allowed too; such keys act in the result list only (typing_key)."""
    c = canonical_accel(accel)
    if not c:
        return True
    if any(m in c for m in ('<Primary>', '<Alt>', '<Super>')):
        return True
    return re.fullmatch(r'(?:<[^>]+>)*(f([1-9]|1[0-9]|2[0-4])|%s)' % '|'.join(EDIT_KEYS), c) is not None


def typing_key(accel):
    """True for a shortcut without Ctrl, Alt or Super that is not a function key (Delete): in the
    search box it keeps its editing meaning, so it acts in the result list only."""
    c = canonical_accel(accel)
    if not c or any(m in c for m in ('<Primary>', '<Alt>', '<Super>')):
        return False
    return re.fullmatch(r'(?:<[^>]+>)*f([1-9]|1[0-9]|2[0-4])', c) is None


def key_clashes(keys):
    """[(action, other action)] for window shortcuts set to the same keys."""
    seen, out = {}, []
    for action in KEY_ORDER:
        c = canonical_accel(keys.get(action, ''))
        if not c:
            continue
        if c in seen:
            out.append((action, seen[c]))
        else:
            seen[c] = action
    return out


def run_command(args):
    """(exit code, standard output) of a command; (127, '') when it cannot run."""
    try:
        p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError) as e:
        log.info('%s failed: %s', args[0], e)
        return 127, ''


def _gs_list(text):
    """Accelerators or paths in a gsettings value: a string or a list of strings."""
    return re.findall(r"'((?:[^'\\]|\\.)*)'", text or '')


class DesktopHotkey:
    """The global shortcut as a custom shortcut of the desktop (UKUI or GNOME), through
    gsettings and dconf. Only the entry this tool writes is ever changed. `run` executes a
    command and returns (exit code, output); tests pass a stand-in."""

    GNOME_LIST = ('org.gnome.settings-daemon.plugins.media-keys', 'custom-keybindings')
    GNOME_ENTRY = 'org.gnome.settings-daemon.plugins.media-keys.custom-keybinding'
    GNOME_PATH = '/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/find-fast/'
    GNOME_SYSTEM = ('org.gnome.desktop.wm.keybindings', 'org.gnome.settings-daemon.plugins.media-keys',
                    'org.gnome.shell.keybindings', 'org.gnome.mutter.keybindings')
    UKUI_ENTRY = 'org.ukui.control-center.keybinding'
    UKUI_DIR = '/org/ukui/desktop/keybindings/'
    UKUI_PATH = UKUI_DIR + 'find-fast/'
    UKUI_SYSTEM = ('org.ukui.SettingsDaemon.plugins.media-keys', 'org.ukui.SettingsDaemon.plugins.keybindings')

    def __init__(self, run=run_command, env=None, which=shutil.which):
        self.run = run
        self.env = os.environ if env is None else env
        self.which = which
        self._schemas = None

    def schemas(self):
        if self._schemas is None:
            code, out = self.run(['gsettings', 'list-schemas'])
            self._schemas = set(out.split()) if code == 0 else set()
        return self._schemas

    def desktop(self):
        """'ukui', 'gnome' or None (no gsettings, or a desktop this tool cannot write to)."""
        if not self.which('gsettings'):
            return None
        names = (self.env.get('XDG_CURRENT_DESKTOP', '') + ':' + self.env.get('DESKTOP_SESSION', '')).lower()
        have = self.schemas()
        if 'ukui' in names and self.UKUI_ENTRY in have and self.which('dconf'):
            return 'ukui'
        if 'gnome' in names and self.GNOME_LIST[0] in have:
            return 'gnome'
        return None

    def _gs(self, *args):
        code, out = self.run(['gsettings'] + list(args))
        return out.strip() if code == 0 else None

    def _set(self, schema_path, key, value):
        code, _ = self.run(['gsettings', 'set', schema_path, key, value])
        if code != 0:
            raise OSError('gsettings set %s %s failed' % (schema_path, key))

    @staticmethod
    def _quote(s):
        return "'" + s.replace('\\', '\\\\').replace("'", "\\'") + "'"

    def write(self, accel, command, name):
        """Add or update this tool's custom shortcut; raises OSError when gsettings fails."""
        kind = self.desktop()
        if kind == 'gnome':
            paths = _gs_list(self._gs('get', *self.GNOME_LIST))
            if self.GNOME_PATH not in paths:
                self._set(self.GNOME_LIST[0], self.GNOME_LIST[1],
                          '[' + ', '.join(self._quote(p) for p in paths + [self.GNOME_PATH]) + ']')
            where = self.GNOME_ENTRY + ':' + self.GNOME_PATH
            for key, value in (('name', name), ('command', command), ('binding', accel)):
                self._set(where, key, self._quote(value))
        elif kind == 'ukui':
            where = self.UKUI_ENTRY + ':' + self.UKUI_PATH
            for key, value in (('name', name), ('action', command), ('binding', accel)):
                self._set(where, key, self._quote(value))
        else:
            raise OSError('no supported desktop')

    def remove(self):
        """Remove this tool's custom shortcut (nothing else); True when there was one."""
        kind = self.desktop()
        if kind == 'gnome':
            paths = _gs_list(self._gs('get', *self.GNOME_LIST))
            if self.GNOME_PATH not in paths:
                return False
            rest = [p for p in paths if p != self.GNOME_PATH]
            self._set(self.GNOME_LIST[0], self.GNOME_LIST[1],
                      '[' + ', '.join(self._quote(p) for p in rest) + ']' if rest else '@as []')
            for key in ('name', 'command', 'binding'):
                self.run(['gsettings', 'reset', self.GNOME_ENTRY + ':' + self.GNOME_PATH, key])
            return True
        if kind == 'ukui':
            code, out = self.run(['dconf', 'list', self.UKUI_DIR])
            if code != 0 or 'find-fast/' not in out.split():
                return False
            self.run(['dconf', 'reset', '-f', self.UKUI_PATH])
            return True
        return False

    def taken(self, accel):
        """Name of a desktop shortcut already on these keys (not this tool's own), or None."""
        want = canonical_accel(accel)
        if not want:
            return None
        kind = self.desktop()
        if kind is None:
            return None
        system = self.GNOME_SYSTEM if kind == 'gnome' else self.UKUI_SYSTEM
        for schema in system:
            if schema not in self.schemas():
                continue
            code, out = self.run(['gsettings', 'list-recursively', schema])
            if code != 0:
                continue
            for line in out.splitlines():
                parts = line.split(None, 2)
                if len(parts) == 3 and any(canonical_accel(a) == want for a in _gs_list(parts[2])):
                    return parts[1]
        if kind == 'gnome':
            paths = [p for p in _gs_list(self._gs('get', *self.GNOME_LIST)) if p != self.GNOME_PATH]
            entries = [(self.GNOME_ENTRY + ':' + p) for p in paths]
        else:
            code, out = self.run(['dconf', 'list', self.UKUI_DIR])
            dirs = [d for d in out.split() if d.endswith('/') and d != 'find-fast/'] if code == 0 else []
            entries = [(self.UKUI_ENTRY + ':' + self.UKUI_DIR + d) for d in dirs]
        for where in entries:
            if any(canonical_accel(a) == want for a in _gs_list(self._gs('get', where, 'binding'))):
                names = _gs_list(self._gs('get', where, 'name'))
                return names[0] if names else where
        return None


def toggle_command(here=None, home=None):
    """(command for the global shortcut, installed): the installed command when this copy is the
    one install.sh made, else python3 with this file's path (which breaks if the folder moves)."""
    here = here or os.path.dirname(os.path.abspath(__file__))
    home = home or core.HOME
    data = os.environ.get('XDG_DATA_HOME') or os.path.join(home, '.local', 'share')
    command = os.path.join(home, '.local', 'bin', 'find-fast')
    if os.path.normpath(here) == os.path.normpath(os.path.join(data, 'find-fast')) and os.path.exists(command):
        return shlex.quote(command) + ' --toggle', True
    return 'python3 ' + shlex.quote(os.path.join(here, 'find_fast.py')) + ' --toggle', False


def accel_text(accel):
    """A readable form of an accelerator name without GTK, such as Ctrl+Alt+Space."""
    c = canonical_accel(accel)
    if not c:
        return ''
    names = {'Primary': 'Ctrl', 'Shift': 'Shift', 'Alt': 'Alt', 'Super': 'Super', 'Meta': 'Meta', 'Hyper': 'Hyper'}
    mods = [names[m] for m in re.findall(r'<([^>]+)>', c)]
    key = re.sub(r'<[^>]+>', '', c)
    return '+'.join(mods + [key[:1].upper() + key[1:]])


def ensure_default_toggle(config, hotkey=None, lang=None, refresh=False):
    """Write the default global shortcut into the desktop once, when it was never set (no
    "toggle" among the saved shortcuts) and its keys are free. The settings then record that
    this was done, so a shortcut changed or cleared later is left alone. With refresh, a
    shortcut already set is written again with the current command (install.sh does this, as the
    command changes once the tool is installed). Returns (message, kind) or None."""
    lang = lang or core.ui_language()
    hotkey = hotkey or DesktopHotkey()
    command, _ = toggle_command()
    stored = config.other.get('keys')
    stored = stored if isinstance(stored, dict) else {}
    if config.other.get('toggle_default_done') or 'toggle' in stored:
        accel = stored.get('toggle') if isinstance(stored.get('toggle'), str) else ''
        if refresh and accel and hotkey.desktop() is not None:
            try:
                hotkey.write(accel, command, core.text('app_name', lang))
            except OSError as e:
                log.warning('cannot rewrite the system shortcut: %s', e)
        if not config.other.get('toggle_default_done'):
            config.other['toggle_default_done'] = True
            _save_quietly(config)
        return None
    key = accel_text(DEFAULT_TOGGLE)
    if hotkey.desktop() is None:
        result = (t(lang, 'hotkey_default_manual', command=command), 'warn')
    else:
        owner = hotkey.taken(DEFAULT_TOGGLE)
        if owner:
            result = (t(lang, 'hotkey_default_taken', key=key, name=owner), 'warn')
        else:
            try:
                hotkey.write(DEFAULT_TOGGLE, command, core.text('app_name', lang))
            except OSError as e:
                log.warning('cannot write the system shortcut: %s', e)
                result = (t(lang, 'hotkey_default_failed', error=e), 'bad')
            else:
                keys = dict(stored)
                keys['toggle'] = DEFAULT_TOGGLE
                config.other['keys'] = keys
                result = (t(lang, 'hotkey_default_set', key=key), 'ok')
    config.other['toggle_default_done'] = True
    _save_quietly(config)
    return result


def _save_quietly(config):
    try:
        config.save()
    except OSError as e:
        log.warning('cannot save %s: %s', config.path, e)


def load_ui_state(path):
    """Interface state remembered between runs (window size, position, sort, dark theme).
    Missing or bad values are left out, so the defaults apply to them."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning('cannot read %s, using defaults: %s', path, e)
        return {}
    if not isinstance(data, dict):
        log.warning('%s is not an object, using defaults', path)
        return {}
    out, bad = {}, []

    def num(key, lo, hi):
        v = data.get(key)
        if v is None:
            return
        if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
            out[key] = v
        else:
            bad.append(key)

    for key in ('width', 'height'):
        num(key, 100, 20000)
    for key in ('x', 'y'):
        num(key, -100000, 100000)
    for key in ('maximized', 'desc', 'dark', 'fade'):
        if key in data:
            if isinstance(data[key], bool):
                out[key] = data[key]
            else:
                bad.append(key)
    if 'sort' in data:
        if data['sort'] in core.SORTS:
            out['sort'] = data['sort']
        else:
            bad.append('sort')
    # 'columns' and 'order' of earlier versions (widths and order of table columns) are left out
    if bad:
        log.warning('%s: ignoring bad values for %s', path, ', '.join(bad))
    return out
COL_TIP = 5                     # store column holding the row's tooltip
COL_TAG = 6                     # store column holding the similar-version tag
COL_MAIN = 7                    # store column holding the name over the folder (Pango markup)
COL_META = 8                    # store column holding the size over the time (Pango markup)
COL_LIVE = 9                    # store column: False for a row that was cut (drawn dimmed)
VERSIONS_SYNC = 5000            # results up to this size are grouped at once, larger ones in the background
DEFAULT_DESC = {'name': False, 'path': False, 'size': True, 'mtime': True}

Gtk = Gdk = GLib = Gio = Pango = None


def load_gi():
    """Import GTK 3 through gi; False when python3-gi or GTK 3 is missing."""
    global Gtk, Gdk, GLib, Gio, Pango
    if Gtk is not None:
        return True
    try:
        import gi
        gi.require_version('Gtk', '3.0')
        gi.require_version('Gdk', '3.0')
        gi.require_version('Pango', '1.0')
        from gi.repository import Gdk as _Gdk, Gio as _Gio, GLib as _GLib, Gtk as _Gtk, Pango as _Pango
    except (ImportError, ValueError) as e:
        log.info('GTK 3 unavailable: %s', e)
        return False
    Gtk, Gdk, GLib, Gio, Pango = _Gtk, _Gdk, _GLib, _Gio, _Pango
    return True


def available():
    """True when GTK 3 can be imported and a display opened."""
    if not load_gi():
        return False
    ok, _ = Gtk.init_check(sys.argv[:1])
    return bool(ok)


def file_uri(path):
    return 'file://' + urllib.parse.quote(os.fsencode(path))


def t(_lang, _name, **kw):
    """Interface text _name in language _lang, with {placeholders} filled from kw; texts shared
    with the browser page come from find_fast_core."""
    table = UI.get(_lang, UI['en'])
    if _name not in table and _name not in UI['en']:
        return core.text(_name, _lang, **kw)
    return table.get(_name, UI['en'].get(_name)).format(**kw)


def esc(text):
    """Text for Pango markup."""
    return GLib.markup_escape_text(text, -1)


def row_markup(name, folder_shown, clauses, tag='', marks=MARKS['light'], lang=None):
    """(main, highlighted name) markup of a row: the name (and its similar-version tag) over the
    folder as shown; matches marked with the colours marks = (background, text)."""
    name_m, dir_m = core.highlight_row(name, folder_shown, clauses, 'pango', marks[0], marks[1])
    if tag:
        name_m += '  <span size="small" fgalpha="60%%">%s</span>' % core._escape_pango(tag)
    return '%s\n<span size="small" fgalpha="70%%">%s</span>' % (name_m, dir_m)


def meta_markup(size_text, time_text):
    return '%s\n<span size="small" fgalpha="70%%">%s</span>' % (core._escape_pango(size_text),
                                                                  core._escape_pango(time_text))


class Selection:
    """The selected rows of the view, as sorted half-open ranges [(start, end)], so that selecting
    every row of a large result stores one range. The anchor is the row a Shift selection extends
    from. Needs no GTK."""

    def __init__(self):
        self.ranges = []
        self.anchor = -1

    def clear(self):
        self.ranges = []

    def set_one(self, i):
        self.ranges = [(i, i + 1)] if i >= 0 else []
        self.anchor = i

    def set_range(self, a, b):
        """Exactly the rows from a to b (either order, both included); the anchor stays."""
        lo, hi = min(a, b), max(a, b)
        self.ranges = [(lo, hi + 1)] if hi >= 0 else []

    def select_all(self, n):
        self.ranges = [(0, n)] if n > 0 else []

    def is_all(self, n):
        return n > 0 and self.ranges == [(0, n)]

    def _find(self, i):
        """Index of the range holding row i, or -1."""
        k = bisect.bisect_right(self.ranges, (i, float('inf'))) - 1
        return k if k >= 0 and self.ranges[k][0] <= i < self.ranges[k][1] else -1

    def __contains__(self, i):
        return self._find(i) >= 0

    def add(self, i):
        if i < 0 or i in self:
            return
        self.ranges.append((i, i + 1))
        self._merge()

    def remove(self, i):
        k = self._find(i)
        if k < 0:
            return
        a, b = self.ranges[k]
        self.ranges[k:k + 1] = [r for r in ((a, i), (i + 1, b)) if r[0] < r[1]]

    def toggle(self, i):
        if i in self:
            self.remove(i)
        else:
            self.add(i)
        self.anchor = i

    def set_rows(self, rows):
        """Exactly these rows (any iterable of row numbers)."""
        self.ranges = [(i, i + 1) for i in sorted(set(rows)) if i >= 0]
        self._merge()

    def _merge(self):
        out = []
        for a, b in sorted(self.ranges):
            if out and a <= out[-1][1]:
                out[-1] = (out[-1][0], max(out[-1][1], b))
            else:
                out.append((a, b))
        self.ranges = out

    def count(self):
        return sum(b - a for a, b in self.ranges)

    def rows(self):
        for a, b in self.ranges:
            yield from range(a, b)

    def first(self):
        return self.ranges[0][0] if self.ranges else -1


class Window:
    """The search window around an Index. Holds no GTK subclass so it can be built after gi is
    loaded lazily."""

    def __init__(self, app, index, lang=None, state_path=None, notice=None):
        self.app = app
        self.notice = notice            # (text, kind) shown once the index is loaded
        self.pinned = None              # a message kept over searches until the user types or it expires
        self.index = index
        self.lang = lang or core.ui_language()
        # interface state lives beside the settings file
        self.state_path = state_path or os.path.join(os.path.dirname(index.config.path), 'ui-state.json')
        self.ui_state = load_ui_state(self.state_path)
        self.result = None
        self.sort = self.ui_state.get('sort', core.DEFAULT_SORT)
        self.desc = self.ui_state.get('desc', True)
        self.top = 0                    # result row shown first
        self.cur = -1                   # selected result row
        self.rows = 1                   # rows that fit
        self.row_height = 0
        self.filling = False
        self.last_change = 0.0
        self.change_pending = False
        self.stop = threading.Event()
        self.worker = None
        self.message = None             # (text, kind) shown instead of the result count
        self.upgrading = False          # an upgrade or roll-back is being checked, asked or run
        self.query = None               # text of the last search
        self.versions = None            # core.VersionGroups of the result, once worked out
        self.keys = load_keys(index.config)
        self.hotkey = DesktopHotkey()
        self.searches = 0
        self.closed = False             # set when the window is destroyed; late callbacks do nothing
        self.type = 'all'               # type filter (a key of core.FILTER_KEYS)
        self.scope = ''                 # folder filter, '' for none
        self.view = None                # result rows in the filters, None for all of them
        self.facets = None              # rows per type over the whole result, once counted
        self.suggest = []               # [(folder, rows)] offered as folder filters
        self.clauses = []               # the parsed query, for marking matches
        self.folded_by_hand = False     # "fold to a search box" chosen while there is text
        self.wide = None                # the details panel shows (wide enough window)
        self.marks = MARKS['light']
        self.pulse_id = None
        self.empty_kind = None
        self.chips_sig = None
        self.syncing = False            # filter buttons being set from the code, not clicked
        self.sel = Selection()          # the selected rows of the view; self.cur is the focused one
        self.pending_collapse = None    # a click on a selected row: select only it when no drag follows
        self.resync_id = None
        self.clip_paths, self.clip_mode = [], 'copy'    # what this window put on the clipboard
        self.cut_paths = set()          # cut and not pasted yet (rows drawn dimmed)
        self.paste_ready = False        # the clipboard offers files
        self.job = None                 # (thread, cancel event) of a file operation in the background
        self.msg_action = None          # (message text, button label, callback) beside a message
        self.build()

    # ------------------------------------------------------------ layout

    def build(self):
        w = self.win = Gtk.ApplicationWindow(application=self.app)
        w.set_title(core.text('app_name', self.lang))
        st = self.ui_state
        if 'dark' in st:
            Gtk.Settings.get_default().set_property('gtk-application-prefer-dark-theme', st['dark'])
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        w.set_default_size(max(MIN_WIDTH, st.get('width', DEFAULT_SIZE[0])), st.get('height', DEFAULT_SIZE[1]))
        geo = Gdk.Geometry()
        geo.min_width, geo.min_height = MIN_WIDTH, 1
        w.set_geometry_hints(None, geo, Gdk.WindowHints.MIN_SIZE)
        if st.get('maximized'):
            w.maximize()
        self.size = (max(MIN_WIDTH, st.get('width', DEFAULT_SIZE[0])), st.get('height', DEFAULT_SIZE[1]))
        self.maximized = bool(st.get('maximized'))
        if 'x' in st and 'y' in st and self.can_place(st['x'], st['y']):
            w.move(st['x'], st['y'])
        w.connect('configure-event', self.on_configure)
        w.connect('window-state-event', self.on_window_state)
        w.connect('notify::is-active', lambda *_: GLib.idle_add(self.update_opacity))
        w.set_icon_name('system-search')
        box = self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        w.add(box)
        lang = self.lang

        # the search row, with the scan progress as a 2 px line along its lower edge
        top = self.top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for side, px in (('start', 8), ('end', 8), ('top', 8), ('bottom', 8)):
            getattr(top, 'set_margin_' + side)(px)
        self.entry = Gtk.SearchEntry()
        self.entry.get_style_context().add_class('ff-search')
        self.entry.set_placeholder_text(t(lang, 'search'))
        self.entry.connect('search-changed', self.on_search_changed)
        self.entry.connect('key-press-event', self.on_entry_key)
        self.entry.connect('activate', lambda *_: self.open_current())
        self.entry.connect('size-allocate', lambda *_: GLib.idle_add(self._hint_after_resize))
        # while the list is folded away, the index state shows at the right end of the search box
        over = Gtk.Overlay()
        over.add(self.entry)
        self.hint = Gtk.Label(xalign=1)
        self.hint.get_style_context().add_class('dim-label')
        self.hint.set_halign(Gtk.Align.END)
        self.hint.set_valign(Gtk.Align.CENTER)
        self.hint.set_margin_end(30)
        self.hint.set_no_show_all(True)
        over.add_overlay(self.hint)
        over.set_overlay_pass_through(self.hint, True)
        top.pack_start(over, True, True, 0)
        self.gear = Gtk.Button.new_from_icon_name('preferences-system-symbolic', Gtk.IconSize.BUTTON)
        self.gear.set_relief(Gtk.ReliefStyle.NONE)
        self.gear.set_tooltip_text(t(lang, 'settings'))
        self.gear.get_accessible().set_name(t(lang, 'settings'))
        self.gear.connect('clicked', lambda *_: self.open_settings())
        top.pack_start(self.gear, False, False, 0)
        self.more = Gtk.MenuButton()
        self.more.set_relief(Gtk.ReliefStyle.NONE)
        self.more.add(Gtk.Image.new_from_icon_name('view-more-symbolic', Gtk.IconSize.BUTTON))
        self.more.set_tooltip_text(t(lang, 'more'))
        self.more.get_accessible().set_name(t(lang, 'more'))
        self.more.set_popover(self.build_more_menu())
        top.pack_start(self.more, False, False, 0)
        top_over = self.top_over = Gtk.Overlay()
        top_over.add(top)
        self.progress = Gtk.ProgressBar()
        self.progress.get_style_context().add_class('ff-scan')
        self.progress.set_valign(Gtk.Align.END)
        self.progress.set_no_show_all(True)
        self.progress.set_pulse_step(0.08)
        top_over.add_overlay(self.progress)
        top_over.set_overlay_pass_through(self.progress, True)
        box.pack_start(top_over, False, False, 0)
        self.settings = None            # the open settings dialog
        self.keys_dialog = None

        # a regular expression that cannot be used is explained under the box
        self.qerror = Gtk.Label(xalign=0)
        self.qerror.set_line_wrap(True)
        self.qerror.get_style_context().add_class('ff-qerror')
        self.qerror.set_margin_start(12)
        self.qerror.set_margin_end(12)
        self.qerror.set_margin_bottom(4)
        self.qerror_box = Gtk.Revealer()
        self.qerror_box.add(self.qerror)
        box.pack_start(self.qerror_box, False, False, 0)

        # type filters with counts, folder suggestions, the order
        fb = self.filterbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        fb.set_margin_start(8)
        fb.set_margin_end(8)
        fb.set_margin_bottom(6)
        chips_sw = Gtk.ScrolledWindow()
        chips_sw.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        chips_sw.set_propagate_natural_height(True)
        self.chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.chips.get_accessible().set_name(t(lang, 'aria_filter_type'))
        chips_sw.add(self.chips)
        fb.pack_start(chips_sw, True, True, 0)
        self.chip_buttons = {}
        for key in core.FILTER_KEYS:
            b = Gtk.ToggleButton()
            b.get_style_context().add_class('ff-chip')
            b.set_relief(Gtk.ReliefStyle.NONE)
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            inner.pack_start(Gtk.Label(label=t(lang, 'cat_' + key)), False, False, 0)
            n = Gtk.Label()
            n.get_style_context().add_class('ff-n')
            inner.pack_start(n, False, False, 0)
            b.add(inner)
            b.count_label = n
            b.connect('toggled', self.on_chip, key)
            self.chips.pack_start(b, False, False, 0)
            self.chip_buttons[key] = b
        self.scope_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        self.chips.pack_start(self.scope_sep, False, False, 4)
        self.scope_buttons = []
        for _ in range(2):
            b = Gtk.ToggleButton()
            b.get_style_context().add_class('ff-chip')
            b.set_relief(Gtk.ReliefStyle.NONE)
            b.set_image(Gtk.Image.new_from_icon_name('folder-symbolic', Gtk.IconSize.MENU))
            b.set_always_show_image(True)
            b.connect('toggled', self.on_scope_chip)
            self.chips.pack_start(b, False, False, 0)
            self.scope_buttons.append(b)
        self.sortbtn = Gtk.MenuButton()
        self.sortbtn.set_relief(Gtk.ReliefStyle.NONE)
        sort_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sort_box.pack_start(Gtk.Image.new_from_icon_name('view-sort-descending-symbolic', Gtk.IconSize.MENU),
                            False, False, 0)
        self.sort_label = Gtk.Label()
        sort_box.pack_start(self.sort_label, False, False, 0)
        sort_box.pack_start(Gtk.Image.new_from_icon_name('pan-down-symbolic', Gtk.IconSize.MENU), False, False, 0)
        self.sortbtn.add(sort_box)
        self.sortbtn.get_accessible().set_name(t(lang, 'aria_sort'))
        self.sortbtn.set_popover(self.build_sort_menu())
        fb.pack_end(self.sortbtn, False, False, 0)
        box.pack_start(fb, False, False, 0)

        row = self.list_area = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        box.pack_start(row, True, True, 0)

        # icon name, name, folder, size, time, tooltip (Pango markup), similar-version tag,
        # name over folder (markup), size over time (markup)
        self.store = Gtk.ListStore(str, str, str, str, str, str, str, str, str, bool)
        tv = self.tree = Gtk.TreeView(model=self.store)
        tv.set_has_tooltip(True)
        tv.connect('query-tooltip', self.on_query_tooltip)
        tv.set_enable_search(False)
        tv.set_headers_visible(False)
        tv.set_fixed_height_mode(True)
        tv.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        tv.set_vexpand(True)
        tv.set_hexpand(True)
        tv.get_accessible().set_name(t(lang, 'aria_results'))
        col = self.row_col = Gtk.TreeViewColumn()
        col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        col.set_expand(True)
        icon = self.icon_cell = Gtk.CellRendererPixbuf()
        icon.set_padding(8, 0)
        icon.set_property('stock-size', Gtk.IconSize.LARGE_TOOLBAR)
        col.pack_start(icon, False)
        col.add_attribute(icon, 'icon-name', 0)
        col.add_attribute(icon, 'sensitive', COL_LIVE)
        main = self.main_cell = Gtk.CellRendererText()
        main.set_property('ellipsize', Pango.EllipsizeMode.END)
        main.set_property('yalign', 0.5)
        col.pack_start(main, True)
        col.add_attribute(main, 'markup', COL_MAIN)
        col.add_attribute(main, 'sensitive', COL_LIVE)
        meta_col = self.meta_col = Gtk.TreeViewColumn()
        meta_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        meta_col.set_fixed_width(META_WIDTH)
        meta = self.meta_cell = Gtk.CellRendererText()
        meta.set_property('xalign', 1.0)
        meta.set_property('yalign', 0.5)
        meta.set_property('alignment', Pango.Alignment.RIGHT)
        meta.set_padding(10, 0)
        meta_col.pack_start(meta, True)
        meta_col.add_attribute(meta, 'markup', COL_META)
        meta_col.add_attribute(meta, 'sensitive', COL_LIVE)
        tv.append_column(col)
        tv.append_column(meta_col)
        tv.connect('style-updated', lambda *_: self.on_style())
        tv.connect('scroll-event', self.on_scroll)
        tv.connect('key-press-event', self.on_tree_key)
        tv.connect('button-press-event', self.on_button)
        tv.connect('button-release-event', self.on_button_release)
        tv.connect('drag-begin', lambda *_: setattr(self, 'pending_collapse', None))
        tv.connect('row-activated', lambda *_: self.open_current())
        tv.get_selection().connect('changed', self.on_selection_changed)
        tv.enable_model_drag_source(Gdk.ModifierType.BUTTON1_MASK, [], Gdk.DragAction.COPY)
        tv.drag_source_add_uri_targets()
        tv.drag_source_add_text_targets()
        tv.connect('drag-data-get', self.on_drag_data_get)
        theme = Gtk.IconTheme.get_default()
        self.type_icons = {k: next((n for n in names if theme.has_icon(n)), names[-1]) for k, names in TYPE_ICONS.items()}

        self.adj = Gtk.Adjustment(value=0, lower=0, upper=0, step_increment=1, page_increment=10, page_size=1)
        self.adj.connect('value-changed', self.on_adj)
        self.scrollbar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.adj)
        # EXTERNAL: the tree may be shorter than its rows; the store never holds more than fit
        self.sw = Gtk.ScrolledWindow()
        self.sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        self.sw.add(tv)
        self.sw.connect('size-allocate', self.on_area_allocate)
        over = Gtk.Overlay()
        over.add(self.sw)
        self.empty = self.build_empty()
        over.add_overlay(self.empty)
        over.set_overlay_pass_through(self.empty, False)
        row.pack_start(over, True, True, 0)
        row.pack_start(self.scrollbar, False, False, 0)
        self.preview = self.build_preview()
        row.pack_start(self.preview, False, False, 0)

        bar = self.bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bar.get_style_context().add_class('ff-statusbar')
        self.status = Gtk.Label(xalign=0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_selectable(False)
        self.hints = Gtk.Label()
        self.hints.get_style_context().add_class('dim-label')
        self.hints.set_ellipsize(Pango.EllipsizeMode.END)
        self.hints.set_no_show_all(True)
        self.hints.set_text('   '.join('%s %s' % pair for pair in (
            ('↑↓', t(lang, 'keys_select')), ('Enter', t(lang, 'open')),
            (self.key_label('locate') or 'Ctrl+Enter', t(lang, 'locate')), ('?', t(lang, 'help')))))
        self.dot = Gtk.Label(label='●')
        self.dot.get_style_context().add_class('ff-dot')
        self.dot.get_accessible().set_name('')
        self.state = Gtk.Label(xalign=1)
        self.state.set_ellipsize(Pango.EllipsizeMode.START)
        bar.pack_start(self.status, False, True, 0)
        self.status_btn = Gtk.Button()
        self.status_btn.set_relief(Gtk.ReliefStyle.NONE)
        self.status_btn.set_no_show_all(True)
        self.status_btn.set_valign(Gtk.Align.CENTER)
        self.status_btn.connect('clicked', self.on_status_button)
        bar.pack_start(self.status_btn, False, False, 0)
        bar.set_center_widget(self.hints)
        bar.pack_end(self.state, False, True, 0)
        bar.pack_end(self.dot, False, False, 0)
        box.pack_start(bar, False, False, 0)

        self.menu = Gtk.Menu()
        self.menu_items = {}
        for entry in (('open', 'open', self.open_current), ('locate', 'open_folder', self.open_folder),
                      ('copy_path', 'copy_path', self.copy_path), ('copy_file', 'copy_file', self.copy_file),
                      ('cut', 'cut', self.cut), ('copy_md', 'copy_md', self.copy_md),
                      ('save_md', 'save_md', self.save_md), ('paste', 'paste', self.paste), None,
                      ('select_all', 'select_all', self.select_all), ('select_none', 'select_none', self.select_none),
                      None, ('trash', 'trash', self.trash), None,
                      ('exclude', 'exclude_parent', self.exclude_current),
                      ('jump', 'jump_newest', self.jump_to_newest), None,
                      ('rescan', 'rescan', self.rescan)):
            # groups: open, copy, paste / select / trash / this folder, versions / the whole index
            if entry is None:
                self.menu.append(Gtk.SeparatorMenuItem())
                continue
            key, label, cb = entry
            item = Gtk.MenuItem(label=t(lang, label))
            item.connect('activate', lambda _i, f=cb: f())
            self.menu.append(item)
            self.menu_items[key] = item
        self.jump_item, self.exclude_item = self.menu_items['jump'], self.menu_items['exclude']
        self.menu.show_all()
        self.menu.connect('deactivate', lambda *_: GLib.idle_add(self.update_opacity))

        w.connect('delete-event', self.on_delete)
        w.connect('selection-clear-event', self.on_clipboard_lost)
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.clip_signal = clip.connect('owner-change', lambda *_: self.check_paste_ready())
        w.connect('destroy', lambda *_: clip.disconnect(self.clip_signal))
        w.connect('destroy', lambda *_: setattr(self, 'closed', True))
        self.accel = None
        self.apply_keys(self.keys)
        self.update_sort_label()
        w.show_all()
        self.expanded = None
        self.on_style()
        self.apply_layout()
        self.update_preview()
        self.check_paste_ready()
        self.entry.grab_focus()

    def build_more_menu(self):
        """The "more" menu beside the settings: shortcuts, appearance, fold, rescan, about."""
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        for side in ('start', 'end', 'top', 'bottom'):
            getattr(box, 'set_margin_' + side)(6)
        self.more_items = {}
        for key, label, cb in (('keys', 'more_keys', self.open_keys), ('theme', 'more_theme', self.toggle_theme),
                               ('fade', 'more_fade', self.toggle_fade),
                               ('fold', 'more_fold', self.toggle_fold), ('rescan', 'rescan', self.rescan),
                               ('about', 'more_about', self.show_about)):
            b = Gtk.ModelButton(text=t(self.lang, label))
            if key == 'fade':
                b.set_property('role', Gtk.ButtonRole.CHECK)
            b.connect('clicked', lambda _b, f=cb: (pop.popdown(), f()))
            box.pack_start(b, False, False, 0)
            self.more_items[key] = b
        box.show_all()
        pop.add(box)

        def on_show(*_):
            self.more_items['fold'].set_property(
                'text', t(self.lang, 'more_unfold' if not self.expanded and self.entry.get_text() else 'more_fold'))
            self.more_items['fade'].set_property('active', self.fade_on())
        pop.connect('show', on_show)
        return pop

    def build_sort_menu(self):
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        for side in ('start', 'end', 'top', 'bottom'):
            getattr(box, 'set_margin_' + side)(6)
        self.sort_items = []
        for i, label in enumerate(core.sort_labels(self.lang)):
            b = Gtk.ModelButton(text=label, role=Gtk.ButtonRole.RADIO)
            b.connect('clicked', lambda _b, k=i: (pop.popdown(), self.set_sort(*core.SORT_CHOICES[k])))
            box.pack_start(b, False, False, 0)
            self.sort_items.append(b)
        box.show_all()
        pop.add(box)
        return pop

    def build_empty(self):
        """What the list area shows without rows: a start hint, no match, or loading."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.START)
        box.set_margin_top(48)
        box.set_margin_start(24)
        box.set_margin_end(24)
        box.set_no_show_all(True)
        self.empty_icon = Gtk.Image()
        self.empty_icon.set_pixel_size(48)
        self.empty_spinner = Gtk.Spinner()
        self.empty_title = Gtk.Label()
        self.empty_title.get_style_context().add_class('ff-empty-title')
        self.empty_title.set_line_wrap(True)
        self.empty_title.set_justify(Gtk.Justification.CENTER)
        self.empty_text = Gtk.Label()
        self.empty_text.set_line_wrap(True)
        self.empty_text.set_max_width_chars(46)
        self.empty_text.set_justify(Gtk.Justification.CENTER)
        self.empty_text.get_style_context().add_class('dim-label')
        self.empty_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.empty_buttons.set_halign(Gtk.Align.CENTER)
        for widget in (self.empty_icon, self.empty_spinner, self.empty_title, self.empty_text, self.empty_buttons):
            box.pack_start(widget, False, False, 0)
            widget.show()
        return box

    def build_preview(self):
        """The details of the selected row and its actions; the index state without one."""
        lang = self.lang
        outer = Gtk.ScrolledWindow()
        outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        outer.set_min_content_width(PREVIEW_WIDTH)
        outer.set_max_content_width(PREVIEW_WIDTH)
        outer.set_propagate_natural_width(True)
        outer.set_hexpand(False)        # the labels inside expand; the panel keeps its width
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.get_style_context().add_class('ff-preview')
        panel.get_accessible().set_name(t(lang, 'aria_preview'))
        outer.add(panel)

        info = self.pv_index = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.pv_index_values = {}
        for r, key in enumerate(('pv_index_entries', 'pv_index_folders', 'pv_index_watch')):
            info.attach(Gtk.Label(label=t(lang, key), xalign=0, hexpand=True), 0, r, 1, 1)
            v = self.pv_index_values[key] = Gtk.Label(xalign=1)
            v.set_line_wrap(True)
            info.attach(v, 1, r, 1, 1)
        self.pv_index_tip = Gtk.Label(xalign=0)
        self.pv_index_tip.set_line_wrap(True)
        self.pv_index_tip.get_style_context().add_class('dim-label')
        info.attach(self.pv_index_tip, 0, 3, 2, 1)
        panel.pack_start(info, False, False, 0)

        item = self.pv_item = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.pv_icon = Gtk.Image()
        self.pv_icon.set_pixel_size(40)
        self.pv_icon.set_valign(Gtk.Align.START)
        head.pack_start(self.pv_icon, False, False, 0)
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.pv_name = Gtk.Label(xalign=0)
        self.pv_name.get_style_context().add_class('ff-preview-name')
        self.pv_name.set_line_wrap(True)
        self.pv_name.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.pv_name.set_lines(3)
        self.pv_name.set_ellipsize(Pango.EllipsizeMode.END)
        self.pv_name.set_max_width_chars(28)
        self.pv_kind = Gtk.Label(xalign=0)
        self.pv_kind.get_style_context().add_class('dim-label')
        names.pack_start(self.pv_name, False, False, 0)
        names.pack_start(self.pv_kind, False, False, 0)
        head.pack_start(names, True, True, 0)
        item.pack_start(head, False, False, 0)
        path_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.pv_path = Gtk.Entry()
        self.pv_path.set_editable(False)
        self.pv_path.set_can_focus(True)
        self.pv_path.get_accessible().set_name(t(lang, 'pv_hit_path'))
        path_row.pack_start(self.pv_path, True, True, 0)
        b = Gtk.Button.new_from_icon_name('edit-copy-symbolic', Gtk.IconSize.BUTTON)
        b.set_tooltip_text(t(lang, 'copy_path'))
        b.get_accessible().set_name(t(lang, 'copy_path'))
        b.connect('clicked', lambda *_: self.copy_path())
        path_row.pack_start(b, False, False, 0)
        item.pack_start(path_row, False, False, 0)
        grid = Gtk.Grid(column_spacing=14, row_spacing=6)
        self.pv_values = {}
        for r, key in enumerate(('pv_size', 'pv_modified', 'pv_type', 'pv_hit')):
            lab = Gtk.Label(label=t(lang, key), xalign=0)
            lab.get_style_context().add_class('dim-label')
            grid.attach(lab, 0, r, 1, 1)
            v = self.pv_values[key] = Gtk.Label(xalign=0, hexpand=True)
            v.set_line_wrap(True)
            v.set_selectable(True)
            grid.attach(v, 1, r, 1, 1)
        item.pack_start(grid, False, False, 0)
        self.pv_open = Gtk.Button(label=t(lang, 'open'))
        self.pv_open.get_style_context().add_class('suggested-action')
        self.pv_open.connect('clicked', lambda *_: self.open_current())
        item.pack_start(self.pv_open, False, False, 0)
        acts = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        self.pv_buttons = {}
        for i, (label, cb) in enumerate((('open_folder', self.open_folder), ('copy_path', self.copy_path),
                                         ('copy_file', self.copy_file), ('cut', self.cut),
                                         ('copy_md', self.copy_md), ('save_md', self.save_md),
                                         ('paste', self.paste), ('trash', self.trash))):
            b = self.pv_buttons[label] = Gtk.Button(label=t(lang, label))
            b.connect('clicked', lambda _b, f=cb: f())
            acts.attach(b, i % 2, i // 2, 1, 1)
        item.pack_start(acts, False, False, 0)
        self.pv_keys = Gtk.Label(xalign=0)
        self.pv_keys.set_line_wrap(True)
        self.pv_keys.get_style_context().add_class('dim-label')
        item.pack_start(Gtk.Separator(), False, False, 4)
        item.pack_start(self.pv_keys, False, False, 0)
        panel.pack_start(item, False, False, 0)

        multi = self.pv_multi = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.pv_multi_title = Gtk.Label(xalign=0)
        self.pv_multi_title.get_style_context().add_class('ff-preview-name')
        self.pv_multi_text = Gtk.Label(xalign=0)
        self.pv_multi_text.set_line_wrap(True)
        self.pv_multi_text.get_style_context().add_class('dim-label')
        multi.pack_start(self.pv_multi_title, False, False, 0)
        multi.pack_start(self.pv_multi_text, False, False, 0)
        b = Gtk.Button(label=t(lang, 'open'))
        b.get_style_context().add_class('suggested-action')
        b.connect('clicked', lambda *_: self.open_current())
        multi.pack_start(b, False, False, 0)
        macts = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        self.pv_multi_buttons = {}
        for i, (label, cb) in enumerate((('open_folder', self.open_folder), ('copy_path', self.copy_path),
                                         ('copy_file', self.copy_file), ('cut', self.cut),
                                         ('copy_md', self.copy_md), ('save_md', self.save_md),
                                         ('trash', self.trash), ('select_none', self.select_none))):
            b = self.pv_multi_buttons[label] = Gtk.Button(label=t(lang, label))
            b.connect('clicked', lambda _b, f=cb: f())
            macts.attach(b, i % 2, i // 2, 1, 1)
        multi.pack_start(macts, False, False, 0)
        panel.pack_start(multi, False, False, 0)
        side = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        side.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
        side.pack_start(outer, False, False, 0)
        side.set_hexpand(False)
        side.show_all()
        side.hide()
        side.set_no_show_all(True)      # shown in a window wide enough (place_preview)
        return side

    def start(self):
        """Load the cache in the background, then rescan and watch."""
        self.index.on_change = self.on_index_change
        self.set_state(t(self.lang, 'loading'))
        self.worker = threading.Thread(target=self._load_and_refresh, args=(self.stop,), name='index', daemon=True)
        self.worker.start()

    def _load_and_refresh(self, stop):
        loaded = self.index.load()
        GLib.idle_add(self.after_load, loaded)
        if stop.is_set():
            return
        self.index.refresh(stop=stop)
        if stop.is_set():
            return
        watching = self.index.start_watching()
        GLib.idle_add(self.after_refresh, watching)

    def after_load(self, loaded):
        if self.closed:
            return False
        self.run_search()
        self.update_state()
        if self.notice:
            text, kind = self.notice
            self.notice = None
            self.pinned = (text, kind)
            self.show_message(text, kind, seconds=None)
            GLib.timeout_add_seconds(NOTICE_SECONDS, self._unpin, text)
        return False

    def _unpin(self, text):
        if self.pinned is not None and self.pinned[0] == text:
            self.pinned = None
            self._clear_message(text)
        return False

    def after_refresh(self, watching):
        if self.closed:
            return False
        self.run_search(keep=True)
        self.update_state()
        if not watching or (self.index.watcher is not None and self.index.watcher.limited):
            GLib.timeout_add_seconds(RESCAN_EVERY, self.periodic_rescan)
        return False

    def periodic_rescan(self):
        if self.stop.is_set():
            return False
        self.start_refresh()
        return True

    def rescan(self):
        """Rescan asked for by the person (F5, the menu): say whether it started."""
        if self.worker is not None and self.worker.is_alive():
            self.show_message(t(self.lang, 'rescan_busy'), 'info')
            return
        self.start_refresh()
        self.show_message(t(self.lang, 'rescan_started'), 'info')

    def start_refresh(self):
        if self.worker is not None and self.worker.is_alive():
            return
        self.worker = threading.Thread(target=self._refresh, args=(self.stop,), name='index', daemon=True)
        self.worker.start()

    def _refresh(self, stop):
        self.index.refresh_and_watch(stop=stop)
        GLib.idle_add(self.after_change)

    # ------------------------------------------------------------ shortcuts

    def matches(self, event, action):
        """True when a key event is the shortcut set for action."""
        accel = self.keys.get(action)
        if not accel:
            return False
        keyval, mods = Gtk.accelerator_parse(accel)
        if not keyval:
            return False
        pressed = Gdk.KEY_Return if event.keyval == Gdk.KEY_KP_Enter else event.keyval
        state = int(event.state) & int(Gtk.accelerator_get_default_mod_mask())
        return Gdk.keyval_to_lower(pressed) == Gdk.keyval_to_lower(keyval) and state == int(mods)

    def apply_keys(self, keys):
        """Use these shortcuts: the window-wide ones go into an accelerator group, the list ones
        are checked in the list's key handler."""
        self.keys = dict(keys)
        if self.accel is not None:
            self.win.remove_accel_group(self.accel)
        self.accel = Gtk.AccelGroup()
        self.win.add_accel_group(self.accel)
        calls = {'settings': self.open_settings, 'rescan': self.rescan, 'focus': self.entry.grab_focus}
        for action, call in calls.items():
            keyval, mods = Gtk.accelerator_parse(self.keys.get(action) or '')
            if keyval:
                self.accel.connect(keyval, mods, 0, lambda *_, f=call: (f(), True)[1])

    def toggle(self):
        """The global shortcut: hide the window when it is in front, else bring it forward with
        the search text selected. A hidden window keeps the index up to date."""
        if self.win.get_visible() and self.window_active():
            self.win.hide()
            return
        self.win.show()
        stamp = Gtk.get_current_event_time()
        if stamp:
            self.win.present_with_time(stamp)
        else:
            self.win.present()
        self.entry.grab_focus()
        self.entry.select_region(0, -1)

    # ------------------------------------------------------------ settings

    def save_config(self, config):
        """Save settings that do not change the index scope (shortcuts)."""
        try:
            config.save()
        except OSError as e:
            log.warning('cannot save %s: %s', config.path, e)
            self.show_message(t(self.lang, 'save_failed', error=e.strerror or e), 'bad')
            return False
        with self.index.lock:
            self.index.config = config
        return True

    def write_hotkey(self, accel):
        """Put the global shortcut into the desktop's custom shortcuts, or remove it."""
        command, _ = toggle_command()
        if self.hotkey.desktop() is None:
            return False
        try:
            if accel:
                self.hotkey.write(accel, command, core.text('app_name', self.lang))
                keyval, mods = Gtk.accelerator_parse(accel)
                label = Gtk.accelerator_get_label(keyval, mods) if keyval else accel
                self.show_message(t(self.lang, 'hotkey_written', key=label), 'ok')
            else:
                self.hotkey.remove()
                self.show_message(t(self.lang, 'hotkey_removed'), 'ok')
            return True
        except OSError as e:
            log.warning('cannot write the system shortcut: %s', e)
            self.show_message(t(self.lang, 'hotkey_failed', error=e, command=command), 'bad', seconds=15)
            return False

    def open_settings(self):
        if self.settings is not None:
            self.settings.dialog.present()
            return self.settings
        self.settings = SettingsDialog(self, self.index.config, self.index.mounts)
        self.settings.dialog.connect('destroy', lambda *_: setattr(self, 'settings', None))
        self.settings.dialog.show_all()
        self.settings.update_problems([])
        return self.settings

    def apply_scope(self, config):
        """Save a new index scope and use it: a scan in progress is stopped first."""
        try:
            config.save()
        except OSError as e:
            log.warning('cannot save %s: %s', config.path, e)
            self.show_message(t(self.lang, 'save_failed', error=e.strerror or e), 'bad')
            return False
        self.pending_scope = config
        self.stop.set()
        self.show_message(t(self.lang, 'applying'), 'info', seconds=None)
        self._start_pending()
        return True

    def _start_pending(self):
        if self.closed or getattr(self, 'pending_scope', None) is None:
            return False
        if self.worker is not None and self.worker.is_alive():
            GLib.timeout_add(100, self._start_pending)
            return False
        config, self.pending_scope = self.pending_scope, None
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._reconfigure, args=(config, self.stop), name='index', daemon=True)
        self.worker.start()
        return False

    def _reconfigure(self, config, stop):
        mode = self.index.reconfigure(config, stop=stop)
        if mode != 'stopped' and self.index.watcher is None:
            self.index.start_watching()
        GLib.idle_add(self.after_reconfigure, mode)

    def after_reconfigure(self, mode):
        if self.closed:
            return False
        self.update_state()
        self.run_search(keep=True)
        if mode != 'stopped':
            self.show_message(t(self.lang, 'applied'), 'ok')
        return False

    def exclude_target(self):
        """The folder that 'exclude' would add for the selected row, or None when it is an
        indexed folder itself (or outside them)."""
        if self.result is None or not 0 <= self.cur < self.count():
            return None, False
        name, folder, size, _ = self.result.row(self.rk(self.cur))
        is_dir = size < 0
        target = os.path.join(folder, name) if is_dir else folder
        roots = self.index.roots()
        if target in roots or not any(core.under(target, r) for r in roots):
            return None, is_dir
        return target, is_dir

    def exclude_current(self):
        target, _ = self.exclude_target()
        if target is None:
            return
        shown = core.display(target)

        def done(ok):
            if not ok:
                return
            c = self.index.config
            roots, exclude = core.tidy_scope(c.roots, c.exclude + [core.to_tilde(target)])
            self.apply_scope(c.with_scope(roots, exclude, c.hidden))

        count = '{:,}'.format(self.index.count_under(target))
        self.confirm(t(self.lang, 'exclude_q', path=shown), t(self.lang, 'exclude_detail', count=count),
                     t(self.lang, 'exclude_btn'), done)

    def confirm(self, text, detail, ok_label, callback):
        """Ask with a modal dialog; callback(True) when ok_label was chosen. Tests replace this."""
        d = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.NONE, text=text)
        if detail.count('\n') > CONFIRM_LINES or len(detail) > CONFIRM_CHARS:
            # a long text (the upgrade report) scrolls instead of growing past the screen
            lab = Gtk.Label(label=detail, xalign=0, yalign=0)
            lab.set_line_wrap(True)
            lab.set_selectable(True)
            lab.set_max_width_chars(70)
            sw = Gtk.ScrolledWindow()
            sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sw.set_propagate_natural_height(True)
            sw.set_max_content_height(CONFIRM_HEIGHT)
            sw.add(lab)
            d.get_message_area().pack_start(sw, True, True, 0)
            self.confirm_scroll = sw
        else:
            d.format_secondary_text(detail)
        d.add_button(t(self.lang, 'cancel'), Gtk.ResponseType.CANCEL)
        d.add_button(ok_label, Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.CANCEL)

        def answer(dialog, response):
            dialog.destroy()
            callback(response == Gtk.ResponseType.OK)

        d.connect('response', answer)
        d.show_all()

    # ------------------------------------------------------------ upgrade in place

    def alert(self, text, detail):
        """An error dialog with one button. Tests replace this."""
        d = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.ERROR,
                              buttons=Gtk.ButtonsType.NONE, text=text)
        d.format_secondary_text(detail)
        d.add_button(t(self.lang, 'ok'), Gtk.ResponseType.OK)
        d.connect('response', lambda dialog, _r: dialog.destroy())
        d.show_all()

    def upgrade_report(self, rep):
        lang = self.lang

        def files(items, total):
            if not items:
                return t(lang, 'upgrade_none')
            text = '、'.join(items[:12]) if lang == 'zh' else ', '.join(items[:12])
            return text + (t(lang, 'upgrade_more', n=total) if total > 12 else '')
        lines = [t(lang, 'upgrade_versions', cur=rep['current'], new=rep['new'], kind=rep['kind_text'])]
        if rep['warning']:
            lines += ['', rep['warning']]
        if rep['notes']:
            lines += ['', t(lang, 'upgrade_notes')]
            for n in rep['notes'][:10]:
                lines += ['%s: %s' % (n['version'], n['text'][:600])]
        lines += ['', t(lang, 'upgrade_keep', files=files(rep['keep'], len(rep['keep']))),
                  t(lang, 'upgrade_extras', files=files(rep['extras'], rep['extras_total'])),
                  '', t(lang, 'upgrade_restart_note')]
        return '\n'.join(lines)

    def set_upgrading(self, on):
        self.upgrading = on
        if self.settings is not None:
            self.settings.refill_upgrade()

    def upgrade_stage(self, key):
        """Called from the worker thread with a stage key of the upgrade module."""
        GLib.idle_add(self.show_message, tool_upgrade.text(self.lang, key), 'info', None)

    def upgrade_from(self, path):
        """Check the chosen release in the background, then ask; the search box stays usable."""
        if self.upgrading or tool_upgrade is None:
            return
        self.set_upgrading(True)
        self.upgrade_stage('stage_check')

        def work():
            rep = tool_upgrade.inspect(TOOL_DIR, path, UPGRADE_MAIN, self.lang)
            GLib.idle_add(self.confirm_upgrade, rep, path)
        threading.Thread(target=work, daemon=True).start()

    def confirm_upgrade(self, rep, path):
        lang = self.lang
        if not rep['ok']:
            self.set_upgrading(False)
            why = t(lang, 'upgrade_refused', why=('；' if lang == 'zh' else '; ').join(rep['errors']))
            self.show_message(why, 'bad', 10)
            self.alert(t(lang, 'upgrade_title'), why)
            return False
        self.message = None
        self.update_status()

        def answer(ok):
            if not ok:
                self.set_upgrading(False)
                return
            threading.Thread(target=self.run_upgrade, args=(path,), daemon=True).start()
        self.confirm(t(lang, 'upgrade_title'), self.upgrade_report(rep), rep['confirm'], answer)
        return False

    def run_upgrade(self, path):
        try:
            res = tool_upgrade.apply(TOOL_DIR, path, UPGRADE_MAIN, self.lang, progress=self.upgrade_stage)
        except tool_upgrade.UpgradeError as e:
            GLib.idle_add(self.upgrade_failed, 'upgrade_failed_title', tool_upgrade.sentence(e.message(self.lang), self.lang))
            return
        GLib.idle_add(self.upgrade_done, res['message'])

    def ask_rollback(self):
        if self.upgrading or tool_upgrade is None:
            return
        info = tool_upgrade.rollback_info(TOOL_DIR)
        if not info['available']:
            return
        self.set_upgrading(True)

        def answer(ok):
            if not ok:
                self.set_upgrading(False)
                return

            def work():
                try:
                    res = tool_upgrade.rollback(TOOL_DIR, self.lang, progress=self.upgrade_stage)
                except tool_upgrade.UpgradeError as e:
                    GLib.idle_add(self.upgrade_failed, 'rollback_failed_title',
                                  tool_upgrade.sentence(e.message(self.lang), self.lang))
                    return
                GLib.idle_add(self.upgrade_done, res['message'])
            threading.Thread(target=work, daemon=True).start()
        self.confirm(t(self.lang, 'rollback_title'), t(self.lang, 'rollback_q', cur=info['current'], prev=info['previous']),
                     t(self.lang, 'rollback_ok', prev=info['previous']), answer)

    def upgrade_failed(self, title_key, why):
        self.set_upgrading(False)
        self.show_message(why, 'bad', 15)
        self.alert(t(self.lang, title_key), why)
        return False

    def upgrade_done(self, message):
        """The folder now holds the other version: close and let main() start it again."""
        self.show_message(message + ' ' + tool_upgrade.text(self.lang, 'restarting'), 'ok', None)
        self.app.restart_after_upgrade = True
        GLib.timeout_add(600, self.restart_now)
        return False

    def restart_now(self):
        self.save_ui_state()
        self.stop.set()
        if self.settings is not None:
            self.settings.dialog.destroy()
        self.win.hide()
        self.quit()
        return False

    def on_index_change(self):
        """From any thread: the index or its progress changed."""
        GLib.idle_add(self.after_change)

    def after_change(self):
        if self.closed:
            return False
        self.update_state()
        if self.index.state == 'scanning':
            return False
        now = time.monotonic()
        if now - self.last_change < CHANGE_THROTTLE:
            if not self.change_pending:
                self.change_pending = True
                GLib.timeout_add(int(CHANGE_THROTTLE * 1000), self._pending_change)
            return False
        self.last_change = now
        self.run_search(keep=True)
        return False

    def _pending_change(self):
        self.change_pending = False
        if self.closed:
            return False
        self.last_change = time.monotonic()
        self.run_search(keep=True)
        return False

    def on_delete(self, *_):
        """Close: remember the interface state, stop a scan in progress; a cache being written
        is finished first."""
        self.save_ui_state()
        self.stop.set()
        self.win.hide()
        w = self.worker
        job = self.job
        if job is not None:
            job[1].set()            # a file operation stops between files; a copy cut short is removed
        if (w is not None and w.is_alive()) or (job is not None and job[0].is_alive()):
            def wait():
                if (w is not None and w.is_alive()) or (job is not None and job[0].is_alive()):
                    return True
                self.quit()
                return False
            GLib.timeout_add(100, wait)
            return True
        self.quit()
        return True

    def quit(self):
        self.index.close()
        self.app.quit()

    # ------------------------------------------------------------ interface state and opacity

    @staticmethod
    def on_wayland():
        return 'wayland' in type(Gdk.Display.get_default()).__name__.lower()

    def can_place(self, x, y):
        """True when a window corner at (x, y) is on a monitor and the desktop lets programs
        place windows (not under Wayland)."""
        if self.on_wayland():
            return False
        display = Gdk.Display.get_default()
        for i in range(display.get_n_monitors()):
            g = display.get_monitor(i).get_geometry()
            if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                return True
        return False

    def on_configure(self, win, _event):
        width, height = win.get_size()
        wide = width >= PREVIEW_MIN_WIDTH
        if wide != self.wide:               # only when the width crosses the line
            self.wide = wide
            GLib.idle_add(self.place_preview)
        self.hints.set_visible(width >= HINTS_MIN_WIDTH)
        if self.maximized:
            return False
        # the folded height is never remembered; only the height with the list shown
        if self.expanded and height >= EXPANDED_MIN:
            self.size = (width, height)
        else:
            self.size = (width, self.size[1])
        return False

    def place_preview(self):
        if not self.closed:
            self.preview.set_visible(bool(self.wide))
        return False

    def on_window_state(self, _win, event):
        maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)
        if maximized != self.maximized:
            self.maximized = maximized
            GLib.idle_add(lambda: (self.closed or self.apply_layout(), False)[1])
        return False

    # ------------------------------------------------------------ folding the list

    def want_expanded(self):
        """The list shows while there is search text (unless folded by hand), and always in a
        maximised window."""
        return (bool(self.entry.get_text()) and not self.folded_by_hand) or self.maximized

    def apply_layout(self):
        """Fold the result list and status bar away under an empty search box, leaving the search
        row alone in a window FOLDED_HEIGHT high, or unfold them to the remembered height; the
        window keeps its width and place."""
        want = self.want_expanded()
        if want != self.expanded:
            self.expanded = want
            self.list_area.set_visible(want)
            self.bar.set_visible(want)
            self.hint.set_visible(not want)
            self.box.set_child_packing(self.top_over, not want, True, 0, Gtk.PackType.START)
            self.top_over.set_valign(Gtk.Align.FILL if want else Gtk.Align.CENTER)
            if not self.maximized:
                self.win.resize(self.size[0], self.size[1] if want else FOLDED_HEIGHT)
        self.update_filterbar()
        self.update_empty()
        self.update_hint()

    def update_hint(self):
        """The text at the right of the search box while folded: a message for a few seconds,
        else the index state; its tooltip has the whole state with the version."""
        if self.expanded:
            self.entry.set_tooltip_text(None)
            return
        ctx = self.hint.get_style_context()
        for c in ('error', 'warning'):
            ctx.remove_class(c)
        if self.message is not None:
            text, kind = self.message
            if kind in ('bad', 'warn'):
                ctx.add_class('error' if kind == 'bad' else 'warning')
        else:
            text = self.hint_state()
        self.hint.set_text(text)
        short = self.placeholder_short()
        self.entry.set_placeholder_text(t(self.lang, 'search_short' if short else 'search'))
        tip = self.state.get_text()
        if short:
            tip = t(self.lang, 'search') + ('\n' + tip if tip else '')
        self.entry.set_tooltip_text(tip or None)

    def placeholder_short(self):
        """True when the whole search hint and the state text at its right would overlap."""
        width = self.entry.get_allocated_width()
        if width <= 1 or not self.hint.get_text():
            return False
        hint_w = self.entry.create_pango_layout(t(self.lang, 'search')).get_pixel_size()[0]
        state_w = self.hint.create_pango_layout(self.hint.get_text()).get_pixel_size()[0]
        return hint_w + state_w + HINT_GAP > width

    def _hint_after_resize(self):
        if not self.closed and not self.expanded:
            self.update_hint()
        return False

    def hint_state(self):
        st = self.index.status()
        if st['state'] == 'scanning':
            dirs, files = st['progress']
            known = len(self.index.base.dirs)
            if known:
                return t(self.lang, 'hint_scanning', pct=min(99, dirs * 100 // known))
            return t(self.lang, 'hint_first', count='{:,}'.format(files))
        if st['state'] == 'empty':
            return t(self.lang, 'loading')
        return t(self.lang, 'hint_entries', count='{:,}'.format(st['entries']))

    def ui_state_now(self):
        st = {'width': self.size[0], 'height': self.size[1], 'maximized': self.maximized,
              'sort': self.sort, 'desc': self.desc}
        if 'dark' in self.ui_state:
            st['dark'] = self.ui_state['dark']
        if self.ui_state.get('fade'):
            st['fade'] = True
        if not self.on_wayland() and not self.maximized:
            st['x'], st['y'] = self.win.get_position()
        return st

    def save_ui_state(self):
        try:
            core.write_private(self.state_path, json.dumps(self.ui_state_now(), indent=2).encode('utf-8'))
        except OSError as e:
            log.warning('cannot write %s: %s', self.state_path, e)

    def composited(self):
        return self.win.get_screen().is_composited()

    def window_active(self):
        return self.win.is_active()

    def own_popup_active(self):
        """The context menu or a dialog of this window is in use."""
        if self.menu.get_visible():
            return True
        return any(top.is_active() and top.get_transient_for() is self.win for top in Gtk.Window.list_toplevels())

    def fade_on(self):
        """The window fades while another program has the focus (off unless turned on)."""
        return bool(self.ui_state.get('fade'))

    def toggle_fade(self):
        self.ui_state['fade'] = not self.fade_on()
        self.save_ui_state()
        self.update_opacity()

    def update_opacity(self):
        """Fade the window while another program has the focus, when turned on; never without a
        compositor."""
        if self.closed:
            return False
        if not self.fade_on():
            Gtk.Widget.set_opacity(self.win, 1.0)
            return False
        if not self.composited():
            if not getattr(self, 'opacity_logged', False):
                log.debug('no compositor; the window stays opaque')
                self.opacity_logged = True
            Gtk.Widget.set_opacity(self.win, 1.0)
            return False
        away = not self.window_active() and not self.own_popup_active()
        Gtk.Widget.set_opacity(self.win, UNFOCUSED_OPACITY if away else 1.0)
        return False

    # ------------------------------------------------------------ search

    def on_search_changed(self, *_):
        if self.result is not None and self.entry.get_text() == self.query:
            return                      # searched already: an action ran the search before the delay ended
        self.pinned = None
        self.folded_by_hand = False
        self.run_search()

    def sync_search(self):
        """Run the search now when the box holds text not searched yet, so that an action right
        after typing works on the new result and not the previous one."""
        if self.entry.get_text() != self.query or self.result is None:
            self.pinned = None
            self.run_search()

    def target_row(self):
        """The selected row for an action, else the first row; -1 without results."""
        self.sync_search()
        if 0 <= self.cur < self.count():
            return self.cur
        if self.count():
            self.scroll_to(0)
            return self.cur
        return -1

    def run_search(self, keep=False):
        """Search for the entry text. keep: stay on the selected path, the scroll position and the
        filters."""
        keep_path = self.current_path() if keep else None
        top = self.top if keep else 0
        text = self.entry.get_text()
        if text != self.query and not keep:
            self.type, self.scope = 'all', ''
        kept = self.save_selection(by_path=True) if keep else None
        self.query = text
        self.searches += 1
        try:
            result = self.index.search(self.query, self.sort, self.desc)
            self.clauses = core.parse_query(self.query, False, self.index.config.match_path())
            if not keep:                # a refresh in place (file changes, another order) keeps a message
                self.message = self.pinned
            self.set_qerror('')
        except core.QueryError as e:
            # the last result stays; the reason shows under the box
            self.set_qerror(str(e))
            self.update_status()
            return
        self.result = result
        self.start_facets()
        self.view = core.build_view(result, self.type, self.scope) if (self.type != 'all' or self.scope) else None
        self.start_versions()
        self.place_rows(keep_path, top, kept)
        self.update_status()

    def place_rows(self, keep_path=None, top=0, kept=None):
        """Show the rows of the view from the top (or keep_path where it is), selecting the first;
        kept: a selection from save_selection() to carry over."""
        n = self.count()
        self.top = max(0, min(top, n - self.rows))
        self.cur = 0 if n else -1
        if keep_path is not None:
            for i in range(self.top, min(n, self.top + self.rows)):
                if self.result.path(self.rk(i)) == keep_path:
                    self.cur = i
                    break
            else:
                self.cur = self.top if n else -1
        self.sel.set_one(self.cur)
        if kept is not None:
            self.restore_selection(kept)
        self.sync_adjustment()
        self.fill()
        self.update_preview()

    def save_selection(self, by_path=False):
        """The selection of several rows, to carry over a change of the result or the filters:
        'all', or the rows as result rows (by_path: as paths); None for one row or a large selection."""
        n = self.count()
        c = self.sel.count()
        if c < 2:
            return None
        if self.sel.is_all(n):
            return 'all'
        if c > KEEP_SELECTED:
            return None
        rows = [self.rk(i) for i in self.sel.rows()]
        return ('paths', {self.result.path(k) for k in rows}) if by_path else ('keys', set(rows))

    def restore_selection(self, kept):
        n = self.count()
        if kept == 'all':
            self.sel.select_all(n)
        elif kept[0] == 'keys':
            if self.view is None:
                rows = [k for k in kept[1] if k < n]
            else:
                rows = []
                for k in kept[1]:
                    i = bisect.bisect_left(self.view, k)
                    if i < n and self.view[i] == k:
                        rows.append(i)
            self.sel.set_rows(rows)
        elif n <= KEEP_SCAN:
            want, rows = kept[1], []
            for i in range(n):
                if self.result.path(self.rk(i)) in want:
                    rows.append(i)
                    if len(rows) == len(want):
                        break
            self.sel.set_rows(rows)
        if self.sel.count() < 2:
            self.sel.set_one(self.cur)
        elif self.cur not in self.sel:
            self.cur = self.sel.first()
        self.sel.anchor = self.cur

    def set_qerror(self, text):
        self.qerror.set_text(text)
        self.qerror_box.set_reveal_child(bool(text))

    def rk(self, i):
        """Row i of the view as a row of the whole result."""
        return i if self.view is None else self.view[i]

    def start_facets(self):
        """Count the rows per type (and the folder suggestions) over the whole result: small
        results at once, others in the background."""
        res = self.result
        self.facets, self.suggest = None, []
        if not self.query:          # nothing to narrow: the filters are not shown
            return
        self.facets = core.facets_of(res)
        if len(res) <= core.SCOPE_SUGGEST_MIN:
            return
        if len(res) <= core.FACETS_SYNC:
            self.suggest = core.scope_suggest_of(res)
            return

        def work():
            got = core.scope_suggest_of(res, stop=lambda: self.result is not res or self.closed)
            GLib.idle_add(done, got)

        def done(got):
            if not self.closed and self.result is res and got is not None:
                self.suggest = got
                self.update_filterbar()
            return False
        threading.Thread(target=work, name='suggest', daemon=True).start()

    def set_filter(self, type_=None, scope=None):
        """Narrow the result to a type or a folder without searching again (the similar-version
        marks stay)."""
        if type_ is not None:
            self.type = type_
        if scope is not None:
            self.scope = scope
            self.type = 'all'
        if self.result is None:
            return
        kept = self.save_selection()
        if kept == 'all':
            kept = None         # all of one view is not all of another
        self.view = core.build_view(self.result, self.type, self.scope)
        self.place_rows(kept=kept)
        self.update_status()

    def on_chip(self, button, key):
        if self.syncing:
            return
        if button.get_active():
            self.set_filter(type_=key)
        else:
            self.set_filter(type_='all')
        self.entry.grab_focus_without_selecting()

    def on_scope_chip(self, button):
        if self.syncing:
            return
        self.set_filter(scope=button.folder if button.get_active() else '')
        self.entry.grab_focus_without_selecting()

    def update_filterbar(self):
        """Show the filters while there are results to narrow; their counts from the whole result."""
        show = bool(self.expanded and self.result is not None and self.query
                    and (len(self.result) or self.type != 'all' or self.scope))
        self.filterbar.set_visible(show)
        if not show:
            return
        sig = (id(self.result), self.type, self.scope, None if self.facets is None else tuple(self.facets.items()),
               tuple(self.suggest))
        if sig == self.chips_sig:
            return
        self.chips_sig = sig
        self.syncing = True
        try:
            for key, b in self.chip_buttons.items():
                n = None if self.facets is None else self.facets.get(key, 0)
                b.count_label.set_text('' if n is None else '{:,}'.format(n))
                b.set_active(self.type == key)
                b.set_sensitive(key == 'all' or n is None or n > 0 or self.type == key)
                b.set_visible(key != 'other' or bool(n))
                b.get_accessible().set_name('%s %s' % (t(self.lang, 'cat_' + key), '' if n is None else n))
            scopes = [(self.scope, None)] if self.scope else list(self.suggest)
            for i, b in enumerate(self.scope_buttons):
                if i < len(scopes):
                    folder, n = scopes[i]
                    shown = core.short_dir(core.display(folder))
                    b.folder = folder
                    b.set_label('%s ×' % shown if n is None else '%s  %s' % (shown, '{:,}'.format(n)))
                    b.set_tooltip_text(core.display(folder))
                    b.set_active(n is None)
                    b.show()
                else:
                    b.hide()
            self.scope_sep.set_visible(bool(scopes))
        finally:
            self.syncing = False

    def set_sort(self, sort, desc):
        self.sort, self.desc = sort, desc
        self.update_sort_label()
        self.run_search(keep=True)

    def update_sort_label(self):
        labels = core.sort_labels(self.lang)
        k = next((i for i, c in enumerate(core.SORT_CHOICES) if c == (self.sort, self.desc)), None)
        self.sort_label.set_text(labels[k] if k is not None else labels[0])
        for i, b in enumerate(getattr(self, 'sort_items', ())):
            b.set_property('active', i == k)

    def start_versions(self):
        """Group similar versions in the result: small results at once, others in the background
        (the marks appear when done; a newer search makes the work stop)."""
        res = self.result
        self.versions = None
        if res is None:
            return
        if len(res) <= VERSIONS_SYNC or len(res) > core.VERSION_GROUP_LIMIT:
            self.versions = core.VersionGroups(res)
            return

        def work():
            groups = core.VersionGroups(res, stop=lambda: self.result is not res or self.closed)
            GLib.idle_add(done, groups)

        def done(groups):
            if not self.closed and self.result is res and not groups.skipped:
                self.versions = groups
                self.fill()
            return False
        threading.Thread(target=work, name='versions', daemon=True).start()

    def jump_to_newest(self):
        if self.versions is None or self.cur < 0:
            return
        k = self.versions.newest(self.rk(self.cur))
        if k is None:
            return
        if self.view is not None:
            i = bisect.bisect_left(self.view, k)
            if i >= len(self.view) or self.view[i] != k:      # filtered out: show every row first
                self.type, self.scope = 'all', ''
                self.view = None
                self.sync_adjustment()
                self.update_filterbar()
                self.update_status()
            else:
                k = i
        self.scroll_to(k)

    def count(self):
        """Rows in the view."""
        if self.result is None:
            return 0
        return len(self.result) if self.view is None else len(self.view)

    def measure_row_height(self):
        """Height of a row as drawn: two lines of text in ROW_HEIGHT, taller with a large font."""
        if len(self.store) and self.tree.get_realized():
            h = self.tree.get_background_area(Gtk.TreePath.new_first(), self.row_col).height
            if h > 0:
                return h, True
        _x, _y, _w, h = self.row_col.cell_get_size()
        return max(h, ROW_HEIGHT), False

    def on_style(self):
        """The theme or font changed: pad the rows to ROW_HEIGHT and pick the highlight colours."""
        if self.closed:
            return
        layout = self.tree.create_pango_layout('Ag')
        line = layout.get_pixel_size()[1]
        two = line + int(line * 0.86) + 2
        pad = max(2, (ROW_HEIGHT - two) // 2)
        self.main_cell.set_padding(2, pad)
        self.meta_cell.set_padding(10, pad)
        color = self.tree.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        dark = (0.299 * color.red + 0.587 * color.green + 0.114 * color.blue) > 0.5     # light text: a dark theme
        marks = MARKS['dark' if dark else 'light']
        if marks != self.marks:
            self.marks = marks
            self.fill()
        self.row_height = 0
        GLib.idle_add(lambda: (self.closed or self.update_rows(), False)[1])

    def on_area_allocate(self, _sw, alloc):
        self.area_height = alloc.height
        self.update_rows()

    def update_rows(self):
        if self.closed:
            return
        h, exact = self.measure_row_height()
        if exact:
            self.row_height = h
        h = self.row_height or h
        rows = max(1, getattr(self, 'area_height', 0) // h)
        if rows != self.rows:
            self.rows = rows
            GLib.idle_add(self._after_resize)

    def _after_resize(self):
        if self.closed:
            return False
        n = self.count()
        self.top = max(0, min(self.top, n - self.rows))
        self.sync_adjustment()
        self.fill()
        return False

    def sync_adjustment(self):
        n = self.count()
        self.filling = True
        self.adj.configure(self.top, 0, max(n, 1), 1, max(1, self.rows - 1), min(max(n, 1), self.rows))
        self.filling = False
        self.scrollbar.set_visible(n > self.rows)

    def on_adj(self, adj):
        if self.filling:
            return
        top = int(round(adj.get_value()))
        if top != self.top:
            self.top = top
            self.fill()

    def fill(self):
        """Put the visible rows of the view into the store."""
        if self.closed:
            return
        res = self.result
        n = self.count()
        end = min(n, self.top + self.rows)
        self.filling = True
        try:
            store = self.store
            want = end - self.top
            while len(store) > want:
                store.remove(store.get_iter(len(store) - 1))
            lang, clauses, marks, now = self.lang, self.clauses, self.marks, time.time()
            cut = self.cut_paths
            for j, i in enumerate(range(self.top, end)):
                k = self.rk(i)
                name, folder, size, mtime = res.row(k)
                mark = self.versions.mark(k) if self.versions is not None else None
                tag = t(lang, 'ver_' + mark) if mark else ''
                shown_name, shown_dir = core.display(name), core.display(folder)
                folder_kind = size < 0
                kind = 'folder' if folder_kind else core.category(shown_name)
                size_text = core.text('pv_kind_folder', lang) if folder_kind else core.human_size(size)
                short_time = core.human_time_short(mtime, now, lang)
                values = [self.type_icons.get(kind, self.type_icons['other']), shown_name, shown_dir,
                          core.human_size(size), core.human_time(mtime), self.tooltip(k, name, folder), tag,
                          row_markup(shown_name, core.short_dir(shown_dir), clauses, tag, marks, lang),
                          meta_markup(size_text, short_time),
                          not cut or res.path(k) not in cut]
                if j < len(store):
                    store.set_row(store.get_iter(j), values)
                else:
                    store.append(values)
            if want and not self.row_height:
                GLib.idle_add(lambda: (self.closed or self.update_rows(), False)[1])
            self.sync_tree_selection(end)
        finally:
            self.filling = False

    def sync_tree_selection(self, end=None):
        """Show the selection of the visible rows in the tree (the selection itself is self.sel)."""
        if end is None:
            end = min(self.count(), self.top + self.rows)
        filling, self.filling = self.filling, True
        try:
            sel = self.tree.get_selection()
            if self.top <= self.cur < end:
                self.tree.set_cursor(Gtk.TreePath.new_from_indices([self.cur - self.top]), None, False)
            sel.unselect_all()
            for i in range(self.top, min(end, self.top + len(self.store))):
                if i in self.sel:
                    sel.select_path(Gtk.TreePath.new_from_indices([i - self.top]))
        finally:
            self.filling = filling

    def tooltip(self, k, name, folder):
        """Tooltip of result row k: the full path and time, and for a similar version the size of
        its group and the newest one; escaped for Pango markup."""
        res = self.result
        text = core.display(os.path.join(folder, name)) + '\n' + core.human_time(res.row(k)[3])
        v = self.versions
        if v is not None and v.mark(k):
            text += '\n' + t(self.lang, 'ver_tip', count=v.size(k), path=core.display(res.path(v.newest(k))))
        return GLib.markup_escape_text(text, -1)

    def on_query_tooltip(self, tv, x, y, keyboard, tooltip):
        ok, _bx, _by, _model, path, _it = tv.get_tooltip_context(x, y, keyboard)
        if not ok or path is None:
            return False
        j = path.get_indices()[0]
        if not 0 <= j < len(self.store):
            return False
        tooltip.set_markup(self.store[j][COL_TIP])
        tv.set_tooltip_row(tooltip, path)
        return True

    def scroll_to(self, k, select='one'):
        """Make row k of the view visible and the focused row. select: 'one' selects it alone,
        'extend' selects the rows from the anchor to it, 'keep' leaves the selection."""
        n = self.count()
        if n == 0:
            return
        k = max(0, min(n - 1, k))
        self.cur = k
        if select == 'one':
            self.sel.set_one(k)
        elif select == 'extend':
            if self.sel.anchor < 0 or self.sel.anchor >= n:
                self.sel.anchor = k
            self.sel.set_range(self.sel.anchor, k)
        if k < self.top:
            self.top = k
        elif k >= self.top + self.rows:
            self.top = k - self.rows + 1
        self.filling = True
        self.adj.set_value(self.top)
        self.filling = False
        self.fill()
        self.update_preview()
        self.update_status()

    def on_scroll(self, _tv, event):
        ok, dx, dy = event.get_scroll_deltas()
        if ok and dy:
            delta = int(round(dy * WHEEL_ROWS)) or (1 if dy > 0 else -1)
        elif event.direction == Gdk.ScrollDirection.UP:
            delta = -WHEEL_ROWS
        elif event.direction == Gdk.ScrollDirection.DOWN:
            delta = WHEEL_ROWS
        else:
            return False
        self.adj.set_value(max(0, min(self.adj.get_upper() - self.adj.get_page_size(), self.top + delta)))
        return True

    def on_selection_changed(self, _sel):
        """The tree changed its selection by itself (a click it handled too): show self.sel again."""
        if self.filling or self.resync_id is not None:
            return

        def resync():
            self.resync_id = None
            if not self.closed:
                self.sync_tree_selection()
            return False
        self.resync_id = GLib.idle_add(resync)

    def selected_paths(self):
        """Paths of the selected rows in view order, or of the focused row alone."""
        if self.result is None:
            return []
        if self.sel.count() >= 2:
            return [self.result.path(self.rk(i)) for i in self.sel.rows()]
        p = self.current_path()
        return [p] if p is not None else []

    def target_paths(self):
        """The paths an action works on: the selected rows, else the focused or first row."""
        self.sync_search()
        if self.sel.count() >= 2:
            return self.selected_paths()
        return [self.current_path()] if self.target_row() >= 0 else []

    def select_all(self):
        n = self.count()
        if not n:
            return
        self.sel.select_all(n)
        self.sel.anchor = max(self.cur, 0)
        self.fill()
        self.update_preview()
        self.update_status()

    def select_none(self):
        """Keep only the focused row selected."""
        self.sel.set_one(self.cur)
        self.fill()
        self.update_preview()
        self.update_status()

    def current_path(self):
        if self.result is not None and 0 <= self.cur < self.count():
            return self.result.path(self.rk(self.cur))
        return None

    def on_entry_key(self, _entry, event):
        key = event.keyval
        if key == Gdk.KEY_Escape:
            if self.entry.get_text():
                self.entry.set_text('')
            elif self.keys.get('toggle'):
                self.hide_window()          # the global shortcut brings it back at once
            else:
                self.on_delete()
            return True
        if key in (Gdk.KEY_Down, Gdk.KEY_Page_Down, Gdk.KEY_Up, Gdk.KEY_Page_Up):
            self.sync_search()
            if self.count():
                page = max(1, self.rows - 1)
                step = {Gdk.KEY_Down: 1, Gdk.KEY_Page_Down: page, Gdk.KEY_Up: -1, Gdk.KEY_Page_Up: -page}[key]
                extend = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
                self.scroll_to(max(self.cur, 0) + step if self.cur >= 0 else 0, 'extend' if extend else 'one')
                return True
            return False
        if key == Gdk.KEY_question and not self.entry.get_text():
            self.open_keys()
            return True
        if key == Gdk.KEY_Menu or (event.state & Gdk.ModifierType.SHIFT_MASK and key == Gdk.KEY_F10):
            if self.count():
                self.popup_menu(None)
                return True
        for action in LIST_KEYS:
            if action in LIST_ONLY_KEYS or typing_key(self.keys.get(action)):
                continue                    # Ctrl+V pastes text and Delete deletes it in the box
            if self.matches(event, action):
                if action in COPY_KEYS and self.entry.get_selection_bounds():
                    return False            # copy or cut the text selected in the box
                self.list_actions()[action]()
                return True
        return False

    def list_actions(self):
        return {'locate': self.open_folder, 'open': self.open_current, 'copy_file': self.copy_file,
                'copy_path': self.copy_path, 'cut': self.cut, 'paste': self.paste, 'copy_md': self.copy_md,
                'trash': self.trash}

    def hide_window(self):
        """Hide instead of closing: the index stays in memory and up to date."""
        self.save_ui_state()
        self.win.hide()

    def on_tree_key(self, _tv, event):
        key = event.keyval
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        page = max(1, self.rows - 1)
        moves = {Gdk.KEY_Up: -1, Gdk.KEY_Down: 1, Gdk.KEY_Page_Up: -page, Gdk.KEY_Page_Down: page}
        how = 'extend' if shift else 'keep' if ctrl else 'one'
        if key in moves:
            if key == Gdk.KEY_Up and self.cur <= 0 and how == 'one':
                self.entry.grab_focus()
                return True
            self.scroll_to(max(self.cur, 0) + moves[key], how)
            return True
        if key == Gdk.KEY_Home:
            self.scroll_to(0, how)
            return True
        if key == Gdk.KEY_End:
            self.scroll_to(self.count() - 1, how)
            return True
        if ctrl and not shift and key in (Gdk.KEY_a, Gdk.KEY_A):
            self.select_all()
            return True
        if ctrl and key == Gdk.KEY_space and self.cur >= 0:
            self.sel.toggle(self.cur)
            self.fill()
            self.update_preview()
            self.update_status()
            return True
        actions = self.list_actions()
        for action in LIST_KEYS:
            if self.matches(event, action):
                actions[action]()
                return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not ctrl:
            self.open_current()
            return True
        if key == Gdk.KEY_Menu or (shift and key == Gdk.KEY_F10):
            self.popup_menu(None)
            return True
        if key == Gdk.KEY_Escape:
            self.entry.grab_focus()
            return True
        if key == Gdk.KEY_question:
            self.open_keys()
            return True
        uni = Gdk.keyval_to_unicode(key)
        if uni and not ctrl and chr(uni).isprintable():
            self.entry.grab_focus_without_selecting()
            pos = self.entry.insert_text(chr(uni), self.entry.get_text_length())
            self.entry.set_position(pos if isinstance(pos, int) else -1)
            return True
        return False

    def on_button(self, tv, event):
        """Clicks change self.sel (Ctrl adds or removes a row, Shift selects from the anchor); the
        press still goes on to the tree, which starts a drag of the selected rows."""
        hit = tv.get_path_at_pos(int(event.x), int(event.y))
        if hit is None:
            return False
        k = self.top + hit[0].get_indices()[0]
        self.pending_collapse = None
        if event.button == 3:
            if k not in self.sel:
                self.sel.set_one(k)
            self.cur = k
            self.fill()
            self.update_preview()
            self.update_status()
            self.popup_menu(event)
            return True
        if event.type == Gdk.EventType._2BUTTON_PRESS and event.button == 1:
            self.cur = k
            self.sel.set_one(k)
            self.fill()
            self.open_current()
            return True
        if event.button != 1 or event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            self.sel.toggle(k)
        elif event.state & Gdk.ModifierType.SHIFT_MASK:
            if self.sel.anchor < 0:
                self.sel.anchor = max(self.cur, 0)
            self.sel.set_range(self.sel.anchor, k)
        elif self.sel.count() >= 2 and k in self.sel:
            self.pending_collapse = k       # a drag takes all of them; a plain click only this one
        else:
            self.sel.set_one(k)
        self.cur = k
        self.fill()
        self.update_preview()
        self.update_status()
        return False

    def on_button_release(self, _tv, event):
        k, self.pending_collapse = self.pending_collapse, None
        if k is not None and event.button == 1 and k < self.count():
            self.sel.set_one(k)
            self.cur = k
            self.fill()
            self.update_preview()
            self.update_status()
        return False

    def popup_menu(self, event):
        if self.cur < 0:
            return
        raw = self.rk(self.cur)
        self.jump_item.set_visible(self.versions is not None and self.versions.mark(raw) == 'older')
        target, is_dir = self.exclude_target()
        self.exclude_item.set_label(t(self.lang, 'exclude_this' if is_dir else 'exclude_parent'))
        self.exclude_item.set_sensitive(target is not None)
        self.exclude_item.set_tooltip_text(None if target is not None else t(self.lang, 'exclude_root'))
        self.menu_items['rescan'].set_sensitive(self.index.state != 'scanning')
        many = self.sel.count() >= 2
        self.menu_items['select_none'].set_visible(many)
        self.menu_items['select_all'].set_visible(not self.sel.is_all(self.count()))
        folder = self.paste_folder()
        self.menu_items['paste'].set_visible(self.paste_ready and folder is not None)
        if folder is not None:
            self.menu_items['paste'].set_label(t(self.lang, 'paste_into', name=core.display(os.path.basename(folder)
                                                                                         or folder)))
        for key, action in (('open', 'open'), ('locate', 'locate'), ('copy_path', 'copy_path'),
                            ('copy_file', 'copy_file'), ('cut', 'cut'), ('copy_md', 'copy_md'), ('paste', 'paste'),
                            ('trash', 'trash'), ('rescan', 'rescan')):
            accel = 'Return' if key == 'open' and not self.keys.get('open') else self.keys.get(action)
            keyval, mods = Gtk.accelerator_parse(accel or '')
            child = self.menu_items[key].get_child()
            if isinstance(child, Gtk.AccelLabel):
                child.set_accel(keyval, mods)
        if event is not None:
            self.menu.popup_at_pointer(event)
            return
        rect = None
        if self.top <= self.cur < self.top + len(self.store):
            rect = self.tree.get_cell_area(Gtk.TreePath.new_from_indices([self.cur - self.top]), self.row_col)
        if rect is not None and rect.height > 0:
            # below the selected row, at the left of its name (bin window coordinates)
            rect.x, rect.width = rect.x + 24, 1
            self.menu.popup_at_rect(self.tree.get_bin_window(), rect, Gdk.Gravity.SOUTH_WEST,
                                    Gdk.Gravity.NORTH_WEST, None)
        else:
            self.menu.popup_at_widget(self.tree, Gdk.Gravity.CENTER, Gdk.Gravity.NORTH_WEST, None)

    def on_drag_data_get(self, _tv, _ctx, data, info, _time):
        paths = self.selected_paths()
        if not paths:
            return
        if data.get_target().name() == 'text/uri-list':
            data.set_uris([file_uri(p) for p in paths])
        else:
            data.set_text('\n'.join(core.display(p) for p in paths), -1)

    # ------------------------------------------------------------ actions

    def open_uri(self, uri):
        """Open with the desktop's default application. Kept separate so tests can replace it."""
        Gtk.show_uri_on_window(self.win, uri, Gtk.get_current_event_time())

    def open_current(self):
        paths = self.target_paths()
        if not paths:
            return
        if len(paths) == 1:
            self.open_paths(paths)
            return
        if len(paths) > OPEN_MANY:
            n = '{:,}'.format(len(paths))
            self.confirm(t(self.lang, 'open_many_q', count=n), t(self.lang, 'open_many_detail', count=n),
                         t(self.lang, 'open_many_btn', count=n), lambda ok: ok and self.open_paths(paths))
            return
        self.open_paths(paths)

    def open_paths(self, paths):
        """Open each item with its default program; one failure is described, several counted."""
        bad = []
        for path in paths:
            if not os.path.lexists(path):
                bad.append(t(self.lang, 'gone'))
                continue
            try:
                self.open_uri(file_uri(path))
            except Exception as e:  # GLib.Error and OSError alike
                bad.append(self.open_error(e))
        if len(paths) == 1 and bad:
            self.show_message(bad[0], 'bad')
        elif bad:
            self.show_message(t(self.lang, 'open_some_failed', ok=len(paths) - len(bad), bad=len(bad)), 'bad')

    def open_folder(self):
        """Locate: show the items selected in the file manager, else open the folder of the first."""
        paths = self.target_paths()
        if not paths:
            return
        self.locate(paths)

    def locate(self, paths):
        try:
            if not self.show_in_file_manager(paths[0] if len(paths) == 1 else paths):
                self.open_uri(file_uri(os.path.dirname(paths[0])))
                self.show_message(t(self.lang, 'located_folder'), 'info')
        except Exception as e:
            self.show_message(self.open_error(e), 'bad')

    def open_error(self, e):
        """The message for a failed open: no program for the file type has its own words."""
        io = isinstance(e, GLib.Error) and e.domain == GLib.quark_to_string(Gio.io_error_quark())
        if io and e.code == Gio.IOErrorEnum.NOT_SUPPORTED:
            return t(self.lang, 'open_no_app')
        return t(self.lang, 'open_failed', error=getattr(e, 'message', None) or e)

    def show_in_file_manager(self, path):
        """Ask the file manager to show the item (or the list of items) selected
        (org.freedesktop.FileManager1)."""
        paths = path if isinstance(path, (list, tuple)) else [path]
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call_sync('org.freedesktop.FileManager1', '/org/freedesktop/FileManager1',
                          'org.freedesktop.FileManager1', 'ShowItems',
                          GLib.Variant('(ass)', ([file_uri(p) for p in paths], '')), None, Gio.DBusCallFlags.NONE,
                          3000, None)
            return True
        except Exception as e:
            log.info('FileManager1 unavailable: %s', e)
            return False

    def copy_file(self):
        """Put the selected files (or folders) themselves on the clipboard: file managers paste the
        items, other programs get their paths."""
        self.put_files('copy')

    def cut(self):
        """Like copying the files, marked as cut: pasting moves them (here or in a file manager)."""
        self.put_files('cut')

    def put_files(self, mode):
        paths = self.target_paths()
        if not paths:
            return
        if not all(os.path.lexists(p) for p in paths):
            self.show_message(t(self.lang, 'copy_gone'), 'bad')
            return
        try:
            if not getattr(self, 'clip_targets', None):
                self.clip_targets = [Gdk.Atom.intern(n, False) for n in COPY_FILE_TARGETS]
                Gtk.selection_clear_targets(self.win, Gdk.SELECTION_CLIPBOARD)
                for i, atom in enumerate(self.clip_targets):
                    Gtk.selection_add_target(self.win, Gdk.SELECTION_CLIPBOARD, atom, i)
                self.win.connect('selection-get', self.on_selection_get)
            if not Gtk.selection_owner_set(self.win, Gdk.SELECTION_CLIPBOARD, Gtk.get_current_event_time()):
                raise RuntimeError('clipboard refused')
            self.clip_paths, self.clip_mode = list(paths), mode
            cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            cb.set_can_store([Gtk.TargetEntry.new(n, 0, i) for i, n in enumerate(COPY_FILE_TARGETS)])
        except Exception as e:
            log.warning('copy file failed: %s', e)
            self.show_message(t(self.lang, 'copy_failed'), 'bad')
            return
        self.set_cut(paths if mode == 'cut' else ())
        self.paste_ready = True
        if mode == 'cut':
            self.update_status()
        elif len(paths) == 1:
            self.show_message(t(self.lang, 'copied_file', path=core.display(paths[0])), 'ok')
        else:
            self.show_message(t(self.lang, 'copied_files', count='{:,}'.format(len(paths))), 'ok')

    def set_cut(self, paths):
        """The items shown as cut (dimmed rows, a note in the status bar)."""
        cut = set(paths)
        if cut != self.cut_paths:
            self.cut_paths = cut
            self.fill()
            self.update_preview()
        self.update_status()

    def on_clipboard_lost(self, _widget, event):
        """Another program took the clipboard: what was cut here is no longer waiting to be pasted."""
        if event.selection == Gdk.SELECTION_CLIPBOARD:
            self.clip_paths = []
            self.set_cut(())
        return False

    def on_selection_get(self, _widget, data, _info, _time):
        paths = self.clip_paths
        if not paths:
            return
        name = data.get_target().name()
        if name == ops.COPIED_FILES:
            data.set(data.get_target(), 8, ops.copied_files_data(self.clip_mode, paths))
        elif name == ops.URI_LIST:
            data.set(data.get_target(), 8, ops.uri_list_data(paths))
        else:
            data.set_text('\n'.join(core.display(p) for p in paths), -1)

    def copy_path(self):
        paths = self.target_paths()
        if not paths:
            return
        try:
            cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            cb.set_text('\n'.join(core.display(p) for p in paths), -1)
            cb.store()
            if len(paths) == 1:
                self.show_message(t(self.lang, 'copied', path=core.display(paths[0])), 'ok')
            else:
                self.show_message(t(self.lang, 'copied_paths', count='{:,}'.format(len(paths))), 'ok')
        except Exception as e:
            log.warning('copy failed: %s', e)
            self.show_message(t(self.lang, 'copy_failed'), 'bad')

    # ------------------------------------------------------------ paste

    def check_paste_ready(self):
        """Find out (without waiting) whether the clipboard offers files; the menu offers Paste then."""
        if self.closed:
            return

        def got(*args):
            atoms = next((a for a in args[1:] if isinstance(a, (list, tuple))), None) or []
            names = {a.name() for a in atoms if a is not None}
            self.paste_ready = bool(names & {ops.COPIED_FILES, ops.URI_LIST})
        try:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_targets(got)
        except Exception as e:      # no clipboard (a display without one): Paste says so when used
            log.debug('clipboard targets unavailable: %s', e)

    def clipboard_files(self):
        """(mode, paths) of the files on the clipboard; (None, []) when it holds none."""
        if self.clip_paths and Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).get_owner() is self.win:
            return self.clip_mode, list(self.clip_paths)
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        sd = cb.wait_for_contents(Gdk.Atom.intern(ops.COPIED_FILES, False))
        if sd is not None and sd.get_data():
            mode, paths = ops.parse_copied_files(sd.get_data())
            if paths:
                return mode, paths
        sd = cb.wait_for_contents(Gdk.Atom.intern(ops.URI_LIST, False))
        if sd is not None and sd.get_data():
            paths = ops.parse_uri_list(sd.get_data())
            if paths:
                return 'copy', paths
        return None, []

    def paste_folder(self):
        """The folder Paste puts items into: the focused row if it is a folder, else its folder."""
        path = self.current_path()
        if path is None:
            return None
        return path if ops.is_dir(path) else os.path.dirname(path)

    def paste(self):
        """Move the cut items (or copy the copied ones) into the folder of the focused row."""
        if self.busy():
            return
        self.sync_search()
        if self.target_row() < 0:
            self.show_message(t(self.lang, 'paste_no_target'), 'bad')
            return
        mode, paths = self.clipboard_files()
        if not paths:
            self.show_message(t(self.lang, 'paste_none'), 'bad')
            return
        folder = self.paste_folder()
        plan = ops.plan_paste(paths, folder, mode)
        shown = core.display(os.path.basename(folder) or folder)
        if plan['refused']:
            self.show_message(t(self.lang, 'paste_inside'), 'bad')
            return
        if not plan['items'] and not plan['clash']:
            if plan['same']:
                self.show_message(t(self.lang, 'paste_same', folder=shown), 'info')
            else:
                self.show_message(t(self.lang, 'paste_gone'), 'bad')
            return
        if plan['clash']:
            names = self.name_list(plan['clash'])
            self.choose(t(self.lang, 'paste_clash_q', folder=shown, count='{:,}'.format(len(plan['clash']))), names,
                        [(t(self.lang, 'skip_these'), 'skip'), (t(self.lang, 'keep_both'), 'number')],
                        lambda how: how and self.run_paste(paths, folder, mode, how))
            return
        self.run_paste(paths, folder, mode, 'number')

    def run_paste(self, paths, folder, mode, clash):
        lang = self.lang
        shown = core.display(os.path.basename(folder) or folder)

        def work(cancel, progress):
            res = ops.paste(paths, folder, mode, clash, cancel.is_set,
                            lambda i, n, _p: progress(t(lang, 'pasting_' + mode, i=i + 1, n=n)))
            self.index_changed(ops.touched_folders(res['done']) + ([folder] if res['done'] else []))
            return res

        def done(res):
            if mode == 'cut' and res['done']:
                moved = {src for src, _ in res['done']}
                if Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).get_owner() is self.win and moved >= set(self.clip_paths):
                    Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).clear()
                    self.clip_paths = []
                self.set_cut(self.cut_paths - moved)
            n = '{:,}'.format(len(res['done']))
            if res['cancelled']:
                text = t(lang, 'paste_cancelled', count=n)
            else:
                text = t(lang, 'moved' if mode == 'cut' else 'copied_into', count=n, folder=shown)
            failed = res['failed']
            skipped = res['skipped']
            if failed or skipped:
                text += t(lang, 'paste_more', skipped=len(skipped), bad=len(failed))
            lines = ['%s: %s' % (core.display(p), t(lang, 'reason_' + r) if r in ('inside', 'gone') else r)
                     for p, r in failed]
            lines += ['%s: %s' % (core.display(p), t(lang, 'reason_same' if os.path.dirname(p) == folder
                                                         else 'reason_skipped')) for p in skipped]
            action = None
            if lines:
                title = t(lang, 'paste_fail_title', count=len(lines))
                action = (t(lang, 'view'), lambda: self.show_details(title, '\n'.join(lines)))
            elif res['done']:
                dsts = [d for _, d in res['done']]
                action = (t(lang, 'open_folder'), lambda: self.locate(dsts))
            self.show_message(text, 'warn' if failed else 'ok', seconds=10, action=action)
            self.run_search(keep=True)
        self.start_job(work, done)

    # ------------------------------------------------------------ trash

    def trash(self):
        """Move the selected items to the Trash; several items or a folder are confirmed first."""
        if self.busy():
            return
        paths = self.target_paths()
        if not paths:
            return
        dirs = [p for p in paths if ops.is_dir(p)]
        if len(paths) == 1 and not dirs:
            self.run_trash(paths)
            return
        lang = self.lang
        if len(paths) == 1:
            text = t(lang, 'trash_q_one', name=core.display(os.path.basename(paths[0])))
            detail = t(lang, 'trash_dir_one')
        else:
            text = t(lang, 'trash_q', count='{:,}'.format(len(paths)))
            detail = self.name_list(paths)
            if dirs:
                detail += '\n\n' + t(lang, 'trash_dirs', count='{:,}'.format(len(dirs)))
        detail += '\n\n' + t(lang, 'trash_restore')
        self.confirm(text, detail, t(lang, 'trash_btn'), lambda ok: ok and self.run_trash(paths))

    def name_list(self, paths):
        """The first NAMES_SHOWN names, one a line, and how many more."""
        names = [core.display(os.path.basename(p)) for p in paths[:NAMES_SHOWN]]
        if len(paths) > NAMES_SHOWN:
            names.append(t(self.lang, 'trash_more', count='{:,}'.format(len(paths))))
        return '\n'.join(names)

    def trash_file(self, path):
        """Move one item to the Trash; raises GLib.Error. Tests replace this."""
        Gio.File.new_for_path(path).trash(None)

    def run_trash(self, paths):
        lang = self.lang

        def work(cancel, progress):
            ok, bad = [], []
            for i, p in enumerate(paths):
                if cancel.is_set():
                    break
                if len(paths) > 1:
                    progress(t(lang, 'trashing', i=i + 1, n=len(paths)))
                try:
                    self.trash_file(p)
                    ok.append(p)
                except Exception as e:      # GLib.Error: no Trash on this file system, no permission, ...
                    log.info('trash %s failed: %s', p, e)
                    bad.append((p, getattr(e, 'message', None) or str(e)))
            self.index_changed(ops.touched_folders([(p, None) for p in ok]))
            return ok, bad

        def done(res):
            ok, bad = res
            self.set_cut(self.cut_paths - set(ok))
            if len(paths) == 1 and bad:
                self.show_message(t(lang, 'trash_failed', error=bad[0][1]), 'bad', seconds=10)
            elif len(paths) == 1:
                self.show_message(t(lang, 'trashed', name=core.display(os.path.basename(ok[0]))), 'ok')
            elif bad:
                lines = '\n'.join('%s: %s' % (core.display(p), why) for p, why in bad)
                title = t(lang, 'trash_fail_title', count=len(bad))
                self.show_message(t(lang, 'trash_partial', ok=len(ok), bad=len(bad)), 'bad', seconds=10,
                                  action=(t(lang, 'view'), lambda: self.show_details(title, lines)))
            else:
                self.show_message(t(lang, 'trashed_n', count='{:,}'.format(len(ok))), 'ok')
            self.run_search(keep=True)
        self.start_job(work, done)

    def index_changed(self, folders):
        """From a worker: these folders' listings changed; update the index now rather than at the
        next file change event (which may never come for folders that are not watched)."""
        try:
            self.index.apply_changes(folders)
        except Exception as e:      # the index catches up at the next scan
            log.warning('index update after a file operation failed: %s', e)

    # ------------------------------------------------------------ Markdown

    def copy_md(self):
        self.start_md(None)

    def save_md(self):
        if self.busy():
            return
        paths = self.target_paths()
        if not paths:
            return
        if len(paths) == 1:
            name = os.path.splitext(core.display(os.path.basename(paths[0])))[0] + '.md'
        else:
            name = '%s %s.md' % (t(self.lang, 'md_default_name'), time.strftime('%Y-%m-%d %H%M'))
        self.pick_save(name, lambda target: target and self.start_md(target, paths))

    def start_md(self, target, paths=None):
        """Convert the selected files to Markdown: onto the clipboard (target None) or into a file."""
        if self.busy():
            return
        paths = paths if paths is not None else self.target_paths()
        if not paths:
            return
        files = [p for p in paths if not ops.is_dir(p)]
        if len(files) > md.MANY_FILES:
            n = '{:,}'.format(len(files))
            self.confirm(t(self.lang, 'md_many_q', count=n), t(self.lang, 'md_many_detail'),
                         t(self.lang, 'md_many_btn'), lambda ok: ok and self.run_md(paths, target))
            return
        self.run_md(paths, target)

    def run_md(self, paths, target):
        lang = self.lang

        def work(cancel, progress):
            res = md.to_markdown(paths, lang, cancel.is_set,
                                 lambda i, n, p: progress(t(lang, 'md_progress', i=i + 1, n=n,
                                                            name=core.display(os.path.basename(p)))),
                                 None if target else md.CLIPBOARD_LIMIT)
            res['error'] = None
            if target and res['done'] and not res['cancelled']:
                try:
                    with open(target, 'w', encoding='utf-8') as f:
                        f.write(res['text'])
                except OSError as e:
                    res['error'] = e.strerror or str(e)
            return res

        def done(res):
            lines = ['%s: %s' % (core.display(p), t(lang, 'skip_' + why, detail=detail))
                     for p, why, detail in res['skipped']]
            lines += ['%s: %s' % (core.display(p), t(lang, 'md_left_reason')) for p in res['left']]
            title = t(lang, 'md_fail_title', count=len(lines))
            view = (t(lang, 'view'), lambda: self.show_details(title, '\n'.join(lines))) if lines else None
            if res['cancelled']:
                self.show_message(t(lang, 'md_cancelled'), 'info')
                return
            if not res['done']:
                self.show_message(t(lang, 'md_none_save' if target else 'md_none'), 'bad', seconds=10, action=view)
                return
            if res['error']:
                self.show_message(t(lang, 'md_save_failed', error=res['error']), 'bad', seconds=10)
                return
            if target:
                text = t(lang, 'md_saved', count=len(res['done']), path=core.display(target))
            else:
                try:
                    cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
                    cb.set_text(res['text'], -1)
                    cb.store()
                except Exception as e:
                    log.warning('copy failed: %s', e)
                    self.show_message(t(lang, 'copy_failed'), 'bad')
                    return
                self.clip_paths = []
                self.set_cut(())
                text = t(lang, 'md_copied', count=len(res['done']))
            if res['skipped']:
                text += t(lang, 'md_skipped', count=len(res['skipped']))
            if res['left']:
                text += t(lang, 'md_left', mb=md.CLIPBOARD_LIMIT // (1024 * 1024), count=len(res['left']))
            self.show_message(text, 'warn' if lines else 'ok', seconds=10 if lines else 4, action=view)
        self.start_job(work, done)

    # ------------------------------------------------------------ background file operations

    def busy(self):
        """True (and says so) while a file operation runs: one at a time."""
        if self.job is not None and self.job[0].is_alive():
            self.show_message(t(self.lang, 'job_busy'), 'warn', action=(t(self.lang, 'cancel'), self.job[1].set))
            return True
        return False

    def start_job(self, work, done):
        """Run work(cancel, progress) in a thread, then done(result) in the main loop. progress(text)
        shows the stage in the status bar with a Cancel button."""
        cancel = threading.Event()
        state = {'shown': False}

        def progress(text):
            GLib.idle_add(show, text)

        def show(text):
            if not self.closed and self.job is not None and self.job[1] is cancel and not cancel.is_set():
                state['shown'] = True
                self.pinned = (text, 'info')        # kept over the searches that file changes cause
                self.show_message(text, 'info', seconds=None, action=(t(self.lang, 'cancel'), cancel.set))
            return False

        def finish(res):
            self.job = None
            if self.closed:
                return False
            if state['shown']:
                self.pinned = self.message = self.msg_action = None
            done(res)
            return False

        def run():
            try:
                res = work(cancel, progress)
            except Exception:       # a bug: say nothing was done rather than stay busy
                log.exception('file operation failed')
                GLib.idle_add(lambda: (setattr(self, 'job', None), False)[1])
                return
            GLib.idle_add(finish, res)

        th = threading.Thread(target=run, name='file-op', daemon=True)
        self.job = (th, cancel)
        th.start()

    # ------------------------------------------------------------ dialogs

    def choose(self, text, detail, options, callback):
        """Ask with a modal dialog offering options [(label, value)] and Cancel; callback(value), or
        callback(None) when cancelled. Tests replace this."""
        d = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.NONE, text=text)
        d.format_secondary_text(detail)
        d.add_button(t(self.lang, 'cancel'), Gtk.ResponseType.CANCEL)
        for i, (label, _value) in enumerate(options):
            d.add_button(label, i + 1)
        d.set_default_response(Gtk.ResponseType.CANCEL)

        def answer(dialog, response):
            dialog.destroy()
            callback(options[response - 1][1] if 1 <= response <= len(options) else None)
        d.connect('response', answer)
        d.show_all()

    def show_details(self, title, text):
        """A list of items and reasons, scrolling when long. Tests replace this."""
        d = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.INFO,
                              buttons=Gtk.ButtonsType.NONE, text=title)
        lab = Gtk.Label(label=text, xalign=0, yalign=0)
        lab.set_line_wrap(True)
        lab.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lab.set_selectable(True)
        lab.set_max_width_chars(80)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(CONFIRM_HEIGHT)
        sw.add(lab)
        d.get_message_area().pack_start(sw, True, True, 0)
        d.add_button(t(self.lang, 'ok'), Gtk.ResponseType.OK)
        d.connect('response', lambda dialog, _r: dialog.destroy())
        d.show_all()

    def pick_save(self, name, callback):
        """Ask where to save a Markdown file; callback(path) or callback(None). Tests replace this."""
        d = Gtk.FileChooserDialog(title=t(self.lang, 'md_save_title'), transient_for=self.win,
                                  action=Gtk.FileChooserAction.SAVE)
        d.add_button(t(self.lang, 'cancel'), Gtk.ResponseType.CANCEL)
        d.add_button(t(self.lang, 'save'), Gtk.ResponseType.ACCEPT)
        d.set_default_response(Gtk.ResponseType.ACCEPT)
        d.set_do_overwrite_confirmation(True)
        d.set_current_folder(os.path.expanduser('~'))
        d.set_current_name(name)
        f = Gtk.FileFilter()
        f.set_name(t(self.lang, 'md_filter'))
        f.add_pattern('*.md')
        d.add_filter(f)

        def answer(dialog, response):
            path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
            dialog.destroy()
            callback(path)
        d.connect('response', answer)
        d.show()

    # ------------------------------------------------------------ status

    def show_message(self, text, kind, seconds=4, action=None):
        """Show text instead of the result count; seconds=None keeps it until the next message.
        action: (button label, callback) for a button beside the text while it shows."""
        self.message = (text, kind)
        self.msg_action = (text,) + tuple(action) if action else None
        self.update_status()
        if seconds is not None:
            GLib.timeout_add_seconds(seconds, self._clear_message, text)

    def _clear_message(self, text):
        if self.message is not None and self.message[0] == text:
            self.message = None
            self.update_status()
        return False

    def on_status_button(self, _button):
        a = self.msg_action
        if a is not None and self.message is not None and self.message[0] == a[0]:
            a[2]()

    def update_status_button(self):
        a = self.msg_action
        show = a is not None and self.message is not None and self.message[0] == a[0]
        if show:
            self.status_btn.set_label(a[1])
        self.status_btn.set_visible(show)

    def set_status_text(self, text):
        """The text at the left of the status bar; the tooltip has all of it when it is cut short."""
        self.status.set_text(text)
        self.status.set_tooltip_text(text or None)

    def cut_note(self):
        if not self.cut_paths:
            return ''
        n = '{:,}'.format(len(self.cut_paths))
        key = self.key_label('paste')
        return t(self.lang, 'cut_note', count=n, key=key) if key else t(self.lang, 'cut_note_menu', count=n)

    def update_status(self):
        """The one count of results (or a message for a few seconds) at the left of the status bar."""
        if getattr(self, 'expanded', None) is not None:
            self.apply_layout()
        ctx = self.status.get_style_context()
        for c in ('error', 'warning'):
            ctx.remove_class(c)
        self.update_status_button()
        if self.message is not None:
            text, kind = self.message
            self.set_status_text(text)
            if kind in ('bad', 'warn'):
                ctx.add_class('error' if kind == 'bad' else 'warning')
            return
        st = self.index.state
        note = self.cut_note()
        if self.result is None or (st == 'empty'):
            self.set_status_text(t(self.lang, 'empty_loading') if st in ('empty', 'loading') else t(self.lang, 'ready'))
            return
        if not self.query:
            self.set_status_text(' · '.join(x for x in (t(self.lang, 'ready'), note) if x))
            return
        text = t(self.lang, 'results_ms', count='{:,}'.format(self.count()), ms=self.result.ms)
        if self.sel.count() >= 2:
            text += ' · ' + t(self.lang, 'selected', count='{:,}'.format(self.sel.count()))
        if self.versions is not None and self.versions.skipped:
            text += ' · ' + t(self.lang, 'ver_skipped')
        if note:
            text += ' · ' + note
        self.set_status_text(text)

    def set_state(self, text):
        self.state.set_text(text)
        self.dot.set_tooltip_text(text)

    def update_state(self):
        st = self.index.status()
        scanning = st['state'] == 'scanning'
        if scanning:
            dirs, files = st['progress']
            first = not self.index.base.n and not self.index.extra
            parts = [t(self.lang, 'first_scan' if first else 'scanning_short', dirs='{:,}'.format(dirs),
                       files='{:,}'.format(files))]
        else:
            parts = [core.text('watch_' + st['watch'], self.lang), t(self.lang, 'entries', count='{:,}'.format(st['entries']))]
        if st['unreadable_count']:
            parts.append(t(self.lang, 'unreadable', count=st['unreadable_count']))
        parts.append('v' + core.VERSION)
        self.set_state(' · '.join(parts))
        ctx = self.dot.get_style_context()
        for c in ('error', 'warning'):
            ctx.remove_class(c)
        if st['unreadable_count'] or (st['watch'] == 'off' and not scanning):
            ctx.add_class('warning')
        self.set_scanning(scanning or st['state'] in ('empty', 'loading'))
        if getattr(self, 'expanded', None) is not None:
            self.update_hint()
            self.update_empty()
            if self.cur < 0:
                self.update_preview()
        return False

    def set_scanning(self, on):
        """The 2 px progress line under the search row while the index is being built or updated."""
        if on and self.pulse_id is None:
            self.progress.show()
            self.pulse_id = GLib.timeout_add(PULSE_MS, self._pulse)
        elif not on and self.pulse_id is not None:
            GLib.source_remove(self.pulse_id)
            self.pulse_id = None
            self.progress.hide()

    def _pulse(self):
        if self.closed:
            self.pulse_id = None
            return False
        self.progress.pulse()
        return True

    # ------------------------------------------------------------ details, empty states, panels

    def update_preview(self):
        """The details panel: the selected row, or the index state without one."""
        if self.closed:
            return
        lang = self.lang
        has = self.result is not None and 0 <= self.cur < self.count()
        many = has and self.sel.count() >= 2
        self.pv_index.set_visible(not has)
        self.pv_item.set_visible(has and not many)
        self.pv_multi.set_visible(many)
        if many:
            self.update_preview_multi()
            return
        if has:
            self.pv_buttons['paste'].set_sensitive(self.paste_ready)
        if not has:
            st = self.index.status()
            vals = self.pv_index_values
            vals['pv_index_entries'].set_text('{:,}'.format(st['entries']))
            vals['pv_index_folders'].set_text('{:,}'.format(len(self.index.base.dirs)))
            vals['pv_index_watch'].set_text(core.text('watch_' + st['watch'], lang))
            toggle = self.keys.get('toggle')
            tip = t(lang, 'index_tip')
            if toggle:
                tip += '\n' + t(lang, 'hotkey_tip', accel=self.accel_label(toggle))
            self.pv_index_tip.set_text(tip)
            return
        k = self.rk(self.cur)
        name, folder, size, mtime = self.result.row(k)
        shown = core.display(name)
        is_dir = size < 0
        kind = 'folder' if is_dir else core.category(shown)
        self.pv_icon.set_from_icon_name(self.type_icons.get(kind, self.type_icons['other']), Gtk.IconSize.DIALOG)
        self.pv_icon.set_pixel_size(40)
        self.pv_name.set_text(shown)
        ext = core.extension(shown)
        kind_text = t(lang, 'pv_kind_folder') if is_dir else (t(lang, 'pv_kind_file', ext=ext.upper()) if ext
                                                              else t(lang, 'cat_other'))
        self.pv_kind.set_text(kind_text if is_dir else '%s · %s' % (kind_text, core.human_size(size)))
        self.pv_path.set_text(core.display(os.path.join(folder, name)))
        name_m, dir_m = core.highlight_row(shown, core.short_dir(core.display(folder)), self.clauses)
        hit = ('pv_hit_both' if '<mark>' in name_m and '<mark>' in dir_m else 'pv_hit_name' if '<mark>' in name_m
               else 'pv_hit_path' if '<mark>' in dir_m else None)
        self.pv_values['pv_size'].set_text('—' if is_dir else core.human_size(size))
        self.pv_values['pv_modified'].set_text(core.human_time(mtime) or '—')
        self.pv_values['pv_type'].set_text(kind_text)
        self.pv_values['pv_hit'].set_text(t(lang, hit) if hit else '—')
        self.pv_keys.set_text('\n'.join('%s  %s' % (self.accel_label(self.keys.get(a)) or fallback, t(lang, label))
                                         for a, fallback, label in (('open', 'Enter', 'open'),
                                                                    ('locate', '', 'open_folder'),
                                                                    ('copy_path', '', 'copy_path'),
                                                                    ('copy_file', '', 'copy_file'),
                                                                    ('cut', '', 'cut'),
                                                                    ('copy_md', '', 'copy_md'),
                                                                    ('trash', '', 'trash'))
                                         if self.keys.get(a) or fallback))

    def update_preview_multi(self):
        lang = self.lang
        n = self.sel.count()
        self.pv_multi_title.set_text(t(lang, 'selected', count='{:,}'.format(n)))
        if n > SUM_LIMIT:
            self.pv_multi_text.set_text('')
            return
        files = dirs = total = 0
        for i in self.sel.rows():
            size = self.result.row(self.rk(i))[2]
            if size < 0:
                dirs += 1
            else:
                files += 1
                total += size
        text = t(lang, 'pv_multi_detail', files='{:,}'.format(files), dirs='{:,}'.format(dirs))
        if files:
            text += '\n' + t(lang, 'pv_multi_size', size=core.human_size(total))
        self.pv_multi_text.set_text(text)

    def accel_label(self, accel):
        if not accel:
            return ''
        keyval, mods = Gtk.accelerator_parse(accel)
        return Gtk.accelerator_get_label(keyval, mods) if keyval else accel

    def key_label(self, action):
        return self.accel_label(self.keys.get(action)) if hasattr(self, 'keys') else ''

    def update_empty(self):
        """Start hint (no text), no match, or loading over the list area; buttons work."""
        st = self.index.state
        booting = st in ('empty', 'loading') or (st == 'scanning' and not self.index.count())
        kind = None
        if self.expanded:
            if booting and not self.count():
                kind = 'booting'
            elif not self.query:
                kind = 'start'
            elif self.result is not None and not self.count():
                kind = ('nomatch', self.query, self.type, self.scope)
        self.empty.set_visible(kind is not None)
        if kind == self.empty_kind:
            return
        self.empty_kind = kind
        for child in self.empty_buttons.get_children():
            self.empty_buttons.remove(child)
        if kind is None:
            return
        lang = self.lang
        self.empty_spinner.set_visible(kind == 'booting')
        self.empty_icon.set_visible(kind != 'booting')
        self.empty_text.set_visible(kind != 'booting')
        if kind == 'booting':
            self.empty_spinner.start()
            self.empty_title.set_text(t(lang, 'empty_loading'))
            return
        self.empty_spinner.stop()

        def button(label, cb):
            b = Gtk.Button(label=label)
            b.connect('clicked', lambda *_: cb())
            self.empty_buttons.pack_start(b, False, False, 0)
            b.show()

        if kind == 'start':
            self.empty_icon.set_from_icon_name('edit-find-symbolic', Gtk.IconSize.DIALOG)
            self.empty_title.set_text(t(lang, 'empty_start_title'))
            self.empty_text.set_text(t(lang, 'empty_start_desc'))
            for q in ('报告', 'ext:pdf;docx', 'path:2026'):
                button(q, lambda q=q: self.entry.set_text(q))
            return
        q = self.query if len(self.query) <= 24 else self.query[:24] + '…'
        self.empty_icon.set_from_icon_name('action-unavailable-symbolic', Gtk.IconSize.DIALOG)
        self.empty_title.set_text(t(lang, 'empty_nomatch_title', q=q))
        if self.type != 'all' or self.scope:
            what = core.short_dir(core.display(self.scope)) if self.scope else t(lang, 'cat_' + self.type)
            n = (self.facets or {}).get(self.type, 0)
            self.empty_text.set_text(t(lang, 'empty_filtered_desc', type=what, count='{:,}'.format(n)))
            button(t(lang, 'btn_clear_filter'), lambda: self.set_filter(type_='all', scope=''))
        else:
            self.empty_text.set_text(t(lang, 'empty_nomatch_desc'))
        button(t(lang, 'btn_clear_search'), lambda: (self.entry.set_text(''), self.entry.grab_focus()))
        button(t(lang, 'btn_show_syntax'), self.open_keys)

    def open_keys(self):
        """Shortcuts and the search syntax; an example can be clicked to search it."""
        if self.keys_dialog is not None:
            self.keys_dialog.present()
            return self.keys_dialog
        lang = self.lang
        d = self.keys_dialog = Gtk.Dialog(title=t(lang, 'keys_title'), transient_for=self.win, modal=True,
                                          destroy_with_parent=True)
        d.set_default_size(680, -1)
        d.add_button(t(lang, 'ok'), Gtk.ResponseType.CLOSE)
        d.connect('response', lambda dlg, _r: dlg.destroy())
        d.connect('destroy', lambda *_: (setattr(self, 'keys_dialog', None), self.entry.grab_focus()))
        grid = Gtk.Grid(column_spacing=28, row_spacing=4)
        for side in ('start', 'end', 'top', 'bottom'):
            getattr(grid, 'set_margin_' + side)(14)
        d.get_content_area().pack_start(grid, True, True, 0)
        keys = Gtk.Grid(column_spacing=16, row_spacing=6)
        r = 0
        groups = ((t(lang, 'keys_group_search'), (('↓ ↑', t(lang, 'keys_select')), ('PgDn PgUp', t(lang, 'keys_page')),
                                                  ('Enter', t(lang, 'open')), (self.key_label('locate'), t(lang, 'open_folder')),
                                                  (self.key_label('copy_file'), t(lang, 'copy_file')),
                                                  (self.key_label('copy_path'), t(lang, 'copy_path')),
                                                  (self.key_label('cut'), t(lang, 'cut')),
                                                  (self.key_label('copy_md'), t(lang, 'copy_md')),
                                                  ('Shift+↓ ↑', t(lang, 'keys_extend')),
                                                  ('Esc', t(lang, 'keys_esc')))),
                  (t(lang, 'keys_group_list'), (('Home End', t(lang, 'keys_first_last')),
                                                ('Ctrl+A', t(lang, 'select_all')),
                                                ('Ctrl+Space', t(lang, 'keys_toggle_sel')),
                                                (t(lang, 'keys_click'), t(lang, 'keys_click_what')),
                                                (self.key_label('paste'), t(lang, 'paste')),
                                                (self.key_label('trash'), t(lang, 'trash')),
                                                ('Shift+F10', t(lang, 'keys_menu')), ('Esc', t(lang, 'keys_back')))),
                  (t(lang, 'keys_group_global'), ((self.key_label('rescan'), t(lang, 'rescan')),
                                                  (self.key_label('settings'), t(lang, 'settings')),
                                                  (self.key_label('focus'), t(lang, 'key_focus')),
                                                  ('?', t(lang, 'keys_panel')))))
        for title, items in groups:
            head = Gtk.Label(xalign=0)
            head.set_markup('<b>%s</b>' % esc(title))
            keys.attach(head, 0, r, 2, 1)
            r += 1
            for k, what in items:
                if not k:
                    continue
                keys.attach(Gtk.Label(label=what, xalign=0, hexpand=True), 0, r, 1, 1)
                kl = Gtk.Label(xalign=1)
                kl.set_markup('<tt>%s</tt>' % esc(k))
                keys.attach(kl, 1, r, 1, 1)
                r += 1
        grid.attach(keys, 0, 0, 1, 1)
        syn = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head = Gtk.Label(xalign=0)
        head.set_markup('<b>%s</b>' % esc(t(lang, 'syn_title')))
        syn.pack_start(head, False, False, 0)
        self.syntax_buttons = []
        for q, what in self.syntax():
            b = Gtk.Button()
            b.set_relief(Gtk.ReliefStyle.NONE)
            lab = Gtk.Label(xalign=0)
            lab.set_markup('<tt>%s</tt>   %s' % (esc(q), esc(what)))
            lab.set_line_wrap(True)
            b.add(lab)
            b.get_accessible().set_name('%s %s' % (what, q))
            b.connect('clicked', lambda _b, q=q: (d.destroy(), self.entry.set_text(q), self.entry.set_position(-1)))
            syn.pack_start(b, False, False, 0)
            self.syntax_buttons.append((q, b))
        grid.attach(syn, 1, 0, 1, 1)
        d.show_all()
        if self.syntax_buttons:
            self.syntax_buttons[0][1].grab_focus()
        return d

    def syntax(self):
        lang = self.lang
        first = t(lang, 'syn_multi') if self.index.config.match_path() else t(lang, 'syn_names')
        return (('报告 2026', first), ('报告|周报', t(lang, 'syn_or')), ('!草稿', t(lang, 'syn_not')),
                ('*.pdf', t(lang, 'syn_glob')), ('ext:pdf;docx', t(lang, 'syn_ext')), ('path:项目', t(lang, 'syn_path')),
                ('regex:^IMG_\\d+', t(lang, 'syn_regex')))

    def toggle_theme(self):
        """Switch to the theme's dark or light variant; remembered between runs."""
        settings = Gtk.Settings.get_default()
        dark = not settings.get_property('gtk-application-prefer-dark-theme')
        settings.set_property('gtk-application-prefer-dark-theme', dark)
        self.ui_state['dark'] = dark
        self.save_ui_state()

    def toggle_fold(self):
        """Fold to the search box alone, or unfold."""
        if self.expanded and not self.maximized:
            self.folded_by_hand = True
        else:
            self.folded_by_hand = False
        self.apply_layout()
        self.entry.grab_focus_without_selecting()

    def show_about(self):
        self.alert(t(self.lang, 'about_text', version='v' + core.VERSION), '')


class SettingsDialog:
    """Index scope (folders to index, exclusions, hidden entries) and shortcuts. Edits stay in
    the dialog until Save; problems are listed first and Save anyway saves regardless (an empty
    folder list or two actions on the same keys cannot be saved)."""

    RESTORE, ANYWAY = 1, 2

    def __init__(self, window, config, mounts=None):
        self.window = window
        self.lang = window.lang
        self.config = config
        self.mounts = mounts
        self.roots = list(config.roots)
        self.exclude = list(config.exclude)
        self.keys = load_keys(config)
        self.saved_toggle = self.keys['toggle']
        self.sort = (window.sort, window.desc)
        self.recording = None           # action whose shortcut is being recorded
        lang = self.lang
        d = self.dialog = Gtk.Dialog(title=t(lang, 'settings'), transient_for=window.win, modal=True,
                                     destroy_with_parent=True)
        d.set_default_size(720, 560)
        d.add_button(t(lang, 'defaults'), self.RESTORE)
        d.add_button(t(lang, 'cancel'), Gtk.ResponseType.CANCEL)
        self.anyway = d.add_button(t(lang, 'save_anyway'), self.ANYWAY)
        d.add_button(t(lang, 'save'), Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        d.connect('response', self.on_response)
        d.connect('key-press-event', self.on_key)
        # four pages: indexed folders, exclusions, search, upgrade
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        switcher = Gtk.StackSwitcher(stack=self.stack)
        switcher.set_halign(Gtk.Align.CENTER)
        switcher.set_margin_top(8)
        d.get_content_area().pack_start(switcher, False, False, 0)
        d.get_content_area().pack_start(self.stack, True, True, 0)

        def page(name, title):
            outer = Gtk.ScrolledWindow()
            outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for side in ('start', 'end', 'top', 'bottom'):
                getattr(box, 'set_margin_' + side)(12)
            outer.add(box)
            self.stack.add_titled(outer, name, title)
            return box

        area = page('roots', t(lang, 'set_roots'))
        self.hidden = Gtk.CheckButton(label=t(lang, 'set_hidden'))
        self.hidden.set_active(config.hidden)
        area.pack_start(self.hidden, False, False, 0)
        self.match_path = Gtk.CheckButton(label=t(lang, 'set_match_path'))
        self.match_path.set_active(config.match_path())
        area.pack_start(self.match_path, False, False, 0)
        self.auto_mounts = Gtk.CheckButton(label=t(lang, 'set_auto_mounts'))
        self.auto_mounts.set_active(config.auto_mounts)
        area.pack_start(self.auto_mounts, False, False, 0)
        disks = [core.display(d) for d in window.index.disks()[0]]
        self.disks_label = Gtk.Label(label=t(lang, 'set_disks', disks=('、' if lang == 'zh' else ', ').join(disks))
                                     if disks else t(lang, 'set_no_disks'))
        self.disks_label.set_xalign(0)
        self.disks_label.set_line_wrap(True)
        self.disks_label.set_selectable(True)
        self.disks_label.set_margin_start(24)
        self.disks_label.get_style_context().add_class('dim-label')
        area.pack_start(self.disks_label, False, False, 0)
        area.pack_start(self.heading(t(lang, 'set_roots')), False, False, 0)
        self.roots_box = self.list_box()
        area.pack_start(self.scrolled(self.roots_box), True, True, 0)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b = Gtk.Button(label=t(lang, 'add_folder'))
        b.connect('clicked', lambda *_: self.pick_into('roots'))
        row.pack_start(b, False, False, 0)
        area.pack_start(row, False, False, 0)

        area = page('exclude', t(lang, 'set_exclude'))
        self.exclude_box = self.list_box()
        area.pack_start(self.scrolled(self.exclude_box), True, True, 0)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b = Gtk.Button(label=t(lang, 'add_folder'))
        b.connect('clicked', lambda *_: self.pick_into('exclude'))
        row.pack_start(b, False, False, 0)
        self.rule = Gtk.Entry()
        self.rule.set_placeholder_text(t(lang, 'set_exclude_hint'))
        self.rule.get_accessible().set_name(t(lang, 'set_exclude_hint'))
        self.rule.connect('activate', lambda *_: self.add_rule())
        row.pack_start(self.rule, True, True, 0)
        b = Gtk.Button(label=t(lang, 'add'))
        b.connect('clicked', lambda *_: self.add_rule())
        row.pack_start(b, False, False, 0)
        area.pack_start(row, False, False, 0)

        area = page('search', t(lang, 'set_search'))
        area.pack_start(self.heading(t(lang, 'set_sort')), False, False, 0)
        self.sort_combo = Gtk.ComboBoxText()
        for label in core.sort_labels(lang):
            self.sort_combo.append_text(label)
        self.sort_combo.set_halign(Gtk.Align.START)
        self.sort_combo.get_accessible().set_name(t(lang, 'set_sort'))
        area.pack_start(self.sort_combo, False, False, 0)
        area.pack_start(self.heading(t(lang, 'set_syntax')), False, False, 0)
        syn = Gtk.Grid(column_spacing=16, row_spacing=3)
        for r, (q, what) in enumerate(window.syntax()):
            code = Gtk.Label(xalign=0)
            code.set_markup('<tt>%s</tt>' % esc(q))
            code.set_selectable(True)
            syn.attach(code, 0, r, 1, 1)
            lab = Gtk.Label(label=what, xalign=0)
            lab.set_line_wrap(True)
            lab.get_style_context().add_class('dim-label')
            syn.attach(lab, 1, r, 1, 1)
        area.pack_start(syn, False, False, 0)

        area.pack_start(self.heading(t(lang, 'keys')), False, False, 0)
        grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        self.key_buttons = {}
        for r, action in enumerate(KEY_ORDER):
            lab = Gtk.Label(label=t(lang, 'key_' + action), xalign=0)
            lab.set_line_wrap(True)
            lab.set_hexpand(True)
            grid.attach(lab, 0, r, 1, 1)
            b = self.key_buttons[action] = Gtk.Button()
            b.connect('clicked', lambda _b, a=action: self.record(a))
            grid.attach(b, 1, r, 1, 1)
            c = Gtk.Button(label=t(lang, 'key_clear'))
            c.set_relief(Gtk.ReliefStyle.NONE)
            c.get_accessible().set_name(t(lang, 'key_clear_item', action=t(lang, 'key_' + action)))
            c.connect('clicked', lambda _b, a=action: self.set_key(a, ''))
            grid.attach(c, 2, r, 1, 1)
        area.pack_start(grid, False, False, 0)
        self.key_note = Gtk.Label(xalign=0)
        self.key_note.set_line_wrap(True)
        self.key_note.set_selectable(True)
        self.key_note.get_style_context().add_class('dim-label')
        self.key_note.set_no_show_all(True)
        area.pack_start(self.key_note, False, False, 0)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.copy_command = Gtk.Button(label=t(lang, 'copy_command'))
        self.copy_command.connect('clicked', lambda *_: self.copy_toggle_command())
        self.copy_command.set_no_show_all(True)
        row.pack_start(self.copy_command, False, False, 0)
        area.pack_start(row, False, False, 0)
        area = page('upgrade', t(lang, 'set_upgrade'))
        hint = Gtk.Label(label=t(lang, 'upgrade_hint'), xalign=0)
        hint.set_line_wrap(True)
        hint.get_style_context().add_class('dim-label')
        area.pack_start(hint, False, False, 0)
        self.upgrade_state = Gtk.Label(xalign=0)
        self.upgrade_state.set_line_wrap(True)
        area.pack_start(self.upgrade_state, False, False, 0)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.upgrade_buttons = []
        for label, how in (('upgrade_zip', 'zip'), ('upgrade_dir', 'dir'), ('rollback', 'rollback')):
            b = Gtk.Button(label=t(lang, label))
            b.connect('clicked', lambda _b, h=how: self.upgrade(h))
            row.pack_start(b, False, False, 0)
            self.upgrade_buttons.append(b)
        self.rollback_button = self.upgrade_buttons[2]
        area.pack_start(row, False, False, 0)
        # problems sit right above the buttons, outside the scrolled part, so they are always in view
        self.problems = Gtk.Label(xalign=0)
        self.problems.set_line_wrap(True)
        self.problems.set_selectable(True)
        for side in ('start', 'end', 'top'):
            getattr(self.problems, 'set_margin_' + side)(10)
        d.get_content_area().pack_start(self.problems, False, False, 0)
        self.refill_upgrade()
        self.refill()
        self.refill_sort()
        self.refill_keys()

    def refill_upgrade(self):
        """Versions under Upgrade; the buttons are off while an upgrade runs or without the module."""
        lang = self.lang
        busy = self.window.upgrading
        if tool_upgrade is None:
            self.upgrade_state.set_text(t(lang, 'upgrade_missing'))
            for b in self.upgrade_buttons:
                b.set_sensitive(False)
            return
        info = tool_upgrade.rollback_info(TOOL_DIR)
        cur = info['current'] or 'v' + core.VERSION
        self.upgrade_state.set_text(t(lang, 'upgrade_now', cur=cur, prev=info['previous']) if info['available']
                                    else t(lang, 'upgrade_now_none', cur=cur))
        for b in self.upgrade_buttons[:2]:
            b.set_sensitive(not busy)
        self.rollback_button.set_sensitive(info['available'] and not busy)

    def upgrade(self, how):
        """Upgrade or roll back; unsaved changes here would be lost when the window restarts, so
        that is asked first."""
        if not self.dirty():
            self._upgrade(how)
            return
        lang = self.lang
        self.window.confirm(t(lang, 'unsaved_q'), t(lang, 'unsaved_detail'), t(lang, 'unsaved_go'),
                            lambda ok: ok and self._upgrade(how))

    def _upgrade(self, how):
        if how == 'rollback':
            self.window.ask_rollback()
            return
        path = self.choose_upgrade(how)
        if path:
            self.window.upgrade_from(path)

    def dirty(self):
        """True when the dialog holds changes not saved yet."""
        c = self.config
        return (core.tidy_scope(self.roots, self.exclude) != core.tidy_scope(c.roots, c.exclude)
                or self.hidden.get_active() != c.hidden or self.match_path.get_active() != c.match_path()
                or self.auto_mounts.get_active() != c.auto_mounts
                or self.keys != load_keys(c) or self.chosen_sort() != (self.window.sort, self.window.desc))

    def choose_upgrade(self, how):
        """A file chooser for the release zip or its unpacked folder; returns the path or None. Tests replace this."""
        lang = self.lang
        action = Gtk.FileChooserAction.SELECT_FOLDER if how == 'dir' else Gtk.FileChooserAction.OPEN
        d = Gtk.FileChooserDialog(title=t(lang, 'pick_dir' if how == 'dir' else 'pick_zip'),
                                  transient_for=self.dialog, action=action, modal=True)
        d.add_button(t(lang, 'cancel'), Gtk.ResponseType.CANCEL)
        d.add_button(t(lang, 'pick'), Gtk.ResponseType.OK)
        if how == 'zip':
            f = Gtk.FileFilter()
            f.set_name(t(lang, 'zip_filter'))
            f.add_pattern('*.zip')
            f.add_pattern('*.ZIP')
            d.add_filter(f)
        path = d.get_filename() if d.run() == Gtk.ResponseType.OK else None
        d.destroy()
        return path

    @staticmethod
    def heading(text):
        lab = Gtk.Label(xalign=0)
        lab.set_markup('<b>%s</b>' % GLib.markup_escape_text(text, -1))
        return lab

    @staticmethod
    def list_box():
        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        return lb

    @staticmethod
    def scrolled(child):
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_min_content_height(90)
        sw.set_shadow_type(Gtk.ShadowType.IN)
        sw.add(child)
        return sw

    def refill(self):
        for which, box in (('roots', self.roots_box), ('exclude', self.exclude_box)):
            for child in box.get_children():
                box.remove(child)
            for i, item in enumerate(getattr(self, which)):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                row.set_margin_start(6)
                row.set_margin_end(2)
                lab = Gtk.Label(label=core.display(item), xalign=0)
                lab.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                lab.set_tooltip_text(core.display(item))
                row.pack_start(lab, True, True, 0)
                b = Gtk.Button(label=t(self.lang, 'remove'))
                b.set_relief(Gtk.ReliefStyle.NONE)
                b.get_accessible().set_name(t(self.lang, 'remove_item', item=core.display(item)))
                b.connect('clicked', lambda _b, w=which, k=i: self.remove(w, k))
                row.pack_end(b, False, False, 0)
                box.add(row)
            box.show_all()

    # edits

    def add(self, which, item):
        roots, exclude = core.tidy_scope(self.roots + ([item] if which == 'roots' else []),
                                         self.exclude + ([item] if which == 'exclude' else []))
        self.roots, self.exclude = roots, exclude
        self.refill()
        self.update_problems([])

    def remove(self, which, k):
        items = getattr(self, which)
        if 0 <= k < len(items):
            del items[k]
            self.refill()
            self.update_problems([])

    def add_rule(self):
        text = self.rule.get_text().strip()
        if text:
            self.add('exclude', text)
            self.rule.set_text('')

    def pick_into(self, which):
        path = self.choose_folder()
        if path:
            self.add(which, path)

    def choose_folder(self):
        """A folder from the system folder chooser, or None. Tests replace this."""
        fc = Gtk.FileChooserDialog(title=t(self.lang, 'choose_folder'), transient_for=self.dialog,
                                   action=Gtk.FileChooserAction.SELECT_FOLDER)
        fc.add_button(t(self.lang, 'cancel'), Gtk.ResponseType.CANCEL)
        fc.add_button(t(self.lang, 'add'), Gtk.ResponseType.OK)
        fc.set_current_folder(core.HOME)
        try:
            return fc.get_filename() if fc.run() == Gtk.ResponseType.OK else None
        finally:
            fc.destroy()

    def restore_defaults(self):
        self.roots, self.exclude = list(core.DEFAULT_ROOTS), list(core.DEFAULT_EXCLUDE)
        self.hidden.set_active(False)
        self.match_path.set_active(True)
        self.auto_mounts.set_active(True)
        self.sort = core.SORT_CHOICES[0]
        self.keys = dict(KEY_DEFAULTS, toggle=DEFAULT_TOGGLE)
        self.recording = None
        self.refill()
        self.refill_sort()
        self.refill_keys()
        self.update_problems([])

    def refill_sort(self):
        k = next((i for i, c in enumerate(core.SORT_CHOICES) if c == tuple(self.sort)), 0)
        self.sort_combo.set_active(k)

    def chosen_sort(self):
        k = self.sort_combo.get_active()
        return core.SORT_CHOICES[k] if 0 <= k < len(core.SORT_CHOICES) else core.SORT_CHOICES[0]

    def key_label(self, accel):
        if not accel:
            return t(self.lang, 'key_none')
        keyval, mods = Gtk.accelerator_parse(accel)
        return Gtk.accelerator_get_label(keyval, mods) if keyval else accel

    def refill_keys(self):
        for action, b in self.key_buttons.items():
            if action == self.recording:
                b.set_label(t(self.lang, 'key_press'))
            else:
                b.set_label(self.key_label(self.keys.get(action, '')))
            b.get_accessible().set_name(t(self.lang, 'key_' + action) + ': ' + b.get_label())
        command, installed = toggle_command()
        notes = []
        manual = self.window.hotkey.desktop() is None
        if manual:
            notes.append(t(self.lang, 'key_manual', command=command))
        elif not installed:
            notes.append(t(self.lang, 'key_moved'))
        self.key_note.set_text('\n'.join(notes))
        self.key_note.set_visible(bool(notes))
        self.copy_command.set_visible(manual)

    def record(self, action):
        """Wait for the next key combination for action (Esc cancels)."""
        self.recording = action
        self.refill_keys()
        self.key_buttons[action].grab_focus()

    def set_key(self, action, accel):
        self.keys[action] = accel
        self.recording = None
        self.refill_keys()
        self.update_problems([])

    def on_key(self, _dialog, event):
        if self.recording is None:
            return False
        keyval = Gdk.keyval_to_lower(event.keyval)
        mods = Gdk.ModifierType(int(event.state) & int(Gtk.accelerator_get_default_mod_mask()))
        if keyval == Gdk.KEY_Escape and not int(mods):
            self.recording = None
            self.refill_keys()
            return True
        name = Gdk.keyval_name(keyval) or ''
        if name.startswith(('Control', 'Shift', 'Alt', 'Super', 'Meta', 'Hyper', 'ISO_Level', 'Caps')):
            return True                 # a modifier alone: wait for the key
        self.offer_key(self.recording, Gtk.accelerator_name(keyval, mods))
        return True

    def offer_key(self, action, accel):
        """Take a recorded combination unless it is a key the list needs or a plain key."""
        label = self.key_label(accel)
        if is_fixed_key(accel):
            self.show_key_problem(t(self.lang, 'key_fixed', key=label))
            return False
        if not plain_key_ok(accel):
            self.show_key_problem(t(self.lang, 'key_plain', key=label))
            return False
        self.set_key(action, accel)
        return True

    def show_key_problem(self, text):
        self.recording = None
        self.refill_keys()
        self.update_problems([text], blocked=True)

    def copy_toggle_command(self):
        command, _ = toggle_command()
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(command, -1)
        cb.store()

    # saving

    def update_problems(self, lines, blocked=False):
        """Show problems: blocked ones (one line each, cannot be saved) or warnings listed under
        a heading, with Save anyway."""
        ctx = self.problems.get_style_context()
        ctx.remove_class('error')
        ctx.remove_class('warning')
        self.anyway.set_visible(bool(lines) and not blocked)
        if not lines:
            self.problems.set_text('')
            self.problems.set_visible(False)
            return
        if blocked:
            text = '\n'.join(lines)
            ctx.add_class('error')
        else:
            text = '\n'.join([t(self.lang, 'set_warn')] + ['· ' + line for line in lines])
            ctx.add_class('warning')
        self.problems.set_text(text)
        self.problems.set_visible(True)

    def save(self, force=False):
        """'saved', 'warn' (problems listed, not saved) or 'blocked' (cannot be saved)."""
        lang = self.lang
        roots, exclude = core.tidy_scope(self.roots, self.exclude)
        auto = self.auto_mounts.get_active()
        problems = core.check_scope(roots, exclude, self.mounts, self.window.index.disks()[0] if auto else ())
        blocked = []
        if any(code == 'no_roots' for _, _, code in problems):
            blocked.append(t(lang, 'set_blocked', reason=core.scope_problem_text('', 'no_roots', lang)))
        for action, other in key_clashes({k: v for k, v in self.keys.items() if k != 'toggle'}):
            blocked.append(t(lang, 'key_dup', a=t(lang, 'key_' + action), b=t(lang, 'key_' + other)))
        if blocked:
            self.update_problems(blocked, blocked=True)
            return 'blocked'
        warnings = [core.scope_problem_text(item, code, lang) for _, item, code in problems]
        toggle = self.keys['toggle']
        if toggle and toggle != self.saved_toggle:
            owner = self.window.hotkey.taken(toggle)
            if owner:
                warnings.append(t(lang, 'key_taken', key=self.key_label(toggle), name=owner))
        if warnings and not force:
            self.update_problems(warnings)
            return 'warn'
        new = self.config.with_scope(roots, exclude, self.hidden.get_active(), auto)
        new.other['keys'] = {k: v for k, v in self.keys.items() if v != KEY_DEFAULTS[k] or k == 'toggle'}
        new.other['match_path'] = self.match_path.get_active()
        index = self.window.index
        same_scope = (index.roots(new) == index.roots(self.config) and new.exclude == self.config.exclude
                      and new.hidden == self.config.hidden and new.auto_mounts == self.config.auto_mounts)
        ok = self.window.save_config(new) if same_scope else self.window.apply_scope(new)
        if not ok:
            return 'blocked'
        sort = self.chosen_sort()
        if sort != (self.window.sort, self.window.desc):
            self.window.sort, self.window.desc = sort
            self.window.update_sort_label()
            if same_scope:
                self.window.run_search(keep=True)
        elif same_scope and new.match_path() != self.config.match_path():
            self.window.run_search(keep=True)
        self.window.apply_keys(self.keys)
        if toggle != self.saved_toggle:
            self.window.write_hotkey(toggle)
        self.dialog.destroy()
        return 'saved'

    def on_response(self, dialog, response):
        if response == self.RESTORE:
            self.restore_defaults()
        elif response == Gtk.ResponseType.OK:
            self.save()
        elif response == self.ANYWAY:
            self.save(force=True)
        else:
            dialog.destroy()


def build_app(index, lang=None, notice=None):
    """A Gtk.Application with one window; a second start activates the first one. notice: a
    dict whose "notice" (message, kind), when set by the time the window opens, is shown once."""
    app = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
    holder = {}

    def activate(a):
        if 'win' in holder:
            holder['win'].win.present()
            return
        w = holder['win'] = Window(a, index, lang, notice=(notice or {}).get('notice'))
        w.start()

    def toggle(_action, _param):
        if 'win' in holder:
            holder['win'].toggle()
        else:
            activate(app)

    app.connect('activate', activate)
    action = Gio.SimpleAction.new('toggle', None)
    action.connect('activate', toggle)
    app.add_action(action)
    app.holder = holder
    return app


def main(args=None):
    if not load_gi():
        print('find-fast: python3-gi (GTK 3) is not installed', file=sys.stderr)
        return 1
    config = core.Config(getattr(args, 'config', core.CONFIG_FILE))
    index = core.Index(config, getattr(args, 'cache', core.CACHE_FILE))
    holder = {}
    app = build_app(index, notice=holder)
    if getattr(args, 'toggle', False):
        # a running window is shown or hidden by the first instance; otherwise start as usual
        app.register(None)
        if app.get_is_remote():
            app.activate_action('toggle', None)
            conn = app.get_dbus_connection()
            if conn is not None:
                conn.flush_sync(None)
            return 0
    holder['notice'] = ensure_default_toggle(config)
    if tool_upgrade and tool_upgrade.resumed() is not None:
        wait_for_name(APP_ID)
    rc = app.run(sys.argv[:1])
    if getattr(app, 'restart_after_upgrade', False):
        argv = ['--gtk', '--log-level', logging.getLevelName(logging.getLogger().level)]
        for opt, default in (('config', core.CONFIG_FILE), ('cache', core.CACHE_FILE)):
            value = getattr(args, opt, default)
            if value != default:
                argv += ['--' + opt, value]
        tool_upgrade.restart(os.path.join(TOOL_DIR, 'find_fast.py'), argv, {'gtk': True})
    return rc


def wait_for_name(name, timeout=5.0):
    """After an upgrade the old process has just left the session bus: wait until its name is free,
    so this start opens a window instead of handing over to a process that is gone."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as e:
        log.debug('no session bus: %s', e)
        return
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            owned = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                  'NameHasOwner', GLib.Variant('(s)', (name,)), GLib.VariantType('(b)'),
                                  Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        except GLib.Error as e:
            log.debug('NameHasOwner: %s', e)
            return
        if not owned:
            return
        time.sleep(0.1)
    log.warning('%s still owned after %.0f s', name, timeout)


if __name__ == '__main__':
    import find_fast
    sys.exit(find_fast.main(['--gtk'] + sys.argv[1:]))
