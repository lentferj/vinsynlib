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

"""Busy popup edges: ids, messages, swallow, logging, groups."""

from __future__ import annotations

import logging
import threading
from typing import Any, ClassVar, cast

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib.ui import busy


class Host(App[None]):
    BINDINGS: ClassVar[list[Any]] = [
        ("w", "write", "Write"),
        ("x", "other", "Other"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.writes = 0
        self.others = 0

    def compose(self) -> ComposeResult:
        yield Static("home")

    def action_write(self) -> None:
        self.writes += 1

    def action_other(self) -> None:
        self.others += 1


class Custom(busy.BusyScreen):
    prefix: ClassVar[str] = "mine"


def test_exports_and_group() -> None:
    assert busy.__all__ == ["BUSY_GROUP", "BusyScreen", "run_busy"]
    assert busy.BUSY_GROUP == "busy"
    screen = busy.BusyScreen()
    assert screen.swallow == ("escape", "q", "w")
    assert screen.message == "Working ..."


def test_set_message_before_mount_is_kept() -> None:
    screen = busy.BusyScreen("first")
    screen.set_message("second")
    assert screen.message == "second"


async def test_the_screen_class_and_its_ids_are_used() -> None:
    release = threading.Event()
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        screen = busy.run_busy(
            app,
            lambda: release.wait(5),
            title="Backing up",
            message="Copying",
            screen_class=Custom,
        )
        await pilot.pause()
        assert isinstance(screen, Custom)
        assert app.screen is screen
        title = screen.query_one("#mine-title", Static)
        status = screen.query_one("#mine-status", Static)
        assert str(title.render()) == "Backing up"
        assert str(status.render()) == "Copying"
        screen.query_one("#mine-spinner")
        screen.query_one("#mine-dialog")
        assert [w.group for w in app.workers] == ["busy"]
        release.set()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.screen is not screen


async def test_waiting_text_and_other_keys_pass_through() -> None:
    release = threading.Event()
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        screen = busy.BusyScreen("Working", waiting="Hold on")
        app.push_screen(screen)
        await pilot.pause()
        for key in ("escape", "q", "w"):
            await pilot.press(key)
        await pilot.pause()
        assert app.screen is screen
        assert app.writes == 0
        assert screen.message == "Hold on"
        release.set()


async def test_an_empty_swallow_list_eats_nothing() -> None:
    release = threading.Event()
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        screen = busy.run_busy(
            app, lambda: release.wait(5), message="Copying", swallow=()
        )
        await pilot.pause()
        await pilot.press("w")
        await pilot.pause()
        assert screen.swallow == ()
        assert screen.message == "Copying"
        release.set()
        await app.workers.wait_for_complete()


async def test_an_error_without_on_done_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fail() -> None:
        raise ValueError("bad dump")

    caplog.set_level(logging.ERROR, logger="vinsynlib.ui.busy")
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        busy.run_busy(app, fail)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert not isinstance(app.screen, busy.BusyScreen)
    assert "busy work failed with no on_done handler: bad dump" in caplog.text


async def test_inline_errors_go_to_on_done() -> None:
    got: list[BaseException | None] = []

    def fail() -> None:
        raise RuntimeError("widget")

    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        busy.run_busy(
            app, fail, lambda _r, error: got.append(error), thread=False
        )
        await app.workers.wait_for_complete()
        await pilot.pause()
    assert len(got) == 1
    assert isinstance(got[0], RuntimeError)


async def test_on_done_runs_even_when_the_popup_is_not_on_top() -> None:
    release = threading.Event()
    done: list[object] = []
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        busy.run_busy(
            app, lambda: release.wait(5), lambda r, e: done.append((r, e))
        )
        await pilot.pause()
        other = busy.BusyScreen("another modal", swallow=())
        app.push_screen(other)
        await pilot.pause()
        release.set()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.screen is other
        assert done == [(True, None)]
        app.pop_screen()
        await pilot.pause()
        await pilot.pause()
        assert not isinstance(app.screen, busy.BusyScreen)
        assert len(app.screen_stack) == 1
