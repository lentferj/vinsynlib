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

"""Help edges: long keys, paragraphs, footers, keys that close it."""

from __future__ import annotations

from typing import cast

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib.ui import help as helpui
from vinsynlib.ui.hints import KeyHints

SECTIONS: helpui.HelpSections = (("S", (("k", "do it"),)),)


def test_exports() -> None:
    assert helpui.__all__ == [
        "HelpModal",
        "HelpSections",
        "format_help",
        "render_help",
    ]


def test_a_key_too_wide_for_its_column_gets_its_own_line() -> None:
    sections: helpui.HelpSections = (
        ("S", (("ctrl+shift+home", "first row"), ("abcdefghijklm", "x"))),
    )
    assert helpui.format_help(sections) == (
        "S\n  ctrl+shift+home\n                first row\n  abcdefghijklm x\n"
    )


def test_a_row_without_a_key_is_a_paragraph() -> None:
    sections: helpui.HelpSections = (("S", (("", "plain words"),)),)
    assert helpui.format_help(sections) == "S\n                plain words\n"


def test_no_line_ends_in_spaces() -> None:
    sections: helpui.HelpSections = (("S", (("k", ""), ("", ""))),)
    text = helpui.format_help(sections)
    assert text == "S\n  k\n\n"
    assert all(line == line.rstrip() for line in text.split("\n"))


def test_the_description_column_never_gets_narrower_than_twenty() -> None:
    sections: helpui.HelpSections = (("S", (("k", "a " * 15),)),)
    lines = helpui.format_help(sections, width=10).split("\n")
    assert lines[1] == "  k             a a a a a a a a a a"


def test_a_long_footer_is_wrapped_to_the_width() -> None:
    footer = "one two three four five six"
    text = helpui.render_help(SECTIONS, footer=footer, width=20)
    assert text.endswith("\none two three four\nfive six\n")


def test_no_default_prose() -> None:
    text = helpui.render_help(SECTIONS)
    assert "Demo" not in text
    assert "MIDI" not in text


class HelpApp(App[None]):
    def __init__(self, screen: helpui.HelpModal) -> None:
        super().__init__()
        self.help = screen
        self.closed = False

    def compose(self) -> ComposeResult:
        yield from []

    def on_mount(self) -> None:
        def closed(_: None) -> None:
            self.closed = True

        self.push_screen(self.help, closed)


@pytest.mark.parametrize("key", ["escape", "q", "question_mark"])
async def test_each_close_key(key: str) -> None:
    async with HelpApp(helpui.HelpModal(SECTIONS)).run_test() as pilot:
        await pilot.pause()
        await pilot.press(key)
        await pilot.pause()
        assert cast(HelpApp, pilot.app).closed


async def test_no_title_widget_without_a_title_and_a_footer_shown() -> None:
    screen = helpui.HelpModal(SECTIONS, footer="Read the manual.")
    async with HelpApp(screen).run_test() as pilot:
        await pilot.pause()
        assert not screen.query("#help-title")
        body = str(screen.query_one("#help", Static).render())
        assert body.rstrip("\n").endswith("Read the manual.")
        legend = screen.query_one(KeyHints)
        assert "? / esc / q close" in legend.blocks
        assert screen.sections == SECTIONS


async def test_markup_in_help_text_is_shown_literally() -> None:
    sections: helpui.HelpSections = (("[b]S[/b]", (("[", "bank down"),)),)
    screen = helpui.HelpModal(sections)
    async with HelpApp(screen).run_test() as pilot:
        await pilot.pause()
        body = str(screen.query_one("#help", Static).render())
        assert "[b]S[/b]" in body
