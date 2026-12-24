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

"""Structured help: the text layout and the ? window."""

from __future__ import annotations

from typing import cast

from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib.ui import help as helpui

SECTIONS: helpui.HelpSections = (
    ("Moving", (("↑↓", "move"), ("enter", "open the row"))),
    ("Library", (("H", "hide the row"),)),
)


def test_format_help_aligns_keys_and_descriptions() -> None:
    assert helpui.format_help(SECTIONS) == (
        "Moving\n"
        "  ↑↓            move\n"
        "  enter         open the row\n"
        "\n"
        "Library\n"
        "  H             hide the row\n"
    )


def test_a_long_description_wraps_under_its_column() -> None:
    sections: helpui.HelpSections = (
        ("S", (("k", "one two three four five six seven eight"),)),
    )
    assert helpui.format_help(sections, width=36) == (
        "S\n"
        "  k             one two three four\n"
        "                five six seven eight\n"
    )


def test_render_help_adds_the_callers_footer() -> None:
    assert helpui.render_help(SECTIONS, footer="Demo mode is safe.") == (
        helpui.format_help(SECTIONS) + "\nDemo mode is safe.\n"
    )
    assert helpui.render_help(SECTIONS) == helpui.format_help(SECTIONS)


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


async def test_the_window_shows_the_sections_and_closes_on_question_mark() -> (
    None
):
    screen = helpui.HelpModal(SECTIONS, title="Library — keys")
    async with HelpApp(screen).run_test() as pilot:
        await pilot.pause()
        body = screen.query_one("#help", Static)
        assert str(body.render()).rstrip("\n") == (
            helpui.format_help(SECTIONS).rstrip("\n")
        )
        title = screen.query_one("#help-title", Static)
        assert str(title.render()) == "Library — keys"
        await pilot.press("question_mark")
        await pilot.pause()
        assert cast(HelpApp, pilot.app).closed
