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

"""The busy popup and run_busy, in a pilot app."""

from __future__ import annotations

import threading
from typing import Any, ClassVar, cast

from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib.ui import busy


class Host(App[None]):
    """An app with a write key the popup must keep away from."""

    BINDINGS: ClassVar[list[Any]] = [("w", "write", "Write")]

    def __init__(self) -> None:
        super().__init__()
        self.writes = 0
        self.done: list[tuple[object, BaseException | None, bool]] = []

    def compose(self) -> ComposeResult:
        yield Static("home")

    def action_write(self) -> None:
        self.writes += 1

    def record(self, result: object, error: BaseException | None) -> None:
        on_top = isinstance(self.screen, busy.BusyScreen)
        self.done.append((result, error, on_top))


async def test_threaded_work_reports_after_the_popup_is_gone() -> None:
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        screen = busy.run_busy(app, lambda: 42, app.record)
        assert isinstance(screen, busy.BusyScreen)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.done == [(42, None, False)]


async def test_an_error_goes_to_on_done() -> None:
    def fail() -> int:
        raise OSError("port gone")

    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        busy.run_busy(app, fail, app.record)
        await app.workers.wait_for_complete()
        await pilot.pause()
        ((result, error, on_top),) = app.done
        assert result is None
        assert isinstance(error, OSError)
        assert on_top is False


async def test_inline_work_runs_on_the_ui_thread() -> None:
    seen: list[bool] = []

    def work() -> str:
        seen.append(threading.current_thread() is threading.main_thread())
        return "ok"

    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        busy.run_busy(app, work, app.record, thread=False)
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert seen == [True]
        assert app.done == [("ok", None, False)]


async def test_the_write_key_is_swallowed_while_busy() -> None:
    release = threading.Event()
    async with Host().run_test() as pilot:
        app = cast(Host, pilot.app)
        screen = busy.run_busy(
            app, lambda: release.wait(5), app.record, message="Reading"
        )
        await pilot.pause()
        await pilot.press("w")
        await pilot.pause()
        assert app.writes == 0
        assert screen.message == "Still working; please wait ..."
        release.set()
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("w")
        assert app.writes == 1
