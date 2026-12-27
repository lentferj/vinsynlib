# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""B01: compatibility dispatch and row-removal disambiguation."""

from __future__ import annotations

from typing import Any

import pytest
from textual.widgets import DataTable

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.browser import BrowserApp
from vinsynlib.ui.library import LibraryScreen


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 3)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:1].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 8))


def store(*, twins: bool = False) -> SyxLibrary:
    lib = SyxLibrary(":memory:", codec=Codec())
    lib.insert_record(b"A\x01\x02", kind="patch")
    lib.insert_record(b"A\x03\x04" if twins else b"B\x03\x04", kind="patch")
    return lib


async def test_legacy_override_and_public_wrapper_both_work() -> None:
    class Legacy(LibraryScreen):
        def _visible_records(self) -> list[Any]:
            return super()._visible_records()[-1:]

    screen = Legacy(store())
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert [row.id for row in screen.current_rows()] == [2]
        assert [row.id for row in screen.visible_records()] == [2]


async def test_twins_are_renumbered_after_a_drop() -> None:
    lib = store(twins=True)
    screen = LibraryScreen(lib)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        record = screen.cursor_record()
        assert record is not None
        assert screen.display_name(record) == "A #1"
        lib.hide(record.id)
        screen.drop_row(record)
        await pilot.pause()
        assert screen.display_name(screen.cursor_record()) == "A"
        assert screen.query_one("#library-table", DataTable).row_count == 1
        assert not screen._refilling


async def test_selected_record_has_the_old_empty_refusal() -> None:
    lib = SyxLibrary(":memory:", codec=Codec())
    screen = LibraryScreen(lib)
    app = BrowserApp()
    async with app.run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert screen.cursor_record() is None
        assert screen.selected_record() is None
        assert app.last_status == "no record selected"
        assert app.last_status_refused


async def test_choose_policy_preserves_cancellation_message() -> None:
    screen = LibraryScreen(store())
    answered: list[Any] = []
    app = BrowserApp()
    async with app.run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.choose_policy(answered.append, cancelled="capture cancelled")
        await pilot.press("escape")
        await pilot.pause()
        assert not answered
        assert app.last_status == "capture cancelled"


@pytest.mark.parametrize("twins", [False, True])
async def test_drop_preserves_scrolled_viewport_and_preview_anchor(
    twins: bool,
) -> None:
    lib = SyxLibrary(":memory:", codec=Codec())
    for n in range(80):
        name = f"Invented {50 if twins and n == 51 else n}"
        lib.insert_record(b"A\x01\x02", kind="patch", name=name)
    screen = LibraryScreen(lib)
    async with BrowserApp().run_test(size=(80, 24)) as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        table.move_cursor(row=50)
        await pilot.pause()
        saved = table.scroll_y
        assert saved > 0
        record = screen.cursor_record()
        assert record is not None
        lib.hide(record.id)
        screen.drop_row(record)
        await pilot.pause()
        assert table.scroll_y == min(saved, table.max_scroll_y)
        assert screen._preview_timer is None
        assert screen._preview_anchor_id == screen._cursor_id()
        assert not screen._refilling
