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

"""status_class: which colour a status sentence gets."""

from __future__ import annotations

from vinsynlib.ui import status


def test_flags_win_over_the_wording() -> None:
    assert status.status_class("all fine", refused=True) == "refused"
    assert status.status_class("all fine", attention=True) == "attention"
    assert status.status_class("write failed", attention=True) == "attention"


def test_a_refusal_word_beats_a_work_word() -> None:
    assert status.status_class("import refused: reading ...") == "refused"


def test_work_in_progress_is_attention() -> None:
    assert status.status_class("Importing 3/10 ...") == "attention"
    assert status.status_class("staging pack.zip") == "attention"


def test_plain_news_has_no_class() -> None:
    assert status.status_class("library: 12 records") == ""


def test_a_project_adds_its_own_words() -> None:
    words = (*status.WARNING_WORDS, "protect is on")
    assert status.status_class("Protect is ON") == ""
    assert (
        status.status_class("Protect is ON", warning_words=words) == "refused"
    )
    busy = (*status.ATTENTION_WORDS, "dumping")
    assert status.status_class("dumping bank A", attention_words=busy) == (
        "attention"
    )
