#!/usr/bin/env python3
"""find-fast file operations without an interface: the clipboard formats of copied and cut files,
and pasting (moving or copying) items into a folder.

Clipboard: file managers exchange copied or cut files as x-special/gnome-copied-files ("copy" or
"cut" on the first line, then one file URI a line) and text/uri-list (URIs, CRLF line ends).

Pasting: a cut item is moved, a copied one copied. A move within one file system is a rename; across
file systems the item is copied and the original removed only after the copy is complete. An item
whose name exists in the folder is renamed "name (2).ext" or skipped, as chosen; nothing is replaced.
An item is never put into itself or a folder inside it. Cancelling stops between files: a copy cut
short is removed and its original kept.
"""
import errno
import logging
import os
import re
import shutil
import stat
import urllib.parse

log = logging.getLogger('find_fast_ops')

COPIED_FILES = 'x-special/gnome-copied-files'
URI_LIST = 'text/uri-list'


class Cancelled(Exception):
    """The operation was cancelled."""


# ---------------------------------------------------------------- clipboard formats

def path_uri(path):
    """file:// URI of an absolute path (bytes in the path kept as they are)."""
    return 'file://' + urllib.parse.quote(os.fsencode(path))


def uri_path(uri):
    """Absolute path of a local file:// URI; None for anything else."""
    uri = uri.strip()
    if not uri.lower().startswith('file://'):
        return None
    rest = uri[7:]
    if not rest.startswith('/'):        # file://host/path: only the local host
        host, _, rest = rest.partition('/')
        if host not in ('', 'localhost'):
            return None
        rest = '/' + rest
    return os.fsdecode(urllib.parse.unquote_to_bytes(rest))


def copied_files_data(mode, paths):
    """x-special/gnome-copied-files content for mode 'copy' or 'cut'."""
    return ('\n'.join([mode] + [path_uri(p) for p in paths])).encode('ascii')


def uri_list_data(paths):
    return ''.join(path_uri(p) + '\r\n' for p in paths).encode('ascii')


def parse_copied_files(data):
    """(mode, paths) from x-special/gnome-copied-files; (None, []) when it is not that."""
    if isinstance(data, bytes):
        data = data.decode('utf-8', 'replace')
    lines = [x for x in data.replace('\r', '').split('\n') if x.strip()]
    if not lines or lines[0].strip() not in ('copy', 'cut'):
        return None, []
    paths = [p for p in (uri_path(x) for x in lines[1:]) if p]
    return (lines[0].strip(), paths) if paths else (None, [])


def parse_uri_list(data):
    """Local paths in text/uri-list (comment lines skipped)."""
    if isinstance(data, bytes):
        data = data.decode('utf-8', 'replace')
    out = []
    for line in data.replace('\r', '').split('\n'):
        if line.strip() and not line.startswith('#'):
            p = uri_path(line)
            if p:
                out.append(p)
    return out


# ---------------------------------------------------------------- pasting

def inside(path, folder):
    """True when folder is path itself or a folder inside it."""
    path = path.rstrip('/') or '/'
    folder = folder.rstrip('/') or '/'
    return folder == path or folder.startswith(path if path.endswith('/') else path + '/')


def numbered_name(name, n, is_dir=False):
    """name with " (n)" before the extension (folders: at the end)."""
    stem, ext = (name, '') if is_dir else os.path.splitext(name)
    if not stem:                        # ".bashrc": a name that is all extension
        stem, ext = ext, ''
    return '%s (%d)%s' % (stem, n, ext)


def free_name(folder, name, is_dir=False, taken=()):
    """The first "name (n)" not present in folder nor in taken."""
    n = 2
    while True:
        cand = numbered_name(name, n, is_dir)
        if cand not in taken and not os.path.lexists(os.path.join(folder, cand)):
            return cand
        n += 1


def plan_paste(sources, folder, mode):
    """What pasting sources into folder would do, before anything is changed:
    {'refused': [path put into itself], 'same': [cut items already in folder],
     'clash': [items whose name folder already has], 'gone': [missing sources], 'items': [the rest]}."""
    out = {'refused': [], 'same': [], 'clash': [], 'gone': [], 'items': []}
    folder = os.path.normpath(folder)
    for src in sources:
        src = os.path.normpath(src)
        if not os.path.lexists(src):
            out['gone'].append(src)
        elif os.path.isdir(src) and not os.path.islink(src) and inside(src, folder):
            out['refused'].append(src)
        elif mode == 'cut' and os.path.dirname(src) == folder:
            out['same'].append(src)
        elif os.path.lexists(os.path.join(folder, os.path.basename(src))):
            out['clash'].append(src)
        else:
            out['items'].append(src)
    return out


def _copy_item(src, dst, cancel):
    """Copy a file, link or folder tree to dst (which must not exist); a part copied before a
    cancel or an error is removed again."""
    def copy_file(s, d, **_kw):
        if cancel():
            raise Cancelled()
        return shutil.copy2(s, d, follow_symlinks=False)
    try:
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dst, symlinks=True, copy_function=copy_file)
        else:
            copy_file(src, dst)
    except BaseException:
        _remove(dst)
        raise


def _remove(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)
    except OSError as e:
        log.warning('could not remove %s: %s', path, e)


def _move_item(src, dst, cancel):
    try:
        os.rename(src, dst)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    log.info('%s is on another file system: copying, then removing the original', src)
    _copy_item(src, dst, cancel)
    if os.path.isdir(src) and not os.path.islink(src):
        shutil.rmtree(src)              # an error stops here: the complete copy stays beside what is left
    else:
        os.remove(src)


def paste(sources, folder, mode, clash='number', cancel=lambda: False, progress=None):
    """Move (mode 'cut') or copy (mode 'copy') sources into folder.
    clash: 'number' gives an item whose name folder has a free "name (n)"; 'skip' leaves it.
    progress(done, total, path) is called before each item.
    Returns {'done': [(src, dst)], 'skipped': [src], 'failed': [(src, reason)], 'cancelled': bool}."""
    if mode not in ('cut', 'copy'):
        raise ValueError('mode must be cut or copy')
    plan = plan_paste(sources, folder, mode)
    out = {'done': [], 'skipped': list(plan['same']), 'failed': [], 'cancelled': False}
    out['failed'] += [(p, 'inside') for p in plan['refused']] + [(p, 'gone') for p in plan['gone']]
    if clash == 'skip':
        out['skipped'] += plan['clash']
    go = set(plan['items']) | (set(plan['clash']) if clash != 'skip' else set())
    clashing = set(plan['clash'])
    work = [(p, p in clashing) for p in dict.fromkeys(os.path.normpath(s) for s in sources) if p in go]
    taken = set()
    folder = os.path.normpath(folder)
    for i, (src, renamed) in enumerate(work):
        if cancel():
            out['cancelled'] = True
            break
        if progress is not None:
            progress(i, len(work), src)
        name = os.path.basename(src)
        is_dir = os.path.isdir(src) and not os.path.islink(src)
        if renamed or name in taken or os.path.lexists(os.path.join(folder, name)):
            name = free_name(folder, name, is_dir, taken)
        taken.add(name)
        dst = os.path.join(folder, name)
        try:
            (_move_item if mode == 'cut' else _copy_item)(src, dst, cancel)
            out['done'].append((src, dst))
        except Cancelled:
            out['cancelled'] = True
            break
        except OSError as e:
            log.warning('%s %s -> %s failed: %s', mode, src, dst, e)
            out['failed'].append((src, reason(e)))
    return out


def reason(e):
    """A short reason for an OSError; copytree's shutil.Error lists one per file: the first one."""
    if isinstance(e, shutil.Error) and e.args and isinstance(e.args[0], list) and e.args[0]:
        why = e.args[0][0][-1]
        return re.sub(r'^\[Errno \d+\] ', '', str(why)).split(': ')[0]
    return e.strerror or str(e)


def touched_folders(results):
    """Folders whose listing changed after paste() or a trash: the parents of sources and targets."""
    dirs = set()
    for src, dst in results:
        dirs.add(os.path.dirname(src))
        if dst:
            dirs.add(os.path.dirname(dst))
    return sorted(dirs)


def is_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False
