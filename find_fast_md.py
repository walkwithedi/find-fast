#!/usr/bin/env python3
"""find-fast "copy Markdown": the contents of files as one Markdown text.

Each file is one section, as doc2kb writes it: "# name", then its path, modification time and author
(when the document records one), then the content with its own headings one level lower. Sections are
separated by a "---" line.

  Office, PDF and mail      converted by doc2kb_core.py (an unchanged copy of walkwithedi/doc2kb, see
                            DOC2KB_CORE_VERSION): docx, xlsx, xlsm, pptx, pdf (needs pdftotext), eml, doc,
                            xls, ppt, vsdx and the other Visio formats; wps, et and dps are read as doc,
                            xls and ppt. Pictures are not exported.
  text                      Markdown and plain text as they are; code, data and markup files in a fenced
                            block named after the language; a file with another extension is taken as
                            text when it has no NUL byte and decodes as UTF-8 or GB 18030.
  skipped                   folders, pictures, archives, audio and video, binary files, text files over
                            TEXT_LIMIT, unreadable files; each with its reason.

The library call is to_markdown(); run as a script it prints the Markdown of the files given.
Uses the standard library only.
"""
import argparse
import datetime
import logging
import os
import re
import shutil
import sys
import tempfile

log = logging.getLogger('find_fast_md')
LOG_FORMAT = '%(asctime)s [%(levelname)s] %(name)s.%(funcName)s:%(lineno)d - %(message)s'

try:
    import doc2kb_core
except ImportError as _e:       # everything but Office, PDF and mail still works
    doc2kb_core = None
    log.info('doc2kb_core unavailable: %s', _e)

TEXT_LIMIT = 5 * 1024 * 1024            # a text file larger than this is skipped
SNIFF_BYTES = 8192                      # bytes read to tell text from binary
CLIPBOARD_LIMIT = 20 * 1024 * 1024      # what copying to the clipboard stops at (UTF-8 bytes)
MANY_FILES = 200                        # more files than this are confirmed first

PLAIN_EXT = {'.md', '.markdown', '.txt', '.text', '.log', '.rst', '.org', '.adoc'}
CODE_LANG = {
    '.py': 'python', '.sh': 'bash', '.bash': 'bash', '.zsh': 'zsh', '.js': 'javascript', '.mjs': 'javascript',
    '.cjs': 'javascript', '.jsx': 'jsx', '.ts': 'typescript', '.tsx': 'tsx', '.java': 'java', '.kt': 'kotlin',
    '.c': 'c', '.h': 'c', '.cc': 'cpp', '.cpp': 'cpp', '.hpp': 'cpp', '.cs': 'csharp', '.go': 'go', '.rs': 'rust',
    '.rb': 'ruby', '.php': 'php', '.pl': 'perl', '.lua': 'lua', '.swift': 'swift', '.scala': 'scala', '.r': 'r',
    '.sql': 'sql', '.css': 'css', '.scss': 'scss', '.less': 'less', '.html': 'html', '.htm': 'html',
    '.xml': 'xml', '.svg': 'xml', '.json': 'json', '.yaml': 'yaml', '.yml': 'yaml', '.toml': 'toml',
    '.ini': 'ini', '.cfg': 'ini', '.conf': '', '.csv': 'csv', '.tsv': 'tsv', '.tex': 'latex', '.srt': '',
    '.bat': 'bat', '.cmd': 'bat', '.ps1': 'powershell', '.gs': 'javascript', '.vue': 'vue', '.dockerfile': 'dockerfile',
}
OLD_OFFICE_AS = {'.wps': '.doc', '.et': '.xls', '.dps': '.ppt'}
# what doc2kb_core.py converts; without it these are skipped with the reason "no_core"
OFFICE_EXT = ('.docx', '.xlsx', '.xlsm', '.pptx', '.pdf', '.eml', '.doc', '.xls', '.ppt', '.wps', '.et', '.dps',
              '.vsdx', '.vsdm', '.vssx', '.vssm', '.vstx', '.vstm')
SKIP_KINDS = {
    'image': {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.heic', '.ico', '.tif', '.tiff', '.psd', '.raw'},
    'archive': {'.zip', '.rar', '.7z', '.tar', '.gz', '.tgz', '.bz2', '.tbz2', '.xz', '.txz', '.zst', '.lz', '.cab',
                '.iso', '.deb', '.rpm', '.jar', '.apk'},
    'media': {'.mp3', '.wav', '.flac', '.ogg', '.m4a', '.aac', '.wma', '.mp4', '.mkv', '.mov', '.avi', '.webm',
              '.flv', '.wmv', '.m4v'},
}
LABELS = {
    'zh': {'path': '路径', 'modified': '修改时间', 'author': '作者'},
    'en': {'path': 'Path', 'modified': 'Modified', 'author': 'Author'},
}
FENCE_RE = re.compile(r'^\s{0,3}(`{3,}|~{3,})')
HEADING_RE = re.compile(r'^(\s{0,3})(#{1,6})(\s|$)')


class Skip(Exception):
    """A file that gives no Markdown; args[0] is the reason key, args[1] an optional detail."""


def doc2kb_exts():
    if doc2kb_core is None:
        return set()
    return set(doc2kb_core.SUPPORTED_EXT) | set(OLD_OFFICE_AS)


def demote(md):
    """Each heading of md one level lower (outside fenced code); ###### stays."""
    out, fence = [], None
    for line in md.split('\n'):
        m = FENCE_RE.match(line)
        if m:
            mark = m.group(1)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence):
                fence = None
        elif fence is None:
            h = HEADING_RE.match(line)
            if h and len(h.group(2)) < 6:
                line = h.group(1) + '#' + line[len(h.group(1)):]
        out.append(line)
    return '\n'.join(out)


def fenced(text, lang):
    """text in a code block whose fence is longer than any backtick run inside it."""
    runs = [len(r) for r in re.findall(r'`{3,}', text)]
    fence = '`' * max([3] + [n + 1 for n in runs])
    return '%s%s\n%s\n%s' % (fence, lang, text.rstrip('\n'), fence)


def decode(data):
    """Text of data (UTF-8, else GB 18030); None for binary data."""
    if b'\0' in data[:SNIFF_BYTES]:
        return None
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def read_text(path, size):
    if size > TEXT_LIMIT:
        raise Skip('too_big', '%d' % (TEXT_LIMIT // (1024 * 1024)))
    with open(path, 'rb') as f:
        data = f.read(TEXT_LIMIT + 1)
    text = decode(data)
    if text is None:
        raise Skip('binary')
    return text.replace('\r\n', '\n')


def convert_office(path, ext):
    if doc2kb_core is None:
        raise Skip('no_core')
    if ext == '.pdf' and not shutil.which('pdftotext'):
        raise Skip('pdftotext')
    report = doc2kb_core.Report()
    try:
        with tempfile.TemporaryDirectory(prefix='find-fast-md-') as tmp:
            md, _ = doc2kb_core.convert(path, OLD_OFFICE_AS.get(ext, ext), tmp, report, save_images=False)
    except Skip:
        raise
    except Exception as e:      # the parsers may raise anything for a damaged or unusual file
        log.info('doc2kb could not convert %s: %s', path, e)
        raise Skip('failed', str(e) or e.__class__.__name__)
    md = (md or '').strip()
    if not md:
        raise Skip('empty')
    # doc2kb puts the document name on top; the section heading already says it
    first, _, rest = md.partition('\n')
    if first.startswith('# ') and first[2:].strip() in (os.path.basename(path), os.path.splitext(os.path.basename(path))[0]):
        md = rest.strip()
    return md


def body_of(path):
    """Markdown of one file's content; raises Skip."""
    try:
        st = os.stat(path)
    except OSError:
        raise Skip('gone')
    if os.path.isdir(path):
        raise Skip('folder')
    if not os.path.isfile(path):
        raise Skip('binary')
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    if ext in doc2kb_exts():
        return demote(convert_office(path, ext))
    for kind, exts in SKIP_KINDS.items():
        if ext in exts:
            raise Skip(kind)
    try:
        if ext in PLAIN_EXT:
            return demote(read_text(path, st.st_size).strip('\n'))
        if ext in CODE_LANG or name.lower() in ('dockerfile', 'makefile'):
            return fenced(read_text(path, st.st_size), CODE_LANG.get(ext, name.lower()))
        if ext in OFFICE_EXT:
            raise Skip('no_core')
        return fenced(read_text(path, st.st_size), '')
    except OSError as e:
        raise Skip('unreadable', e.strerror or str(e))


def header(path, lang):
    """The section heading and source lines of a file, as doc2kb writes them."""
    lab = LABELS.get(lang, LABELS['en'])
    form = '%s：%s' if lang == 'zh' else '%s: %s'
    lines = [form % (lab['path'], path)]
    try:
        mtime = datetime.datetime.fromtimestamp(os.stat(path).st_mtime).strftime('%Y-%m-%d %H:%M')
        lines.append(form % (lab['modified'], mtime))
    except OSError:
        pass
    if doc2kb_core is not None:
        try:
            author, last = doc2kb_core.doc_authors(path)
        except Exception:       # a damaged file gives no author; the content says what is wrong
            author = last = ''
        if author or last:
            lines.append(form % (lab['author'], author or last))
    # one source line each: a Markdown line break is two spaces at the end
    return '# %s\n\n%s' % (os.path.basename(path), '  \n'.join(lines))


def to_markdown(paths, lang='zh', cancel=lambda: False, progress=None, limit=None):
    """Markdown of the files in paths, in that order.
    progress(i, n, path) is called before each file; cancel() is checked between files;
    limit: stop before the text would pass this many UTF-8 bytes.
    Returns {'text', 'done': [path], 'skipped': [(path, reason, detail)], 'left': [path not reached
    because of the limit], 'cancelled': bool}."""
    if doc2kb_core is not None:
        doc2kb_core.set_lang('zh' if lang == 'zh' else 'en')
    sections, size = [], 0
    out = {'text': '', 'done': [], 'skipped': [], 'left': [], 'cancelled': False}
    sep = '\n\n---\n\n'
    for i, path in enumerate(paths):
        if cancel():
            out['cancelled'] = True
            break
        if progress is not None:
            progress(i, len(paths), path)
        try:
            body = body_of(path)
        except Skip as e:
            out['skipped'].append((path, e.args[0], e.args[1] if len(e.args) > 1 else ''))
            continue
        section = header(path, lang) + '\n\n' + body
        add = len(section.encode('utf-8')) + (len(sep) if sections else 0)
        if limit is not None and size + add > limit:
            out['left'] = list(paths[i:])
            break
        sections.append(section)
        size += add
        out['done'].append(path)
    out['text'] = sep.join(sections) + ('\n' if sections else '')
    return out


def main():
    ap = argparse.ArgumentParser(description='Print the contents of files as one Markdown text.')
    ap.add_argument('files', nargs='+')
    ap.add_argument('--lang', choices=('zh', 'en'), default='zh')
    ap.add_argument('--log-level', default=os.environ.get('LOG_LEVEL', 'WARNING').upper(),
                    choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'])
    a = ap.parse_args()
    logging.basicConfig(level=a.log_level, format=LOG_FORMAT, stream=sys.stderr)
    res = to_markdown([os.path.abspath(p) for p in a.files], a.lang)
    sys.stdout.write(res['text'])
    for path, reason, detail in res['skipped']:
        log.warning('skipped %s: %s %s', path, reason, detail)
    return 0 if res['done'] else 1


if __name__ == '__main__':
    sys.exit(main())
