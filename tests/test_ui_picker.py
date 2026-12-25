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

"""The shared file/folder picker, driven through a pilot app."""

from __future__ import annotations

import os
from pathlib import Path
from typing import cast

import pytest
from textual.app import App, ComposeResult
from textual.coordinate import Coordinate
from textual.widgets import DataTable

from vinsynlib.ui import picker

UNSET = "<unset>"


class PickerApp(App[None]):
    def __init__(self, screen: picker.FilePickerScreen) -> None:
        super().__init__()
        self.picker = screen
        self.answer: str | None = UNSET

    def compose(self) -> ComposeResult:
        yield from []

    def on_mount(self) -> None:
        def done(answer: str | None) -> None:
            self.answer = answer

        self.push_screen(self.picker, done)


def tree(root: Path) -> Path:
    (root / "Banks").mkdir()
    (root / "drums").mkdir()
    (root / "drums" / "kick.syx").write_bytes(b"k")
    for name in ("b.txt", "a.syx", "Z.SYX"):
        (root / name).write_bytes(b"x")
    return root


def labels(screen: picker.FilePickerScreen) -> list[str]:
    table = screen.query_one(f"#{screen.TABLE_ID}", DataTable)
    return [
        str(table.get_cell_at(Coordinate(row, 0)))
        for row in range(table.row_count)
    ]


async def test_folders_first_then_priority_suffixes(tmp_path: Path) -> None:
    screen = picker.FilePickerScreen(
        start=str(tree(tmp_path)), priority_suffixes=(".syx",)
    )
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        assert labels(screen) == [
            "..",
            "Banks/",
            "drums/",
            "a.syx",
            "Z.SYX",
            "b.txt",
        ]


async def test_priority_suffixes_keep_callers_order(tmp_path: Path) -> None:
    for name in ("b.mid", "a.mid", "z.syx", "m.txt", "c.sysex"):
        (tmp_path / name).write_bytes(b"x")
    screen = picker.FilePickerScreen(
        start=str(tmp_path), priority_suffixes=(".syx", ".mid", ".sysex")
    )
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        assert labels(screen) == [
            "..",
            "z.syx",
            "a.mid",
            "b.mid",
            "c.sysex",
            "m.txt",
        ]


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX permissions and a non-root user",
)
async def test_an_unreadable_start_folder_opens_at_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "here.syx").write_bytes(b"x")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))
    try:
        screen = picker.FilePickerScreen(start=str(locked))
        async with PickerApp(screen).run_test() as pilot:
            await pilot.pause()
            assert screen.folder == home
            assert screen.start == home
            assert labels(screen) == ["..", "here.syx"]
            await pilot.press("home")
            await pilot.pause()
            assert screen.folder == home
    finally:
        locked.chmod(0o755)


async def test_enter_on_a_file_answers_its_absolute_path(
    tmp_path: Path,
) -> None:
    screen = picker.FilePickerScreen(start=str(tree(tmp_path)))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        for _ in range(3):
            await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        app = cast(PickerApp, pilot.app)
        assert app.answer == os.path.abspath(tmp_path / "a.syx")
        assert screen.last_row == 3
        assert screen.remembered_folder == os.path.abspath(tmp_path)


async def test_typing_filters_and_backspace_erases(tmp_path: Path) -> None:
    screen = picker.FilePickerScreen(start=str(tree(tmp_path)))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("s", "y")
        await pilot.pause()
        assert labels(screen) == ["..", "a.syx", "Z.SYX"]
        await pilot.press("backspace", "backspace")
        await pilot.pause()
        assert len(labels(screen)) == 6
        assert screen.folder == tmp_path


async def test_backspace_with_no_filter_goes_up_and_home_comes_back(
    tmp_path: Path,
) -> None:
    root = tree(tmp_path)
    screen = picker.FilePickerScreen(start=str(root / "drums"))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        assert labels(screen) == ["..", "kick.syx"]
        await pilot.press("backspace")
        await pilot.pause()
        assert screen.folder == root
        await pilot.press("home")
        await pilot.pause()
        assert screen.folder == root / "drums"


async def test_ctrl_d_answers_the_folder_even_while_filtering(
    tmp_path: Path,
) -> None:
    screen = picker.FilePickerScreen(
        start=str(tree(tmp_path) / "drums"), allow_directories=True
    )
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("x", "y", "z")
        await pilot.press("ctrl+d")
        await pilot.pause()
        app = cast(PickerApp, pilot.app)
        assert app.answer == os.path.abspath(tmp_path / "drums")
        assert screen.remembered_folder == os.path.abspath(tmp_path)


async def test_ctrl_d_does_nothing_unless_folders_are_allowed(
    tmp_path: Path,
) -> None:
    screen = picker.FilePickerScreen(start=str(tree(tmp_path)))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("ctrl+d")
        await pilot.pause()
        app = cast(PickerApp, pilot.app)
        assert app.answer == UNSET
        assert app.screen is screen


async def test_q_cancels_only_with_an_empty_filter(tmp_path: Path) -> None:
    screen = picker.FilePickerScreen(start=str(tree(tmp_path)))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("a", "q")
        await pilot.pause()
        app = cast(PickerApp, pilot.app)
        assert app.answer == UNSET
        await pilot.press("backspace", "backspace", "q")
        await pilot.pause()
        assert app.answer is None


async def test_escape_always_cancels(tmp_path: Path) -> None:
    screen = picker.FilePickerScreen(start=str(tree(tmp_path)))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("a", "escape")
        await pilot.pause()
        assert cast(PickerApp, pilot.app).answer is None
