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

"""Picker edges: aliases, labels, refresh, failures, start, literals."""

from __future__ import annotations

import os
from pathlib import Path
from typing import cast

import pytest
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Label, Static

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


def labels(screen: picker.FilePickerScreen) -> list[str]:
    table = screen.query_one(f"#{screen.TABLE_ID}", DataTable)
    return [
        str(table.get_cell_at(Coordinate(row, 0)))
        for row in range(table.row_count)
    ]


def status(screen: picker.FilePickerScreen) -> str:
    return str(screen.query_one(f"#{screen.STATUS_ID}", Static).render())


def test_exports_and_ids() -> None:
    assert picker.__all__ == ["FilePickerScreen", "start_folder"]
    assert picker.FilePickerScreen.TABLE_ID == "picker-table"
    assert picker.FilePickerScreen.FOLDER_ID == "picker-folder"
    assert picker.FilePickerScreen.STATUS_ID == "picker-status"


def test_ctrl_d_is_labelled_use_this_folder() -> None:
    bindings = [
        b for b in picker.FilePickerScreen.BINDINGS if isinstance(b, Binding)
    ]
    ctrl_d = [b for b in bindings if b.key == "ctrl+d"]
    assert len(ctrl_d) == 1
    assert ctrl_d[0].action == "select_folder"
    assert ctrl_d[0].description == "Use this folder"


def test_start_folder(tmp_path: Path) -> None:
    file = tmp_path / "x.syx"
    file.write_bytes(b"x")
    home = str(Path.home())
    assert picker.start_folder(str(tmp_path)) == os.path.abspath(tmp_path)
    assert picker.start_folder(str(file)) == os.path.abspath(tmp_path)
    assert picker.start_folder("") == home
    assert picker.start_folder("   ") == home
    assert picker.start_folder(str(tmp_path / "gone")) == home


def test_remembered_folder_before_any_answer(tmp_path: Path) -> None:
    screen = picker.FilePickerScreen(start=str(tmp_path))
    assert screen.remembered_folder == os.path.abspath(tmp_path)
    assert screen.start == tmp_path
    assert screen.allow_directories is False


@pytest.mark.parametrize(
    "action", ["select_directory", "pick_folder", "choose_directory"]
)
async def test_every_family_name_for_the_folder_answer(
    tmp_path: Path, action: str
) -> None:
    screen = picker.FilePickerScreen(
        start=str(tmp_path), allow_directories=True
    )
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        getattr(screen, f"action_{action}")()
        await pilot.pause()
        app = cast(PickerApp, pilot.app)
        assert app.answer == os.path.abspath(tmp_path)


async def test_the_default_title_and_the_hint(tmp_path: Path) -> None:
    screen = picker.FilePickerScreen(
        start=str(tmp_path), allow_directories=True
    )
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        assert str(screen.query_one(Label).render()) == "Open a file"
        texts = [str(w.render()) for w in screen.query(Static)]
        assert any("ctrl+d use this folder" in text for text in texts)
        assert any("home start" in text for text in texts)


async def test_without_priority_files_sort_by_name_only(
    tmp_path: Path,
) -> None:
    for name in ("b.txt", "a.syx", "Z.SYX"):
        (tmp_path / name).write_bytes(b"x")
    screen = picker.FilePickerScreen(start=str(tmp_path))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        assert labels(screen) == ["..", "a.syx", "b.txt", "Z.SYX"]


async def test_r_refreshes_only_with_an_empty_filter(tmp_path: Path) -> None:
    (tmp_path / "a.syx").write_bytes(b"x")
    screen = picker.FilePickerScreen(start=str(tmp_path))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        (tmp_path / "new.syx").write_bytes(b"x")
        await pilot.press("r")
        await pilot.pause()
        assert labels(screen) == ["..", "a.syx", "new.syx"]
        await pilot.press("n", "r")
        await pilot.pause()
        assert status(screen) == "no entry matches 'nr'"


async def test_a_filter_with_no_match_says_so_and_enter_stays(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.syx").write_bytes(b"x")
    screen = picker.FilePickerScreen(start=str(tmp_path))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("z", "q")
        await pilot.pause()
        assert status(screen) == "no entry matches 'zq'"
        await pilot.press("enter")
        await pilot.pause()
        assert screen.folder == tmp_path
        assert cast(PickerApp, pilot.app).answer == UNSET
        await pilot.press("backspace")
        await pilot.pause()
        assert status(screen) == "no entry matches 'z'"


async def test_entering_a_folder_clears_the_filter(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "in.syx").write_bytes(b"x")
    screen = picker.FilePickerScreen(start=str(tmp_path))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("s", "u")
        await pilot.press("down", "enter")
        await pilot.pause()
        assert screen.folder == tmp_path / "sub"
        assert labels(screen) == ["..", "in.syx"]
        assert status(screen) == ""


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a POSIX non-root user",
)
async def test_an_unreadable_folder_is_a_message_not_a_move(
    tmp_path: Path,
) -> None:
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(0o000)
    screen = picker.FilePickerScreen(start=str(tmp_path))
    try:
        async with PickerApp(screen).run_test() as pilot:
            await pilot.pause()
            await pilot.press("down", "enter")
            await pilot.pause()
            assert screen.folder == tmp_path
            assert status(screen).startswith(f"Cannot read {blocked}")
    finally:
        blocked.chmod(0o700)


async def test_names_are_shown_literally(tmp_path: Path) -> None:
    (tmp_path / "take[1].syx").write_bytes(b"x")
    screen = picker.FilePickerScreen(start=str(tmp_path))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        table = screen.query_one(f"#{screen.TABLE_ID}", DataTable)
        shown = [table.render_line(line).text for line in range(4)]
        assert any("take[1].syx" in text for text in shown)


async def test_start_row_puts_the_cursor_back(tmp_path: Path) -> None:
    for name in ("a.syx", "b.syx", "c.syx"):
        (tmp_path / name).write_bytes(b"x")
    screen = picker.FilePickerScreen(start=str(tmp_path), start_row=2)
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        app = cast(PickerApp, pilot.app)
        assert app.answer == os.path.abspath(tmp_path / "b.syx")


async def test_backspace_at_the_root_stays_at_the_root() -> None:
    root = Path(os.path.abspath(os.sep))
    screen = picker.FilePickerScreen(start=str(root))
    async with PickerApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("backspace")
        await pilot.pause()
        assert screen.folder == root
        assert cast(PickerApp, pilot.app).answer == UNSET
