# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""B01: the public extension surface, without losing legacy overrides."""

from __future__ import annotations

from typing import Any

import pytest
from textual.widgets import DataTable

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui import library as ui
from vinsynlib.ui.browser import BrowserApp


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 3)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:1].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 8))


def store() -> SyxLibrary:
    lib = SyxLibrary(":memory:", codec=Codec())
    lib.insert_record(b"A\x01\x02", kind="patch")
    lib.insert_record(b"B\x03\x04", kind="patch", rating=4)
    return lib


def test_constants_and_exports() -> None:
    for symbol, value in (
        ("TABLE_ID", "library-table"),
        ("TITLE_ID", "library-title"),
        ("DETAIL_ID", "library-detail"),
    ):
        assert getattr(ui, symbol) == value
        assert getattr(ui.LibraryScreen, symbol) == value
        assert symbol in ui.__all__
    assert "markup_escape" in ui.__all__


async def test_public_properties_selection_and_display_names() -> None:
    lib = store()
    gate = object()
    screen = ui.LibraryScreen(lib, write_gate=gate)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        row = screen.cursor_record()
        selected = screen.selected_record()
        assert row is not None and selected is not None
        assert row.id == selected.id == 1
        assert screen.display_name(row) == "A"
        assert [row.id for row in screen.visible_records()] == [1, 2]
        assert screen.view == "all" and screen.search == ""
        assert screen.order == "id" and screen.rating_filter is None
        assert screen.write_gate is gate
        screen.refresh_title()
        screen.update_detail()


async def test_new_visible_records_override_is_used_by_refill() -> None:
    class Narrow(ui.LibraryScreen):
        def visible_records(self) -> list[Any]:
            return super().visible_records()[:1]

    screen = Narrow(store())
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert len(screen.current_rows()) == 1
        assert screen.query_one("#library-table", DataTable).row_count == 1


async def test_drop_row_does_not_write_the_store() -> None:
    lib = store()
    screen = ui.LibraryScreen(lib)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        row = screen.cursor_record()
        assert row is not None
        screen.drop_row(row)
        await pilot.pause()
        assert lib.get(row.id).id == 1
        assert [r.id for r in screen.current_rows()] == [2]
        current = screen.cursor_record()
        assert current is not None and current.id == 2
        assert not screen._refilling


def test_properties_are_read_only() -> None:
    screen = ui.LibraryScreen(store())
    for name in ("view", "search", "order", "rating_filter", "write_gate"):
        with pytest.raises(AttributeError):
            setattr(screen, name, None)
