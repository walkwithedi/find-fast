#!/usr/bin/env python3
"""Check that doc2kb_core.py is an unchanged copy of the walkwithedi/doc2kb release named in DOC2KB_CORE_VERSION.

doc2kb_core.py (the Office, PDF and mail to Markdown converter used by "copy Markdown") is kept in
walkwithedi/doc2kb; this repository carries a copy that is never edited here. DOC2KB_CORE_VERSION holds the
release version on its first line and the copy's SHA-256 on the second ("sha256 <hex>").

  check_doc2kb_copy.py            offline: the copy's SHA-256 matches DOC2KB_CORE_VERSION
                                  (scripts/check_repo.py runs this)
  check_doc2kb_copy.py DIR        also: DIR is a clone of walkwithedi/doc2kb with its tags, and the file at
                                  tag v<version> is byte for byte the copy

To update the copy: copy doc2kb_core.py of a doc2kb release, write the release version and the new SHA-256
into DOC2KB_CORE_VERSION, run the tests, and note it in CHANGELOG.md.

stdout: one result line. stderr: log. Exit codes: 0 ok; 1 copy differs; 2 bad arguments or files.
"""
import argparse
import hashlib
import logging
import os
import re
import subprocess
import sys

log = logging.getLogger("check_doc2kb_copy")
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s.%(funcName)s:%(lineno)d - %(message)s"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COPY = "doc2kb_core.py"
PIN = "DOC2KB_CORE_VERSION"


def read_pin(root=ROOT):
    """(version, sha256) from DOC2KB_CORE_VERSION; raises ValueError when it is malformed."""
    with open(os.path.join(root, PIN), encoding="utf-8") as f:
        lines = [x.strip() for x in f.read().splitlines() if x.strip()]
    if len(lines) != 2 or not re.fullmatch(r"\d+(\.\d+)*", lines[0]) or \
            not re.fullmatch(r"sha256 [0-9a-f]{64}", lines[1]):
        raise ValueError(f"{PIN} must hold the release version, then 'sha256 <hex>'")
    return lines[0], lines[1].split()[1]


def offline_problems(root=ROOT):
    try:
        _version, digest = read_pin(root)
        with open(os.path.join(root, COPY), "rb") as f:
            data = f.read()
    except (OSError, ValueError) as e:
        return [str(e)]
    if hashlib.sha256(data).hexdigest() != digest:
        return [f"{COPY} differs from the copy recorded in {PIN} "
                "(the copy is never edited here; copy the release again and update the pin)"]
    return []


def upstream_problems(upstream_dir, root=ROOT):
    """The file at tag v<version> of the doc2kb clone must equal the copy."""
    version, _ = read_pin(root)
    with open(os.path.join(root, COPY), "rb") as f:
        data = f.read()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}   # not the hook's repository
    show = subprocess.run(["git", "-C", upstream_dir, "show", f"v{version}:{COPY}"], capture_output=True, env=env)
    if show.returncode != 0:
        return [f"{upstream_dir}: no {COPY} at tag v{version}: {show.stderr.decode(errors='replace').strip()}"]
    if show.stdout != data:
        return [f"{COPY} is not the file of doc2kb v{version}"]
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("upstream", nargs="?", help="a clone of walkwithedi/doc2kb with its tags")
    ap.add_argument("--log-level", default=os.environ.get("LOG_LEVEL", "WARNING").upper(),
                    choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    a = ap.parse_args()
    logging.basicConfig(level=a.log_level, format=LOG_FORMAT, stream=sys.stderr)
    try:
        read_pin()
    except (OSError, ValueError) as e:
        print(f"result: {e}")
        sys.exit(2)
    problems = offline_problems()
    if a.upstream and not problems:
        problems = upstream_problems(a.upstream)
    for line in problems:
        print(line)
    print("result: " + ("; ".join(problems) if problems else "ok"))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
