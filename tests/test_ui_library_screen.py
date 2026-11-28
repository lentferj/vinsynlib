# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Pilot tests for the library browser skeleton."""

from __future__ import annotations

from typing import Any, cast

import pytest
from textual.app import App
from textual.widgets import DataTable, Input, Static

from vinsynlib import favorites
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.browser import BrowserApp
from vinsynlib.ui.library import LibraryScreen, _coerce_library
from vinsynlib.ui.modals import RatingFilter


class CallbackApp(BrowserApp):
    """BrowserApp with Textual's modal dismiss callback restored.

    The skeleton's test app narrows ``push_screen`` to the two arguments it
    needed. A browser that opens choice and prompt screens needs the
    callback, so these tests use a subclass that delegates to Textual's own
    implementation; real applications wire the callback the same way.
    """

    def push_screen(
        self,
        screen: object,
        callback: Any = None,
        *,
        wait_for_dismiss: bool = False,
    ) -> Any:
        return App.push_screen(
            self, screen, callback, wait_for_dismiss=wait_for_dismiss
        )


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


# --- annotation actions ------------------------------------------------------


async def test_f_toggles_favourite_and_keeps_the_cursor() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        table = screen.query_one("#library-table", DataTable)
        await pilot.press("f")
        await pilot.pause()
        assert store.get(1).favourite is True
        assert table.get_cell("1", "fav") == "♥"
        assert table.cursor_row == 0
        assert "Patch #1" in app.last_status
        assert "favourite on" in app.last_status
        await pilot.press("f")
        await pilot.pause()
        assert store.get(1).favourite is False
        assert table.get_cell("1", "fav") == ""
        assert table.cursor_row == 0
        assert "favourite off" in app.last_status


async def test_asterisk_sets_rating_through_choice_screen() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("asterisk")
        await pilot.pause()
        assert pilot.app.screen is not screen
        await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        assert store.get(1).rating == 1
        table = screen.query_one("#library-table", DataTable)
        assert table.cursor_row == 0
        assert "rating 1" in app.last_status


async def test_t_edits_tags_through_prompt_screen() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("t")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        assert field.value == "warm"  # seeded with the current tags
        field.value = "cool, bright"
        await pilot.press("enter")
        await pilot.pause()
        assert store.get(1).tags == "cool, bright"
        assert screen.query_one("#library-table", DataTable).cursor_row == 0
        detail = str(screen.query_one("#library-detail", Static).render())
        assert "tags cool, bright" in detail
        assert "tags updated" in app.last_status


async def test_n_edits_note_through_prompt_screen() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("n")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        assert field.value == "first"  # seeded with the current note
        field.value = "revised"
        await pilot.press("enter")
        await pilot.pause()
        assert store.get(1).note == "revised"
        assert screen.query_one("#library-table", DataTable).cursor_row == 0
        assert "note updated" in app.last_status


async def test_slash_narrows_by_name_and_clears_on_empty() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        table = screen.query_one("#library-table", DataTable)
        await pilot.press("slash")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        assert field.value == ""
        field.value = "oth"
        await pilot.press("enter")
        await pilot.pause()
        assert table.row_count == 1
        assert table.get_cell("3", "name") == "Other"
        assert screen._search == "oth"
        assert "search: oth" in app.last_status
        await pilot.press("slash")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        assert field.value == "oth"  # seeded with the current search
        field.value = ""
        await pilot.press("enter")
        await pilot.pause()
        assert table.row_count == 3
        assert screen._search == ""
        assert "search cleared" in app.last_status


async def test_v_applies_rating_filter() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("V")
        await pilot.pause()
        await pilot.press("3")
        await pilot.press("enter")
        await pilot.pause()
        assert screen._rating_filter == RatingFilter(3, True)
        assert screen.query_one("#library-table", DataTable).row_count == 2
        assert "at least 3" in app.last_status
        title = str(screen.query_one("#library-title", Static).render())
        assert "rating ≥ 3" in title


async def test_v_key_cycles_view_and_wraps() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        table = screen.query_one("#library-table", DataTable)
        await pilot.press("v")
        await pilot.pause()
        assert screen._view == "favs"
        assert table.row_count == 1
        assert "favourites only" in app.last_status
        await pilot.press("v")
        await pilot.pause()
        assert screen._view == "non-favs"
        assert table.row_count == 2
        assert "non-favourites only" in app.last_status
        await pilot.press("v")
        await pilot.pause()
        assert screen._view == "all"
        assert table.row_count == 3
        assert "all records" in app.last_status


async def test_s_cycles_all_four_orders() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        for order, first_id in (
            ("name", 3),
            ("rating", 3),
            ("added", 3),
            ("id", 1),
        ):
            await pilot.press("s")
            await pilot.pause()
            assert screen._order == order
            assert screen._rows[0].id == first_id
            assert app.last_status == f"sort: {order}"


@pytest.mark.parametrize(
    "key", ["f", "asterisk", "t", "n", "slash", "V", "v", "s"]
)
async def test_annotation_actions_are_refused_while_a_chain_is_live(
    key: str,
) -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    screen._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press(key)
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen  # no modal was pushed
        assert store.get(1).favourite is False
        assert store.get(1).rating == 0
        assert store.get(1).tags == "warm"
        assert store.get(1).note == "first"


async def test_annotation_keys_refuse_without_a_favourites_store() -> None:
    screen = LibraryScreen(_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("f")
        await pilot.pause()
        assert app.last_status == "no favourites store"
        assert app.last_status_refused is True
        assert pilot.app.screen is screen
        await pilot.press("asterisk")
        await pilot.pause()
        assert app.last_status == "no favourites store"
        assert pilot.app.screen is screen


# --- backing out -------------------------------------------------------------


async def test_escape_peels_one_filter_layer_at_a_time_then_closes() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    screen._view = "favs"
    screen._search = "Patch"
    screen._rating_filter = RatingFilter(3, True)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        assert [row.id for row in screen._rows] == [2]
        await pilot.press("escape")
        await pilot.pause()
        assert screen._search == ""
        assert screen._rating_filter == RatingFilter(3, True)
        assert screen._view == "favs"
        assert app.last_status == "search cleared"
        await pilot.press("escape")
        await pilot.pause()
        assert screen._rating_filter is None
        assert screen._view == "favs"
        assert app.last_status == "rating filter cleared"
        await pilot.press("escape")
        await pilot.pause()
        assert screen._view == "all"
        assert app.last_status == "view: all records"
        assert screen in app.screen_stack
        await pilot.press("escape")
        await pilot.pause()
        assert screen not in app.screen_stack


async def test_q_closes_outright_even_with_filters_active() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    screen._search = "Patch"
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
        assert screen not in pilot.app.screen_stack


async def test_title_reports_view_search_filter_and_sort() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    screen._view = "non-favs"
    screen._search = "Patch"
    screen._rating_filter = RatingFilter(2, False)
    screen._order = "rating"
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        title = str(screen.query_one("#library-title", Static).render())
    assert "non-favourites only" in title
    assert "search Patch" in title
    assert "rating = 2" in title
    assert "sort rating" in title
