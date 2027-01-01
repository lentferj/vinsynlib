# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Z02: release metadata and discoverable extension documentation."""

from __future__ import annotations

from pathlib import Path

import vinsynlib

ROOT = Path(__file__).resolve().parents[1]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_current_version_and_changelog() -> None:
    assert vinsynlib.__version__ == "0.8.1"
    headings = [
        line
        for line in read("CHANGELOG.md").splitlines()
        if line.startswith("## [")
    ]
    assert headings[:4] == [
        "## [0.8.1] — 2027-01-01",
        "## [0.8.0] — 2026-12-26",
        "## [0.7.1] — 2026-12-25",
        "## [0.7.0] — 2026-12-24",
    ]
    section = (
        read("CHANGELOG.md")
        .split("## [0.8.0]", 1)[1]
        .split("## [0.7.1]", 1)[0]
    )
    for term in (
        "**stricter**",
        "PreviewHost",
        "FolderImport",
        "DedupeScreen",
        "0.9",
    ):
        assert term in section


def test_readme_has_current_floor_and_module_tree() -> None:
    text = read("README.md")
    assert "release is 0.8.1" in text
    assert "vinsynlib>=0.8.1" in text
    assert "ui/dedupe.py" in text and "ui/folderimport.py" in text
    assert "## LibraryScreen 0.8" in text


def test_todo_records_but_does_not_close_consumer_adoption() -> None:
    text = read("TODO.md")
    assert "## Status, 0.8.0" in text
    section = text.split("## Status, 0.8.0", 1)[1].split("## Status,", 1)[0]
    for name in ("tg500ed", "kwsed", "emorphed", "rxved", "p2ked"):
        assert name in section
    assert "open" in section.casefold()
    assert "## Status, 0.7.0" in text
