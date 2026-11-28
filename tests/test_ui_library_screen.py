# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Pilot tests for the library browser skeleton."""

from __future__ import annotations

from typing import Any, cast

import pytest
from textual.widgets import DataTable, Static

from vinsynlib import favorites
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.browser import BrowserApp
from vinsynlib.ui.library import LibraryScreen, _coerce_library


class FakeCodec(RecordCodec):
    """One five-byte kind whose name lives in the first two bytes."""

    kinds = {"patch": KindSpec("patch", 5)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


def _store() -> SyxLibrary:
    """Three rows, two of them sharing a name, with annotations to show."""
    store = SyxLibrary(":memory:", codec=FakeCodec())
    store.insert_record(
        b"AB\x01\x02\x03",
        kind="patch",
        name="Patch",
        source_kind="file",
        source_path="patches/a.syx",
        source_slot=1,
        tags="warm",
        note="first",
    )
    store.insert_record(
        b"AB\x04\x05\x06",
        kind="patch",
        name="Patch",
        source_kind="bank",
        source_slot=2,
        favourite=True,
        rating=3,
    )
    store.insert_record(
        b"CD\x01\x02\x03",
        kind="patch",
        name="Other",
        source_kind="device",
        source_label="USER",
        rating=5,
    )
    return store


# --- coercion ---------------------------------------------------------------


def test_coerce_library_uses_a_store_as_is() -> None:
    class Store:
        def list_records(self, **filters: Any) -> list[Any]:
            return []

    store = Store()
    assert _coerce_library(store) is store


def test_coerce_library_opens_a_path(tmp_path: Any) -> None:
    path = tmp_path / "library.db"
    store = _coerce_library(path)
    assert isinstance(store, SyxLibrary)
    assert store.path == str(path)
    store.close()


def test_coerce_library_refuses_junk() -> None:
    with pytest.raises(ValueError, match="store or a path"):
        _coerce_library(object())


def test_coerce_library_refuses_none_with_the_remedy() -> None:
    with pytest.raises(ValueError, match="pass a store or a path"):
        _coerce_library(None)


# --- the table --------------------------------------------------------------


async def test_renders_rows_names_ratings_and_provenance() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert table.row_count == 3
        assert table.get_cell("1", "name") == "Patch #1"
        assert table.get_cell("2", "name") == "Patch #2"
        assert table.get_cell("3", "name") == "Other"
        assert table.get_cell("2", "rating") == favorites.rating_cell(3)
        assert table.get_cell("2", "fav") == "♥"
        assert table.get_cell("3", "fav") == ""
        assert table.get_cell("1", "source") == "file"
        assert table.get_cell("1", "slot") == "1"
        assert table.get_cell("2", "slot") == "2"
        detail = str(screen.query_one("#library-detail", Static).render())
    assert "source file" in detail
    assert "path patches/a.syx" in detail
    assert "slot 1" in detail
    assert "tags warm" in detail
    assert "note first" in detail


async def test_rating_column_is_dashed_without_favorites() -> None:
    screen = LibraryScreen(_store())
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert table.get_cell("2", "rating") == "--"


async def test_refill_keeps_the_highlighted_record() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        table.move_cursor(row=1)
        await pilot.pause()
        assert table.cursor_row == 1
        screen._refill_keeping_place()
        assert table.cursor_row == 1
        assert table.get_cell("2", "name") == "Patch #2"
        detail = str(screen.query_one("#library-detail", Static).render())
    assert "name Patch #2" in detail


# --- closing ----------------------------------------------------------------


async def test_escape_closes_when_no_chain_is_live() -> None:
    screen = LibraryScreen(_store())
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert screen in pilot.app.screen_stack
        await pilot.press("escape")
        await pilot.pause()
        assert screen not in pilot.app.screen_stack


async def test_escape_is_refused_while_a_chain_is_live() -> None:
    screen = LibraryScreen(_store())
    screen._chain_live = True
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(BrowserApp, pilot.app)
        assert screen.chain_live is True
        await pilot.press("escape")
        await pilot.pause()
        assert screen in app.screen_stack
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        screen._chain_live = False
        await pilot.press("q")
        await pilot.pause()
        assert screen not in app.screen_stack
