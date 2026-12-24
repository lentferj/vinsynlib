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

"""The neutral word lists, exactly, and the classifier's edges."""

from __future__ import annotations

from vinsynlib.ui import status


def test_exports() -> None:
    assert status.__all__ == [
        "ATTENTION_WORDS",
        "WARNING_WORDS",
        "status_class",
    ]


def test_the_lists_are_the_device_neutral_union() -> None:
    assert status.ATTENTION_WORDS == (
        "connecting",
        "scanning",
        "reading",
        "reloading",
        "loading",
        "importing",
        "resolving",
        "probing",
        "preparing",
        "writing",
        "taking",
        "checking",
        "cancelling",
        "please wait",
        "still resolving",
        "found ",
        "staging",
        "waiting",
    )
    assert status.WARNING_WORDS == (
        "refused",
        "failed",
        "failure",
        "error",
        "locked",
        "offline",
        "cannot",
        "mismatch",
        "timeout",
        "not ready",
        "not armed",
        "missing",
        "unsupported",
        "incomplete",
        "corrupt",
        "truncated",
    )
    for phrase in ("no tg500 answered", "protect is on", "no unit"):
        assert phrase not in status.WARNING_WORDS


def test_refused_flag_beats_attention_flag() -> None:
    assert status.status_class("x", refused=True, attention=True) == "refused"


def test_injected_words_match_case_insensitively() -> None:
    assert (
        status.status_class("Bulk Writes Ignored", warning_words=("BULK",))
        == "refused"
    )


def test_an_empty_list_switches_a_colour_off() -> None:
    assert status.status_class("write failed", warning_words=()) == ""
    assert status.status_class("loading", attention_words=()) == ""


def test_empty_text() -> None:
    assert status.status_class("") == ""


def test_the_module_needs_no_textual() -> None:
    for value in vars(status).values():
        module = getattr(value, "__module__", "") or ""
        name = getattr(value, "__name__", "") or ""
        assert not module.startswith("textual")
        assert not name.startswith("textual")
