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

"""Progress window edges: colours, clamping, bar, legend, stacking."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from textual.app import App, ComposeResult
from textual.screen import ModalScreen
from textual.widgets import ProgressBar, Static

from vinsynlib.ui import ingest as ingestui
from vinsynlib.ui.hints import KeyHints


class Host(App[None]):
    def __init__(self, screen: ingestui.IngestProgressScreen) -> None:
        super().__init__()
        self.progress_screen = screen

    def compose(self) -> ComposeResult:
        yield Static("home")

    def on_mount(self) -> None:
        self.push_screen(self.progress_screen)


class Other(ModalScreen[None]):
    def compose(self) -> ComposeResult:
        yield Static("other")


def widget(screen: ingestui.IngestProgressScreen, name: str) -> Static:
    return screen.query_one(f"#ingest-progress-{name}", Static)


def test_exports_and_defaults() -> None:
    assert ingestui.__all__ == ["IngestProgressScreen"]
    screen = ingestui.IngestProgressScreen()
    assert (screen.verb, screen.unit_word) == ("importing", "file")
    assert screen.should_stop is False
    assert ingestui.IngestProgressScreen("").verb == "importing"


def test_counters_are_clamped_and_paths_become_text() -> None:
    screen = ingestui.IngestProgressScreen()
    screen.set_progress(-3, -1, Path("a") / "b.syx")
    assert (screen.done, screen.total) == (0, 0)
    assert screen.current == str(Path("a") / "b.syx")


def test_a_never_mounted_window_is_not_present() -> None:
    screen = ingestui.IngestProgressScreen()
    assert screen.dismiss_if_present() is False
    screen.request_stop()
    assert screen.should_stop is True


async def test_status_colours_follow_the_wording() -> None:
    screen = ingestui.IngestProgressScreen()
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        screen.set_status("Disk2.zip: corrupt zip archive")
        await pilot.pause()
        assert widget(screen, "status").has_class("refused")
        screen.set_status("reading Disk3")
        await pilot.pause()
        status = widget(screen, "status")
        assert status.has_class("attention")
        assert not status.has_class("refused")
        screen.set_status("done")
        await pilot.pause()
        assert not widget(screen, "status").classes & {"attention", "refused"}


async def test_a_stop_request_is_orange_even_without_a_work_word() -> None:
    screen = ingestui.IngestProgressScreen()
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        screen.request_stop()
        await pilot.pause()
        assert widget(screen, "status").has_class("attention")
        screen.set_status("3 of 9 done")
        await pilot.pause()
        assert widget(screen, "status").has_class("attention")


async def test_the_bar_and_the_legend() -> None:
    screen = ingestui.IngestProgressScreen(unit_word="unit")
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        bar = screen.query_one("#ingest-progress-bar", ProgressBar)
        assert bar.total == 1
        screen.set_progress(7, 4)
        await pilot.pause()
        assert (bar.total, bar.progress) == (4, 4)
        legend = screen.query_one(KeyHints)
        assert legend.blocks == ("esc / q stop after this unit",)


async def test_the_verb_can_change_while_running() -> None:
    screen = ingestui.IngestProgressScreen()
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        screen.set_progress(1, 2)
        screen.verb = "committing"
        await pilot.pause()
        assert str(widget(screen, "title").render()) == "committing 1/2"


async def test_a_failing_stop_callback_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def boom() -> None:
        raise RuntimeError("worker gone")

    caplog.set_level(logging.ERROR, logger="vinsynlib.ui.ingest")
    screen = ingestui.IngestProgressScreen(on_stop=boom)
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert screen.should_stop is True
    assert "worker gone" in caplog.text


async def test_below_another_screen_it_leaves_when_back_on_top() -> None:
    screen = ingestui.IngestProgressScreen()
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        other = Other()
        pilot.app.push_screen(other)
        await pilot.pause()
        assert screen.dismiss_if_present() is False
        await pilot.pause()
        assert pilot.app.screen is other
        pilot.app.pop_screen()
        await pilot.pause()
        await pilot.pause()
        assert screen not in pilot.app.screen_stack
        assert len(pilot.app.screen_stack) == 1


async def test_updates_after_removal_do_not_raise() -> None:
    screen = ingestui.IngestProgressScreen()
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        screen.dismiss_if_present()
        await pilot.pause()
        screen.set_progress(3, 3, "late.syx")
        screen.set_status("late")
        assert screen.done == 3
