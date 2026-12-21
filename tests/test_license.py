# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
"""The licence: AGPL-3.0 with an attribution term under its section 7(b) (NOTICE), and the credit
and source link every app page carries."""

import hashlib
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HEADER = "Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE."
CREDIT = "ArcadeTech Tracker by Greybard Diagnostic and Design"
ORIGINAL = "https://github.com/digitalunconciousness/ArcadeTech-Tracker"
# sha256 of the AGPL-3.0 text as the FSF publishes it, the same file in all three repositories.
AGPL_SHA256 = "8486a10c4393cee1c25392769ddd3b2d6c242d6ec7928e1414efff7dfb2f07ef"

# Not the tracker's own source: documents (CC BY 4.0), the agent skills, vendored files, and the
# files shared byte-for-byte with GATBOX and cabcrawl (their copies must stay identical, so they
# carry no header of their own).
SKIP_DIRS = ("docs/", ".claude/", ".githooks/", ".github/", "contract/", "app/static/vendor/")
SKIP_FILES = {"scripts/privacy_check.sh", "deploy/release.sh"}
SOURCE_EXT = {".py", ".sh", ".js", ".css", ".html"}


def own_sources():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    for rel in out.decode().split("\0"):
        if not rel or rel.startswith(SKIP_DIRS) or rel in SKIP_FILES:
            continue
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(rel)[1]
        if ext in SOURCE_EXT:
            yield rel
        elif not ext:
            with open(path, "rb") as fh:
                if fh.read(2) == b"#!":
                    yield rel


def test_the_licence_is_the_unmodified_agpl_v3():
    with open(os.path.join(ROOT, "LICENSE"), "rb") as fh:
        assert hashlib.sha256(fh.read()).hexdigest() == AGPL_SHA256


def test_every_source_file_names_notice_in_its_header():
    files = list(own_sources())
    missing = []
    for rel in files:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            head = [fh.readline() for _ in range(3)]
        if not any(HEADER in line for line in head):
            missing.append(rel)
    assert len(files) > 300
    assert not missing


def test_notice_carries_the_term_and_names_files_that_exist():
    with open(os.path.join(ROOT, "NOTICE"), encoding="utf-8") as fh:
        notice = fh.read()
    flat = " ".join(notice.split())
    assert "Copyright 2026 Greybard Diagnostic and Design" in notice
    assert "either version 3 of the License, or (at your option) any later version" in flat
    assert "Additional term under section 7(b)" in notice
    assert f'"{CREDIT}"' in flat and ORIGINAL in flat
    for path in ("app/static/vendor/chartjs/LICENSE.md", "app/static/vendor/VENDORED.txt",
                 "app/static/fonts/OFL.txt", "docs/antislop/LICENSE", "app/templates/base.html"):
        assert path in notice and os.path.exists(os.path.join(ROOT, path)), path


def test_app_pages_carry_the_credit_and_the_source_link(client):
    html = client.get("/login").get_data(as_text=True)
    assert f'<a href="{ORIGINAL}" rel="noopener">{CREDIT}</a>' in html
    assert ">Source code</a>" in html and "AGPL-3.0, no warranty" in html
