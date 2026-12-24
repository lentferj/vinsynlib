# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# vinsynlib is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
#
# vinsynlib is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
# FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for
# more details.

"""The 0.7.0 changelog names the API and the behaviour adopters meet."""

from __future__ import annotations

import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)


def read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


def section_070() -> str:
    """The 0.7.0 section with line wrapping folded into single spaces."""
    text = read("CHANGELOG.md")
    section = text[text.index("## [0.7.0]") : text.index("## [0.6.1]")]
    return " ".join(section.split())


def test_the_public_names_are_in_the_changelog() -> None:
    section = section_070()
    for name in (
        "stage_import_source",
        "temp_prefix",
        "parse_staged",
        "commit_units",
        "import_path",
        "HiddenSounds",
        "hide",
        "restore",
        "hidden_sounds",
        "digest_scheme",
        "reindex",
        "clear_records",
        "backup_to",
        "clear_library",
        "find_similar",
        "SimilaritySpec",
        "run_busy",
        "status_class",
        "enforce_cap",
        "FilePickerScreen",
        "HelpModal",
        "RecordDetailScreen",
        "compare_lines",
        "IngestProgressScreen",
    ):
        assert name in section, name


def test_the_behaviour_notes_for_adopters_are_there() -> None:
    section = section_070()
    assert "### Behaviour notes for adopters" in section
    for phrase in (
        "symlinked directory not followed",
        "broken symlink",
        "maximum archive depth",
        "remembered_folder",
        "dismiss",
        "A → B",
    ):
        assert phrase in section, phrase
    assert "**stricter**" not in section


def test_old_entries_are_untouched() -> None:
    text = read("CHANGELOG.md")
    assert text.count("## [0.6.1] — 2026-12-13") == 1
    assert text.count("## [0.6.0] — 2026-12-11") == 1


def test_todo_records_the_release_a_status() -> None:
    todo = read("TODO.md")
    assert "## Status, 0.7.0" in todo
    status = todo[todo.index("## Status, 0.7.0") :]
    status = " ".join(status[: status.index("---")].split())
    for word in ("tg500ed", "kwsed", "emorphed", "rxved", "0.8.0"):
        assert word in status, word
