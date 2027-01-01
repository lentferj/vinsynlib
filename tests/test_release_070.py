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

"""The 0.7.0 release bookkeeping: version, changelog, README, TODO."""

from __future__ import annotations

import os

import vinsynlib

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)


def read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


def section_070() -> str:
    text = read("CHANGELOG.md")
    start = text.index("## [0.7.0]")
    end = text.index("## [0.6.1]")
    return text[start:end]


def test_the_version_is_081() -> None:
    assert vinsynlib.__version__ == "0.8.1"


def test_the_changelog_has_081_080_071_070() -> None:
    text = read("CHANGELOG.md")
    headings = [line for line in text.splitlines() if line.startswith("## [")]
    assert headings[:4] == [
        "## [0.8.1] — 2027-01-01",
        "## [0.8.0] — 2026-12-26",
        "## [0.7.1] — 2026-12-25",
        "## [0.7.0] — 2026-12-24",
    ]


def test_the_changelog_names_every_new_module() -> None:
    section = section_070()
    for name in (
        "staging.py",
        "ingest.py",
        "similarity.py",
        "syxdb.py",
        "ui/busy.py",
        "ui/status.py",
        "ui/hints.py",
        "ui/picker.py",
        "ui/help.py",
        "ui/detail.py",
        "ui/ingest.py",
    ):
        assert f"`{name}`" in section, name


def test_the_readme_points_at_081() -> None:
    readme = read("README.md")
    assert "vinsynlib>=0.8.1" in readme
    assert "release is 0.8.1" in readme
    assert "vinsynlib>=0.7.1" not in readme
