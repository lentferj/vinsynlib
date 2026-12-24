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

"""The ingest progress window: counters, stop request, closing."""

from __future__ import annotations

from typing import cast

from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib.ui import ingest as ingestui


class Host(App[None]):
    def __init__(self, screen: ingestui.IngestProgressScreen) -> None:
        super().__init__()
        self.progress_screen = screen

    def compose(self) -> ComposeResult:
        yield Static("home")

    def on_mount(self) -> None:
        self.push_screen(self.progress_screen)


def text(screen: ingestui.IngestProgressScreen, name: str) -> str:
    return str(screen.query_one(f"#ingest-progress-{name}", Static).render())


async def test_progress_shows_the_counters_and_the_current_item() -> None:
    screen = ingestui.IngestProgressScreen("parsing")
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        assert text(screen, "title") == "parsing 0/0"
        assert text(screen, "current") == "preparing ..."
        screen.set_progress(2, 5, "Disk1/a.syx")
        await pilot.pause()
        assert text(screen, "title") == "parsing 2/5"
        assert text(screen, "current") == "Disk1/a.syx"


async def test_escape_asks_once_to_stop_after_the_current_unit() -> None:
    stops: list[int] = []
    screen = ingestui.IngestProgressScreen(
        on_stop=lambda: stops.append(1), unit_word="bank"
    )
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert screen.should_stop is True
        assert text(screen, "status") == "stopping after the current bank ..."
        await pilot.press("q")
        await pilot.pause()
        assert stops == [1]
        assert pilot.app.screen is screen


async def test_dismiss_if_present_closes_it_once() -> None:
    screen = ingestui.IngestProgressScreen()
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        assert screen.dismiss_if_present() is True
        await pilot.pause()
        assert pilot.app.screen is not screen
        assert screen.dismiss_if_present() is False
        app = cast(Host, pilot.app)
        assert len(app.screen_stack) == 1


async def test_updates_before_mount_are_shown_at_mount() -> None:
    screen = ingestui.IngestProgressScreen()
    screen.set_progress(1, 3, "x.syx")
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        assert text(screen, "title") == "importing 1/3"
