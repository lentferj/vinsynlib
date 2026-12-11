# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Pilot tests for the library browser skeleton."""

from __future__ import annotations

import importlib
import sqlite3
import sys
from typing import Any, ClassVar, cast

import pytest
from textual.app import App
from textual.binding import Binding
from textual.widgets import DataTable, Input, Static

import vinsynlib.ui.library as library_module
from vinsynlib import config, favorites
from vinsynlib.syxdb import (
    TIER_TEXT,
    DuplicatePolicy,
    ImportRun,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    SyxMatch,
    SyxRecord,
)
from vinsynlib.ui.browser import BrowserApp
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.library import (
    PREVIEW_FAILED,
    PREVIEW_MISMATCH,
    PREVIEW_REFUSED,
    PREVIEW_REMAP,
    PREVIEW_VERIFIED,
    CaptureItem,
    LibraryScreen,
    PreviewResult,
    SourceBank,
    SourceRow,
    _coerce_library,
    _literal,
    dry_run_import,
)
from vinsynlib.ui.modals import ChoiceScreen, RatingFilter, ReportScreen
from vinsynlib.ui.prompt import PromptScreen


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


# --- markup escaping --------------------------------------------------------


def test_literal_escapes_stored_markup() -> None:
    assert _literal("[red]hi[/red]") == r"\[red]hi\[/red]"
    assert _literal("plain") == "plain"


def test_library_imports_without_textual_markup() -> None:
    # textual 0.80 (the declared minimum) has no textual.markup module,
    # so the library must import and still escape with it absent. The
    # reload runs under a blocked module, then the real one is restored
    # and the module reloaded again for the tests that follow.
    original = sys.modules.get("textual.markup")
    had_markup = "textual.markup" in sys.modules
    sys.modules["textual.markup"] = None
    try:
        reloaded = importlib.reload(library_module)
        assert reloaded._literal("[red]hi[/red]") == r"\[red]hi\[/red]"
        assert reloaded._literal("[RED]hi") == r"\[RED]hi"
        assert reloaded._literal("[") == r"\["
        # A backslash away from a bracket is not markup and stays single,
        # so a stored path renders as itself rather than doubled.
        assert reloaded._literal(r"C:\Users\test.syx") == (
            r"C:\Users\test.syx"
        )
        # One before a bracket is doubled, as the upstream escape does,
        # so the parser still renders the backslash itself.
        assert reloaded._literal(r"\[red]") == r"\\\[red]"
        assert reloaded._literal("a\\") == "a\\\\"
    finally:
        if had_markup:
            sys.modules["textual.markup"] = original
        else:
            sys.modules.pop("textual.markup", None)
        importlib.reload(library_module)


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


# --- the consumer's per-row display seams ------------------------------------


async def test_row_note_is_a_detail_segment_when_wired() -> None:
    screen = LibraryScreen(
        _store(),
        favorites=favorites,
        row_note=lambda record: f"out {record.source_slot}",
    )
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert table.row_count == 3  # the table itself is untouched
        detail = str(screen.query_one("#library-detail", Static).render())
    assert "out 1" in detail


async def test_the_detail_line_has_no_note_segment_without_the_seam() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        detail = str(screen.query_one("#library-detail", Static).render())
    assert "out " not in detail


async def test_a_mis_spelled_row_note_is_a_broken_seam_not_a_crash() -> None:
    # A zero-argument seam is a mis-spelling of the spelling the screen
    # calls, and the TypeError it raises at the call is a broken seam
    # like every other unreadable one: the error renders as the note
    # itself, naming the seam, and the refill completes with the screen
    # up -- a note is a segment, never a crash.
    screen = LibraryScreen(
        _store(), favorites=favorites, row_note=lambda: "out 1"
    )
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert table.row_count == 3  # the table itself is untouched
        screen.refill_keeping_place()
        await pilot.pause()
        assert pilot.app.screen is screen
        detail = str(screen.query_one("#library-detail", Static).render())
    assert "row_note:" in detail
    assert "TypeError" in detail
    assert "out 1" not in detail  # the note broke; nothing of it renders


async def test_a_row_note_that_raises_inside_renders_the_broken_seam() -> None:
    # A TypeError raised inside a well-spelled two-argument callback
    # cannot be told apart, at the call, from a mis-spelled arity -- so
    # both render the same honest sentence: the callback's own error,
    # naming the seam, never re-raised into the refill. This test pins
    # that chosen behavior.
    def note(record: Any, match: Any = None) -> str:
        raise TypeError("record bytes unreadable")

    screen = LibraryScreen(_store(), favorites=favorites, row_note=note)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert table.row_count == 3  # the table itself is untouched
        screen.refill_keeping_place()
        await pilot.pause()
        assert pilot.app.screen is screen
        detail = str(screen.query_one("#library-detail", Static).render())
    assert "row_note:" in detail
    assert "record bytes unreadable" in detail


async def test_extra_column_is_the_consumer_s_trailing_column() -> None:
    screen = LibraryScreen(
        _store(),
        favorites=favorites,
        extra_column=(
            "out",
            lambda record: (
                "[red]aux/off[/red]"
                if record.source_kind == "bank"
                else "main"
            ),
        ),
    )
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert "extra" in table.columns
        assert table.get_cell("2", "extra") == "[red]aux/off[/red]"
        assert table.get_cell("3", "extra") == "main"


async def test_no_extra_column_without_the_seam() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        table = screen.query_one("#library-table", DataTable)
        assert "extra" not in table.columns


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


async def test_real_browser_app_pushes_prompt_and_runs_tags_callback() -> None:
    """The shipped BrowserApp carries the dismissal callback itself.

    Regression: ``LibraryScreen`` calls ``push_screen(screen, callback)``
    positionally, so a ``BrowserApp`` whose ``push_screen`` accepted no
    callback raised ``TypeError`` on ``t``. ``CallbackApp`` hid that by
    overriding ``push_screen``; this test uses the real ``BrowserApp``.
    """
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(BrowserApp, pilot.app)
        await pilot.press("t")
        await pilot.pause()
        assert isinstance(pilot.app.screen, PromptScreen)
        field = pilot.app.screen.query_one(Input)
        assert field.value == "warm"
        field.value = "cool, bright"
        await pilot.press("enter")
        await pilot.pause()
        assert screen in pilot.app.screen_stack
        assert store.get(1).tags == "cool, bright"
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


async def test_slash_refuses_a_pattern_that_does_not_compile() -> None:
    screen = LibraryScreen(_store(), favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        table = screen.query_one("#library-table", DataTable)
        await pilot.press("slash")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        field.value = "oth"
        await pilot.press("enter")
        await pilot.pause()
        assert table.row_count == 1
        await pilot.press("slash")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        field.value = "(bad"
        await pilot.press("enter")
        await pilot.pause()
        assert "not a valid regular expression" in app.last_status
        assert app.last_status_refused is True
        # The old search stays in force: nothing was committed, nothing
        # refilled, and the screen is still up under the refusal.
        assert screen._search == "oth"
        assert table.row_count == 1
        assert table.get_cell("3", "name") == "Other"
        assert screen in pilot.app.screen_stack
        await pilot.press("slash")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        assert field.value == "oth"  # the refused one is not seeded
        field.value = "other"
        await pilot.press("enter")
        await pilot.pause()
        assert table.row_count == 1
        assert table.get_cell("3", "name") == "Other"
        assert screen._search == "other"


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


# --- import chain ------------------------------------------------------------


class ImportCodec(RecordCodec):
    """One six-byte kind with a name, a remap byte, FX and a volatile byte.

    The sound mask ignores the name and FX, so a rename or a new FX setting
    is still the same sound. The extra mask also ignores byte 2, making a
    change there a ROM remap. Byte 5 is ignored by neither mask, so a
    change there is a foreign record rather than any kind of duplicate.
    """

    kinds = {"patch": KindSpec("patch", 6)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16), (24, 16))

    def extra_mask(self, kind: str) -> Mask:
        return Mask((0, 16), (16, 8))

    def fx_bytes(self, record: bytes, kind: str) -> bytes:
        return record[3:5]


def _import_store() -> SyxLibrary:
    """A store holding one row whose stored label differs from the record."""
    store = SyxLibrary(":memory:", codec=ImportCodec())
    store.insert_record(
        b"AB\x01\x02\x03\x00", kind="patch", name="Stored", source_slot=1
    )
    return store


FULL = SourceRow("Full", b"AB\x01\x02\x03\x00", "patch", slot=1)
FX_ONLY = SourceRow("FX", b"AB\x01\x09\x08\x00", "patch", slot=2)
REMAP = SourceRow("Remap", b"AB\x09\x02\x03\x00", "patch", slot=3)
FRESH = SourceRow("Fresh", b"EF\x07\x02\x03\x01", "patch", slot=4)


async def _pick_policy(pilot: Any, index: int) -> None:
    """Confirm the ``index``-th policy on the ChoiceScreen."""
    for _ in range(index):
        await pilot.press("down")
    await pilot.press("enter")
    await pilot.pause()


async def test_i_is_refused_without_an_import_source() -> None:
    screen = LibraryScreen(_import_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        assert "import source" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen


async def test_i_is_refused_while_a_chain_is_live() -> None:
    screen = LibraryScreen(_import_store(), import_source=lambda: [FRESH])
    screen._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen


async def test_empty_source_says_nothing_to_import() -> None:
    screen = LibraryScreen(_import_store(), import_source=lambda: [])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        assert app.last_status == "nothing to import"
        assert pilot.app.screen is screen


class WaitingSource:
    """A push-based import source: answers None, stages the outcome later.

    The shape a source with a modal of its own takes -- a file picker, a
    bank choice --: the screen's ``I`` press calls it, it answers ``None``
    and opens that modal, and when the outcome is known it re-enters the
    screen's public :meth:`~vinsynlib.ui.library.LibraryScreen.stage_import`
    with it.
    """

    def __call__(self) -> list[SourceRow] | None:
        return None


async def test_push_source_says_waiting_then_walks_the_staged_rows() -> None:
    store = _import_store()
    source = WaitingSource()
    screen = LibraryScreen(store, import_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        # The waiting answer, not the "nothing to import" lie.
        assert app.last_status == "waiting for the import source…"
        assert app.last_status_refused is False
        assert pilot.app.screen is screen
        assert screen.chain_live is False
        # The staged rows enter the same walk a synchronous source's do.
        screen.stage_import([FULL, FRESH])
        await pilot.pause()
        await _pick_policy(pilot, 1)
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert "imported 2, skipped 0, asked 0" in pilot.app.last_status
        assert screen.chain_live is False


async def test_staged_rows_keep_their_source_path() -> None:
    """A file import's path rides the row into the stored provenance.

    The path is the one provenance fact the shared row type did not carry
    while ``source_kind`` and ``source_label`` did; a file-sourced import
    that dropped it would lose where the bytes came from, which the local
    browser stores and shows. The store's ``insert_record`` already accepts
    it, so the row carries it and the walk passes it through unchanged.
    """
    store = _import_store()
    row = SourceRow(
        "Fresh",
        b"EF\x07\x02\x03\x01",
        "patch",
        slot=4,
        source_kind="syx",
        source_path="banks/invented.syx",
        source_label="invented.syx",
    )
    screen = LibraryScreen(store, import_source=lambda: [row])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        assert store.count() == 2
        stored = store.list_records(order="id")[-1]
        assert stored.source_kind == "syx"
        assert stored.source_path == "banks/invented.syx"
        assert stored.source_label == "invented.syx"


async def test_push_source_error_renders_the_refused_import() -> None:
    store = _import_store()
    source = WaitingSource()
    screen = LibraryScreen(store, import_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        screen.stage_import(error="missing.syx: no such file")
        await pilot.pause()
        assert (
            app.last_status
            == "could not read import source: missing.syx: no such file"
        )
        assert app.last_status_refused is True
        assert store.count() == 1
        assert pilot.app.screen is screen


async def test_push_source_cancel_reports_the_import_cancelled() -> None:
    store = _import_store()
    source = WaitingSource()
    screen = LibraryScreen(store, import_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        screen.stage_import()
        await pilot.pause()
        assert app.last_status == "import cancelled"
        assert app.last_status_refused is False
        assert store.count() == 1


async def test_push_source_empty_rows_say_nothing_to_import() -> None:
    store = _import_store()
    source = WaitingSource()
    screen = LibraryScreen(store, import_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        screen.stage_import([])
        await pilot.pause()
        assert app.last_status == "nothing to import"
        assert store.count() == 1


async def test_stage_import_is_refused_while_a_chain_is_live() -> None:
    store = _import_store()
    source = WaitingSource()
    screen = LibraryScreen(store, import_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        screen._chain_live = True
        screen.stage_import([FRESH])
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert store.count() == 1


async def test_policy_choice_names_all_four_family_options() -> None:
    screen = LibraryScreen(_import_store(), import_source=lambda: [FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        modal = cast(ChoiceScreen, pilot.app.screen)
        assert modal._choices == [
            "Insert, checking for duplicates (ask per duplicate)",
            "Insert without checking (--no-dupe-check)",
            "Skip 100% duplicates",
            "Skip all duplicates of the same sound",
        ]


async def test_bypass_inserts_all_rows_without_prompts() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert "imported 2, skipped 0, asked 0" in pilot.app.last_status
        assert screen.chain_live is False
        assert screen.query_one("#library-table", DataTable).row_count == 3


async def test_discard_full_skips_a_full_duplicate() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 2)
        assert store.count() == 2
        assert "imported 1, skipped 1, asked 0" in pilot.app.last_status
        assert pilot.app.screen is screen


async def test_discard_sound_skips_fx_only_duplicates_too() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FX_ONLY, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 3)
        assert store.count() == 2
        assert "imported 1, skipped 1, asked 0" in pilot.app.last_status
        assert pilot.app.screen is screen


async def test_per_hit_yes_inserts_and_names_the_tier() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FX_ONLY, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        modal = cast(ConfirmScreen, pilot.app.screen)
        assert isinstance(modal, ConfirmScreen)
        prompt = str(modal.query_one("#confirm-prompt").render())
        assert "Keep row 2 'FX'?" in prompt
        assert "same sound, FX settings differ" in prompt
        assert "names differ" in prompt
        assert "q/esc stops the import" in prompt
        assert screen.chain_live is True
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert "imported 2, skipped 0, asked 1" in pilot.app.last_status
        assert screen.chain_live is False


async def test_row_note_speaks_in_the_duplicate_prompt() -> None:
    store = _import_store()

    def note(record: Any, match: Any = None) -> str:
        return "output routing differs" if match is not None else "plain"

    screen = LibraryScreen(
        store, import_source=lambda: [FX_ONLY, FRESH], row_note=note
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        modal = cast(ConfirmScreen, pilot.app.screen)
        assert isinstance(modal, ConfirmScreen)
        prompt = str(modal.query_one("#confirm-prompt").render())
        assert "output routing differs" in prompt
        assert "q/esc stops the import" in prompt
        await pilot.press("y")
        await pilot.pause()
        assert store.count() == 3
        assert "imported 2, skipped 0, asked 1" in pilot.app.last_status


async def test_row_note_s_receives_the_row_then_the_pair_bytes() -> None:
    # The call convention a consumer's seam is spelled against, pinned by
    # capture: the detail path hands the seam the store's row object --
    # the record whose digests a plain row's note reads -- with no match
    # (``None`` in the two-argument spelling), while the duplicate prompt
    # hands it the incoming row's raw bytes and the match itself, because
    # the prompt asks about a *pair* and a hardware fact about one, such
    # as an output-routing difference, lives in those two things.
    calls: list[tuple[Any, Any]] = []

    def note(record: Any, match: Any = None) -> str:
        calls.append((record, match))
        return "noted"

    store = _import_store()
    screen = LibraryScreen(
        store,
        favorites=favorites,
        import_source=lambda: [FX_ONLY, FRESH],
        row_note=note,
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        # Detail path: the store's row object, and match=None.
        assert len(calls) >= 1
        assert all(
            isinstance(record, SyxRecord) and match is None
            for record, match in calls
        )
        assert calls[0][0] == store.get(1)
        calls.clear()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        # Prompt path: the incoming row's record bytes, and the match.
        assert any(match is not None for _, match in calls)
        record, match = calls[-1]
        assert isinstance(record, bytes)
        assert record == FX_ONLY.record
        assert isinstance(match, SyxMatch)
        assert match.row == store.get(1)
        await pilot.press("y")
        await pilot.pause()
        assert store.count() == 3  # the walk itself is unaffected


async def test_a_one_argument_row_note_gets_the_record_alone() -> None:
    # The other honest spelling: one positional argument everywhere, the
    # store row object on the detail path and the incoming row's bytes on
    # the prompt path -- the match is never forced onto a seam that did
    # not ask for it.
    calls: list[tuple[Any, ...]] = []

    def note(record: Any) -> str:
        calls.append((record,))
        return "noted"

    screen = LibraryScreen(
        _import_store(), import_source=lambda: [FX_ONLY, FRESH], row_note=note
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert all(
            len(call) == 1 and isinstance(call[0], SyxRecord) for call in calls
        )
        calls.clear()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        assert len(calls[-1]) == 1
        assert isinstance(calls[-1][0], bytes)
        assert calls[-1][0] == FX_ONLY.record
        await pilot.press("y")
        await pilot.pause()


async def test_the_duplicate_prompt_has_no_note_without_the_seam() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FX_ONLY, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        modal = cast(ConfirmScreen, pilot.app.screen)
        prompt = str(modal.query_one("#confirm-prompt").render())
        assert "output routing differs" not in prompt
        await pilot.press("y")
        await pilot.pause()
        assert store.count() == 3
        assert "imported 2, skipped 0, asked 1" in pilot.app.last_status


async def test_per_hit_no_discards_the_row() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 2
        assert "imported 1, skipped 1, asked 1" in pilot.app.last_status
        assert screen.chain_live is False


async def test_per_hit_none_makes_no_decision_and_asks_again() -> None:
    """A bare ``None`` at a per-hit prompt neither inserts nor discards.

    Only an external dismissal can deliver ``None`` -- the screen's own
    keys route escape through stop -- so the walk resumes at the same hit
    and asks again, the way a stop dialog's ``None`` resumes the walk it
    stopped. The row's fate waits for a real answer, and the question is
    counted once however often the prompt is re-presented.
    """
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        modal = cast(ConfirmScreen, pilot.app.screen)
        assert "Keep row 1 'Full'?" in str(
            modal.query_one("#confirm-prompt").render()
        )
        modal.dismiss(None)
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        assert pilot.app.screen is not modal
        assert "Keep row 1 'Full'?" in str(
            cast(ConfirmScreen, pilot.app.screen)
            .query_one("#confirm-prompt")
            .render()
        )
        assert store.count() == 1
        assert screen.chain_live is True
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 2
        assert "imported 1, skipped 1, asked 1" in pilot.app.last_status
        assert screen.chain_live is False


async def test_per_hit_none_dismissal_then_yes_stores_the_row() -> None:
    """After a ``None`` resume the chain answers normally: ``y`` inserts."""
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        cast(ConfirmScreen, pilot.app.screen).dismiss(None)
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert "imported 2, skipped 0, asked 1" in pilot.app.last_status
        assert screen.chain_live is False


async def test_per_hit_none_dismissal_leaves_stop_reachable() -> None:
    """A ``None`` resume keeps the chain live, so ``q`` still stops it.

    The keep-or-revert offer counts what the run had already inserted,
    and the closing report names every question the walk raised -- the
    re-presented prompt adds no second ``asked`` count.
    """
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        cast(ConfirmScreen, pilot.app.screen).dismiss(None)
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
        modal = cast(ChoiceScreen, pilot.app.screen)
        assert "keep the 1 row(s) already inserted" in modal._choices
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 2  # the original row plus the one kept
        assert screen.chain_live is False
        assert "stopped:" in pilot.app.last_status
        assert "asked 2" in pilot.app.last_status


@pytest.mark.parametrize("index", [2, 3])
async def test_remap_match_forces_a_prompt_under_discard_policies(
    index: int,
) -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [REMAP, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, index)
        assert isinstance(pilot.app.screen, ConfirmScreen)
        prompt = str(pilot.app.screen.query_one("#confirm-prompt").render())
        assert "sample references differ" in prompt
        await pilot.press("y")
        await pilot.pause()
        assert store.count() == 3
        assert "asked 1" in pilot.app.last_status


async def test_stop_keeps_the_rows_already_inserted() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
        modal = cast(ChoiceScreen, pilot.app.screen)
        assert "keep the 1 row(s) already inserted" in modal._choices
        assert "revert the 1 row(s) this run inserted" in modal._choices
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 2  # the original row plus the one kept
        assert screen.chain_live is False
        assert "stopped:" in pilot.app.last_status
        assert "kept 1 row(s)" in pilot.app.last_status


async def test_stop_reverts_exactly_the_rows_this_run_inserted() -> None:
    store = _import_store()
    before = {row.id for row in store.list_records()}
    screen = LibraryScreen(store, import_source=lambda: [FULL, FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert {row.id for row in store.list_records()} == before
        assert screen.chain_live is False
        assert "reverted 1 row(s)" in pilot.app.last_status


async def test_stop_with_no_inserts_skips_the_keep_or_revert_choice() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        await pilot.press("q")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 1
        assert screen.chain_live is False
        assert "stopped:" in pilot.app.last_status


async def test_import_carries_row_annotations() -> None:
    store = _import_store()
    carried = SourceRow(
        "Fresh", FRESH.record, "patch", slot=8, favourite=True, rating=4
    )
    screen = LibraryScreen(store, import_source=lambda: [carried])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        inserted = [
            row for row in store.list_records() if row.source_slot == 8
        ]
        assert len(inserted) == 1
        assert inserted[0].favourite is True
        assert inserted[0].rating == 4


async def test_dry_run_import_counts_without_writing() -> None:
    store = _import_store()
    preview = dry_run_import(
        store,
        [FULL, FX_ONLY, FRESH],
        DuplicatePolicy.DISCARD_FULL,
    )
    assert isinstance(preview, ImportRun)
    assert preview.would_insert == 2
    assert len(preview.skipped) == 1
    assert len(preview.asked) == 0
    assert not preview.inserted_ids
    assert store.count() == 1

    asked = dry_run_import(store, [FULL, FRESH], DuplicatePolicy.PER_HIT)
    assert asked.would_insert == 1
    assert len(asked.asked) == 1
    assert store.count() == 1


async def test_dry_run_counts_a_duplicate_inside_the_incoming_set() -> None:
    preview_store = SyxLibrary(":memory:", codec=ImportCodec())
    preview = dry_run_import(
        preview_store, [FRESH, FRESH], DuplicatePolicy.DISCARD_FULL
    )
    assert preview.would_insert == 1
    assert len(preview.skipped) == 1
    assert len(preview.asked) == 0
    assert preview_store.count() == 0

    live_store = SyxLibrary(":memory:", codec=ImportCodec())
    screen = LibraryScreen(live_store, import_source=lambda: [FRESH, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen._run_import(
            [FRESH, FRESH], DuplicatePolicy.DISCARD_FULL, apply=True
        )
        await pilot.pause()
        assert live_store.count() == 1
        app = cast(CallbackApp, pilot.app)
        assert "imported 1, skipped 1, asked 0" in app.last_status
    preview_store.close()
    live_store.close()


def test_dry_run_counts_only_the_first_of_repeated_incoming_rows() -> None:
    other = SourceRow("Other", b"IJ\x07\x02\x03\x09", "patch", slot=5)
    store = SyxLibrary(":memory:", codec=ImportCodec())
    preview = dry_run_import(
        store, [FRESH, FRESH, other], DuplicatePolicy.DISCARD_FULL
    )
    assert preview.would_insert == 2
    assert len(preview.skipped) == 1
    assert len(preview.asked) == 0
    assert store.count() == 0
    store.close()


def test_dry_run_still_counts_existing_rows_and_bypass_reports_all() -> None:
    store = _import_store()
    # FULL duplicates the stored row; the second FRESH duplicates the
    # first FRESH this same run would have stored.
    preview = dry_run_import(
        store, [FULL, FRESH, FRESH], DuplicatePolicy.DISCARD_FULL
    )
    assert preview.would_insert == 1
    assert len(preview.skipped) == 2
    assert len(preview.asked) == 0
    assert store.count() == 1

    bypassed = dry_run_import(
        store, [FULL, FRESH, FRESH], DuplicatePolicy.BYPASS
    )
    assert bypassed.would_insert == 3
    assert len(bypassed.skipped) == 0
    assert len(bypassed.asked) == 0
    assert store.count() == 1
    store.close()


async def test_screen_dry_run_walks_without_prompts_or_inserts() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen._run_import(
            [FULL, FRESH], DuplicatePolicy.DISCARD_FULL, apply=False
        )
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 1
        assert screen.chain_live is False
        app = cast(CallbackApp, pilot.app)
        assert "imported 1, skipped 1, asked 0 (dry run)" in app.last_status


class FailingCodec(ImportCodec):
    """A codec that refuses one marked record while naming the others."""

    def name(self, record: bytes, kind: str) -> str:
        if record[:2] == b"XY":
            raise ValueError("bad marker record")
        return super().name(record, kind)


GOOD = SourceRow("Good", b"AB\x01\x02\x03\x00", "patch", slot=1)
MARKER = SourceRow("Marker", b"XY\x01\x02\x03\x00", "patch", slot=2)
LATER = SourceRow("Later", b"CD\x01\x02\x03\x00", "patch", slot=3)


class LockedAfterOneStore(SyxLibrary):
    """A store whose SQLite layer fails after its first insert.

    A disk that fills or a WAL write that fails mid-walk is not
    record-shaped: the walk has already stored rows when the next
    statement raises. The first insert lands, everything after it is
    refused with ``sqlite3.OperationalError`` -- a storage-level
    refusal, not a codec one.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._failed = False

    def insert_record(self, *args: Any, **kwargs: Any) -> int:
        if self._failed:
            raise sqlite3.OperationalError("database is locked")
        record_id = super().insert_record(*args, **kwargs)
        self._failed = True
        return record_id


class LockedLookupStore(SyxLibrary):
    """A store whose SQLite layer refuses every duplicate lookup."""

    def find_matches(self, *args: Any, **kwargs: Any) -> list[Any]:
        raise sqlite3.OperationalError("database is locked")


async def test_an_sqlite_insert_refusal_ends_the_run_honestly() -> None:
    store = LockedAfterOneStore(":memory:", codec=ImportCodec())
    screen = LibraryScreen(store, import_source=lambda: [GOOD, MARKER, LATER])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: no lookup, insert straight away
        # The screen is up, not a keep-or-revert dialog: a storage refusal
        # finishes the run and keeps what landed, like a codec refusal.
        assert pilot.app.screen is screen
        assert store.count() == 1  # the row inserted before the failure stayed
        assert screen.chain_live is False
        assert screen._import_token is None
        assert (
            "import stopped at row 2 'Marker': database is locked"
            in app.last_status
        )
        assert "kept 1 row(s)" in app.last_status
        assert app.last_status_refused is True
        # The app is still responsive after the refused run.
        await pilot.press("v")
        await pilot.pause()
        assert app.last_status == "view: favourites only"
    store.close()


async def test_an_sqlite_lookup_refusal_ends_the_run_honestly() -> None:
    store = LockedLookupStore(":memory:", codec=ImportCodec())
    screen = LibraryScreen(store, import_source=lambda: [FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)  # per-hit: the lookup runs first
        assert pilot.app.screen is screen
        assert store.count() == 0  # nothing had been inserted to keep
        assert screen.chain_live is False
        assert screen._import_token is None
        assert (
            "import stopped at row 1 'Full': database is locked"
            in app.last_status
        )
        assert app.last_status_refused is True
        # The app is still responsive after the refused run.
        await pilot.press("v")
        await pilot.pause()
        assert app.last_status == "view: favourites only"
    store.close()


async def test_a_store_refusal_stops_the_run_without_crashing() -> None:
    store = SyxLibrary(":memory:", codec=FailingCodec())
    screen = LibraryScreen(store, import_source=lambda: [GOOD, MARKER, LATER])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: no lookup, insert straight away
        assert pilot.app.screen is screen
        assert store.count() == 1  # the row before the bad one stayed
        assert screen.chain_live is False
        assert screen._import_token is None
        assert (
            "import stopped at row 2 'Marker': bad marker record"
            in app.last_status
        )
        assert "kept 1 row(s)" in app.last_status
        assert app.last_status_refused is True
    store.close()


async def test_codec_less_store_from_a_path_refuses_instead_of_crashing(
    tmp_path: Any,
) -> None:
    store = SyxLibrary(tmp_path / "browsing.db")
    screen = LibraryScreen(store, import_source=lambda: [FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)  # ask per hit: needs a codec lookup
        assert pilot.app.screen is screen  # no exception tore the app down
        assert store.count() == 0
        assert screen.chain_live is False
        assert screen._import_token is None
        assert "import stopped" in app.last_status
        assert "no codec" in app.last_status
        assert app.last_status_refused is True
        # The app is still responsive after the refused run.
        await pilot.press("v")
        await pilot.pause()
        assert screen._view == "favs"
        assert app.last_status == "view: favourites only"
    store.close()


async def test_large_bypass_import_walks_in_a_loop() -> None:
    store = SyxLibrary(":memory:", codec=ImportCodec())
    rows = [
        SourceRow(f"Row {i}", f"{i:06d}".encode("ascii"), "patch", slot=i)
        for i in range(1200)
    ]
    rows.append(SourceRow("Marker", b"ZZ9999", "patch", slot=9999))
    screen = LibraryScreen(store, import_source=lambda: rows)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: all rows are inserted
        assert pilot.app.screen is screen
        assert store.count() == 1201
        assert [
            row.source_slot
            for row in store.list_records()
            if row.source_slot == 9999
        ] == [9999]
        assert pilot.app.last_status == "imported 1201, skipped 0, asked 0"
        assert screen.chain_live is False
    store.close()


async def test_bypass_refills_only_every_25_inserts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = SyxLibrary(":memory:", codec=ImportCodec())
    rows = [
        SourceRow(f"Row {i}", f"AA{i:04d}".encode("ascii"), "patch")
        for i in range(60)
    ]
    screen = LibraryScreen(store, import_source=lambda: rows)
    refill_calls = 0
    original = screen._refill_keeping_place

    def counted() -> None:
        nonlocal refill_calls
        refill_calls += 1
        original()

    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        refill_calls = 0  # the mount refill is not part of the walk
        monkeypatch.setattr(screen, "_refill_keeping_place", counted)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        assert store.count() == 60
        assert pilot.app.last_status == "imported 60, skipped 0, asked 0"
        # insert 1, 25 and 50, then the one in finish(): never 60 of them.
        assert 2 <= refill_calls <= 4
    store.close()


# --- device capture ----------------------------------------------------------


class FakeCaptureSource:
    """A device adapter whose reads already happened on the main thread."""

    def __init__(
        self,
        label: str,
        items: list[CaptureItem],
        failures: Any = None,
    ) -> None:
        self._label = label
        self._items = items
        if failures is not None:
            self.failures = failures

    def label(self) -> str:
        return self._label

    def items(self) -> list[CaptureItem]:
        return list(self._items)


CAPTURE_DUP = CaptureItem(1, "Dup", b"AB\x01\x02\x03\x00", "patch")
CAPTURE_FRESH = CaptureItem(2, "Fresh", FRESH.record, "patch")
CAPTURE_FAVOURITE = CaptureItem(
    5,
    "Held",
    FRESH.record,
    "patch",
    favourite=True,
    rating=2,
    tags="warm",
    note="from the slot",
)


async def test_c_inserts_captured_rows_with_device_provenance() -> None:
    store = _import_store()
    source = FakeCaptureSource("USER", [CAPTURE_DUP, CAPTURE_FRESH])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        modal = cast(ChoiceScreen, pilot.app.screen)
        assert len(modal._choices) == 4
        await _pick_policy(pilot, 1)  # bypass: insert both, ask nothing
        assert pilot.app.screen is screen
        rows = store.list_records()
        assert len(rows) == 3
        captured = [row for row in rows if row.source_kind == "device"]
        assert len(captured) == 2
        assert {row.source_label for row in captured} == {"USER"}
        assert {row.source_slot for row in captured} == {1, 2}
        assert "captured 2, skipped 0 from USER" in pilot.app.last_status
        assert screen.chain_live is False


async def test_c_is_refused_without_a_capture_source() -> None:
    screen = LibraryScreen(_import_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("c")
        await pilot.pause()
        assert "capture source" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen


async def test_c_is_refused_while_a_chain_is_live() -> None:
    store = _import_store()
    source = FakeCaptureSource("USER", [CAPTURE_FRESH])
    screen = LibraryScreen(store, capture_source=source)
    screen._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("c")
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen
        assert store.count() == 1


async def test_capture_honours_the_chosen_policy() -> None:
    store = _import_store()
    source = FakeCaptureSource("USER", [CAPTURE_DUP, CAPTURE_FRESH])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 2)  # discard full duplicates only
        assert pilot.app.screen is screen
        assert store.count() == 2
        assert "captured 1, skipped 1 from USER" in pilot.app.last_status


async def test_capture_q_stop_reverts_only_its_own_rows() -> None:
    store = _import_store()
    before = {row.id for row in store.list_records()}
    source = FakeCaptureSource(
        "USER", [CAPTURE_DUP, CAPTURE_DUP, CAPTURE_FRESH]
    )
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 0)  # ask per hit
        assert isinstance(pilot.app.screen, ConfirmScreen)
        await pilot.press("y")
        await pilot.pause()
        assert store.count() == 2
        await pilot.press("q")
        await pilot.pause()
        modal = cast(ChoiceScreen, pilot.app.screen)
        assert "revert the 1 row(s) this run inserted" in modal._choices
        await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert {row.id for row in store.list_records()} == before
        assert screen.chain_live is False
        assert "reverted 1 row(s)" in pilot.app.last_status


async def test_a_capture_refusal_names_the_capture_not_an_import() -> None:
    # One walk serves imports and captures, so the error-stop sentence
    # must take its noun from the run itself: a store that refuses a
    # captured slot is a capture that stopped, never an import.
    store = SyxLibrary(":memory:", codec=FailingCodec())
    source = FakeCaptureSource(
        "USER",
        [
            CaptureItem(1, "Good", GOOD.record, "patch"),
            CaptureItem(2, "Marker", MARKER.record, "patch"),
        ],
    )
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: no lookup, insert straight away
        assert pilot.app.screen is screen
        assert store.count() == 1  # the row before the bad one stayed
        assert screen.chain_live is False
        assert (
            "capture stopped at row 2 'Marker': bad marker record"
            in app.last_status
        )
        assert "import stopped" not in app.last_status
        assert app.last_status_refused is True
    store.close()

    # The import path keeps the noun it was started with.
    imported = SyxLibrary(":memory:", codec=FailingCodec())
    import_screen = LibraryScreen(
        imported, import_source=lambda: [GOOD, MARKER, LATER]
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(import_screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: insert straight away
        assert "import stopped at row 2 'Marker'" in app.last_status
    imported.close()


async def test_capture_cancel_names_the_capture() -> None:
    screen = LibraryScreen(
        _import_store(),
        capture_source=FakeCaptureSource("USER", [CAPTURE_FRESH]),
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ChoiceScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert pilot.app.last_status == "capture cancelled"


async def test_a_captured_item_may_name_the_bank_it_came_from() -> None:
    # One ``c`` press can read two banks, and the bank each row came from
    # is not the sweep's label: the item's own label wins, and an item
    # that names none keeps the sweep's -- what ``label()`` answered.
    store = _import_store()
    first = CaptureItem(
        1, "FromA", FRESH.record, "patch", source_label="device A"
    )
    second = CaptureItem(
        2,
        "FromC",
        b"GH\x07\x02\x03\x01",
        "patch",
        source_label="device C",
    )
    third = CaptureItem(3, "Plain", b"IJ\x07\x02\x03\x01", "patch")
    source = FakeCaptureSource("device", [first, second, third])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: insert every item
        assert pilot.app.screen is screen
        captured = {
            row.source_slot: row.source_label
            for row in store.list_records()
            if row.source_kind == "device"
        }
    assert captured == {1: "device A", 2: "device C", 3: "device"}


async def test_a_captured_slot_carries_its_annotations_into_the_row() -> None:
    # The favourite, rating, tags and note a capture source pins on an
    # item are copied verbatim onto the stored row -- the same behavior
    # the sibling app's capture used to hand-write around the screen.
    store = _import_store()
    source = FakeCaptureSource("USER", [CAPTURE_FAVOURITE])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass: insert straight away
        assert pilot.app.screen is screen
        inserted = [
            row for row in store.list_records() if row.source_slot == 5
        ]
        assert len(inserted) == 1
        assert inserted[0].favourite is True
        assert inserted[0].rating == 2
        assert inserted[0].tags == "warm"
        assert inserted[0].note == "from the slot"


async def test_the_capture_report_names_the_failed_slots() -> None:
    # The failures channel rides the closing report after the sweep's own
    # counts, in the same status line -- a silent skip is how a user comes
    # to believe slot 3 was captured.
    store = _import_store()
    source = FakeCaptureSource(
        "USER",
        [CAPTURE_FRESH],
        failures=[(3, "cannot read user program 003: no reply")],
    )
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        assert pilot.app.screen is screen
        assert store.count() == 2
        app = cast(CallbackApp, pilot.app)
        assert app.last_status == (
            "captured 1, skipped 0 from USER; "
            "1 failed slot(s): 3: cannot read user program 003: no reply"
        )
        assert app.last_status_refused is False


async def test_the_failures_channel_is_read_as_a_method_too() -> None:
    store = _import_store()
    source = FakeCaptureSource(
        "USER",
        [CAPTURE_FRESH],
        failures=lambda: [(7, "no reply to user program request 007")],
    )
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        app = cast(CallbackApp, pilot.app)
        assert "1 failed slot(s): 7: no reply to user program request 007" in (
            app.last_status
        )


async def test_a_malformed_failures_channel_is_a_refusal_not_a_crash() -> None:
    # A channel of non-pairs is a broken adapter seam, and it renders
    # like every other unreadable source: the refusal names the failures
    # channel, the screen stays up and no row is inserted -- the read
    # happens before the policy question, so nothing can be half-captured.
    store = _import_store()
    source = FakeCaptureSource("USER", [CAPTURE_FRESH], failures=[1, 2, 3])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        assert app.last_status_refused is True
        assert "malformed failures channel" in app.last_status
        assert pilot.app.screen is screen
        assert store.count() == 1


async def test_a_failures_channel_of_the_wrong_arity_is_refused_too() -> None:
    store = _import_store()
    source = FakeCaptureSource(
        "USER", [CAPTURE_FRESH], failures=[(3, "no reply", "extra")]
    )
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        assert app.last_status_refused is True
        assert "malformed failures channel" in app.last_status
        assert pilot.app.screen is screen
        assert store.count() == 1


async def test_a_source_without_a_failures_channel_captures_quietly() -> None:
    store = _import_store()
    source = FakeCaptureSource("USER", [CAPTURE_FRESH])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        app = cast(CallbackApp, pilot.app)
        assert app.last_status == "captured 1, skipped 0 from USER"


async def test_empty_capture_with_failures_names_the_refusal() -> None:
    # A sweep that produced no rows but did name why is a refusal, not a
    # quiet "nothing to capture": the adapter's sentence is the only
    # explanation the user gets.
    store = _import_store()
    source = FakeCaptureSource(
        "device A", [], failures=[(0, "device A: data format error")]
    )
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        assert pilot.app.screen is screen
        assert "nothing to capture" in app.last_status
        assert "device A: data format error" in app.last_status
        assert app.last_status_refused is True
        assert store.count() == 1


async def test_empty_capture_without_failures_is_not_refused() -> None:
    store = _import_store()
    source = FakeCaptureSource("USER", [])
    screen = LibraryScreen(store, capture_source=source)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        assert pilot.app.screen is screen
        assert app.last_status == "nothing to capture"
        assert app.last_status_refused is False


# --- dedupe and erase --------------------------------------------------------


def _dedupe_store() -> SyxLibrary:
    """One sound in three rows: a favourite survivor, a full and an FX hit."""
    store = SyxLibrary(":memory:", codec=ImportCodec())
    store.insert_record(
        b"AB\x01\x02\x03\x00",
        kind="patch",
        name="Best",
        rating=3,
        favourite=True,
    )
    store.insert_record(
        b"CD\x01\x02\x03\x00",
        kind="patch",
        name="Full",
        rating=1,
        tags="warm",
        note="from-two",
    )
    store.insert_record(
        b"EF\x01\x02\x09\x00", kind="patch", name="FX", rating=2
    )
    return store


async def test_d_first_press_only_reports_the_groups() -> None:
    store = _dedupe_store()
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        assert app.last_status == (
            "1 duplicate groups; D again to clean, E to erase rows"
        )
        assert store.count() == 3
        assert screen.chain_live is False
        assert pilot.app.screen is screen


async def test_d_second_press_confirms_each_group_and_merges_others() -> None:
    store = _dedupe_store()
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        modal = cast(ConfirmScreen, pilot.app.screen)
        assert modal.danger is True
        prompt = str(modal.query_one("#confirm-prompt").render())
        assert "Keep row 1 'Best', discard 2 duplicate(s)?" in prompt
        assert "detail:" in prompt
        assert TIER_TEXT["full"] in prompt
        assert TIER_TEXT["fx-only"] in prompt
        assert screen.chain_live is True
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert [row.id for row in store.list_records()] == [1]
        best = store.get(1)
        assert best.rating == 3
        assert best.favourite is True
        assert best.tags == "warm"
        assert best.note == "from-two"
        assert app.last_status == "cleaned: 2 discarded in 1 groups"
        assert screen.chain_live is False
        assert screen.query_one("#library-table", DataTable).row_count == 1


async def test_d_denial_skips_the_group() -> None:
    store = _dedupe_store()
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert app.last_status == "cleaned: 0 discarded in 0 groups"
        assert screen.chain_live is False


async def test_d_a_group_whose_discards_are_all_refused_is_not_counted_cleaned(
    monkeypatch: Any,
) -> None:
    store = _dedupe_store()

    def refuse(record_id: int, *, merge_into: int | None = None) -> None:
        raise ValueError(f"cannot merge record {record_id}")

    monkeypatch.setattr(store, "discard", refuse)
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert app.last_status == (
            "cleaned: 0 discarded in 0 groups; discards refused in 1 group(s)"
        )
        assert screen.chain_live is False


async def test_d_a_group_with_a_landed_discard_still_counts_as_cleaned(
    monkeypatch: Any,
) -> None:
    store = _dedupe_store()
    original = store.discard

    def refuse_row_two(
        record_id: int, *, merge_into: int | None = None
    ) -> None:
        if record_id == 2:
            raise ValueError(f"cannot merge record {record_id}")
        original(record_id, merge_into=merge_into)

    monkeypatch.setattr(store, "discard", refuse_row_two)
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert [row.id for row in store.list_records()] == [1, 2]
        assert app.last_status == "cleaned: 1 discarded in 1 groups"
        assert screen.chain_live is False


class KindlessCodec(ImportCodec):
    """The import masks with no kind declared, so nothing can be resolved."""

    kinds = {}


async def test_d_an_untierable_group_is_refused_not_presented() -> None:
    store = _dedupe_store()
    store.codec = KindlessCodec()
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        assert app.last_status == (
            "1 duplicate groups; D again to clean, E to erase rows"
        )
        await pilot.press("D")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert app.last_status == (
            "cleaned: 0 discarded in 0 groups; "
            "tiering failed in 1 group(s): "
            "row 1 'Best': unknown record kind 'patch'; known kinds: none"
        )
        assert screen.chain_live is False


class TwoWidthCodec(ImportCodec):
    """The import masks over a five-byte patch and a six-byte program."""

    kinds = {
        "patch": KindSpec("patch", 5),
        "program": KindSpec("program", 6),
    }


class ProgramOnlyCodec(TwoWidthCodec):
    """The same masks, with only the six-byte kind left declared."""

    kinds = {"program": KindSpec("program", 6)}


def _two_group_store() -> SyxLibrary:
    """A patch pair and a program pair: two duplicate groups, two widths."""
    store = SyxLibrary(":memory:", codec=TwoWidthCodec())
    store.insert_record(
        b"AB\x01\x02\x03", kind="patch", name="Best", rating=3, favourite=True
    )
    store.insert_record(b"AB\x01\x09\x03", kind="patch", name="Twin")
    store.insert_record(
        b"EF\x01\x02\x03\x00", kind="program", name="Song", rating=3
    )
    store.insert_record(b"EF\x01\x09\x08\x00", kind="program", name="Take")
    return store


async def test_d_an_untierable_group_is_skipped_walk_carries_on() -> None:
    store = _two_group_store()
    store.codec = ProgramOnlyCodec()
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        assert app.last_status == (
            "2 duplicate groups; D again to clean, E to erase rows"
        )
        await pilot.press("D")
        await pilot.pause()
        # The patch group is refused with its cause, and the program group
        # is presented as usual: the walk carried on past the refusal.
        assert "tiering failed" in app.last_status
        assert "row 1 'Best'" in app.last_status
        assert "unknown record kind 'patch'" in app.last_status
        assert app.last_status_refused is True
        modal = cast(ConfirmScreen, pilot.app.screen)
        prompt = str(modal.query_one("#confirm-prompt").render())
        assert "Keep row 3 'Song', discard 1 duplicate(s)?" in prompt
        assert TIER_TEXT["fx-only"] in prompt
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert [row.id for row in store.list_records()] == [1, 2, 3]
        assert app.last_status == (
            "cleaned: 1 discarded in 1 groups; "
            "tiering failed in 1 group(s): "
            "row 1 'Best': unknown record kind 'patch'; known kinds: program"
        )
        assert screen.chain_live is False


async def test_d_reports_no_duplicates() -> None:
    screen = LibraryScreen(_import_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        assert app.last_status == "no duplicates"
        assert screen.chain_live is False
        assert pilot.app.screen is screen


async def test_d_is_refused_while_a_chain_is_live() -> None:
    store = _dedupe_store()
    screen = LibraryScreen(store)
    screen._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen
        assert store.count() == 3


async def test_d_codec_less_library_many_groups_no_recursionerror(
    monkeypatch: Any,
) -> None:
    """Regression test for RecursionError when a codec-less library has many
    duplicate groups: the dedupe walk must advance iteratively, not recursively.

    See: src/vinsynlib/ui/library.py â the old code recurses
    ``process(index + 1)`` for every untiered group, which blows the stack
    when every group takes that branch (codec-less library).
    """
    # Build a store with many duplicate groups (5 groups, 3 rows each), using
    # ImportCodec first, then replace the codec with a kindless one so that
    # tiering always fails.  Each group uses a distinct record prefix so that
    # âduplicate_groups()â returns separate groups.
    store = SyxLibrary(":memory:", codec=ImportCodec())
    # 5 groups with different record prefixes (vary byte 4 of 6)
    for i in range(5):
        record = bytes([0xAB, 0x01, 0x02, 0x03, i, 0x00])
        store.insert_record(
            record,
            kind="patch",
            name="Patch",
            source_kind="file",
            source_path=f"patches/{i}.syx",
            source_slot=i % 16 + 1,
            tags="test",
        )
    store.codec = KindlessCodec()  # tiering will always fail
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        # First press: report the groups.
        await pilot.press("D")
        await pilot.pause()
        # Second press: start the walk.  With the iterative fix the walk
        # should finish without RecursionError and release the chain.
        await pilot.press("D")
        await pilot.pause()
        # The walk must have finished; chain_live must be released.
        assert screen.chain_live is False, "chain_live should be False after dedupe walk"
        # The closing line must name the skipped groups.
        status = app.last_status
        assert "tiering failed" in status, f"expected 'tiering failed' in status, got: {status}"
async def test_e_erases_with_a_danger_confirmation() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("E")
        await pilot.pause()
        modal = cast(ConfirmScreen, pilot.app.screen)
        assert modal.danger is True
        prompt = str(modal.query_one("#confirm-prompt").render())
        assert "Erase row 1 'Patch'? This cannot be undone." in prompt
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 2
        assert screen.query_one("#library-table", DataTable).row_count == 2
        assert app.last_status == "erased row 1 'Patch'"


async def test_e_denial_leaves_the_row_alone() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("E")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert store.count() == 3
        assert app.last_status == ""


async def test_e_is_refused_while_a_chain_is_live() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    screen._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("E")
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen
        assert store.count() == 3


# --- send --------------------------------------------------------------------


class TwoKindCodec(RecordCodec):
    """A patch and a differently sized program, to force a mixed view."""

    kinds = {
        "patch": KindSpec("patch", 5),
        "program": KindSpec("program", 6),
    }

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


def _mixed_store() -> SyxLibrary:
    store = SyxLibrary(":memory:", codec=TwoKindCodec())
    store.insert_record(b"AB\x01\x02\x03", kind="patch", name="Patch")
    store.insert_record(b"CD\x01\x02\x03\x04", kind="program", name="Song")
    return store


def _record_banks() -> tuple[list[SourceBank], Any]:
    """A handler that records each bank instead of writing anywhere."""
    banks: list[SourceBank] = []

    def handler(bank: SourceBank) -> None:
        banks.append(bank)

    return banks, handler


async def test_i_hands_a_single_kind_bank_to_the_handler() -> None:
    banks, handler = _record_banks()
    screen = LibraryScreen(_store(), favorites=favorites, send_handler=handler)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("i")
        await pilot.pause()
        assert len(banks) == 1
        bank = banks[0]
        assert bank.label == "library selection"
        assert bank.library_selection is True
        assert [row.name for row in bank.rows] == ["Patch", "Patch", "Other"]
        assert [row.kind for row in bank.rows] == ["patch"] * 3
        assert [row.slot for row in bank.rows] == [1, 2, None]
        assert bank.rows[0].favourite is False
        assert bank.rows[1].favourite is True
        assert bank.rows[1].rating == 3
        assert bank.rows[2].rating == 5
        assert bank.rows[0].record == b"AB\x01\x02\x03"
        # The annotations and provenance travel with the bank too: a
        # receiving screen can re-insert or re-label the row without
        # reaching back into the store.
        assert bank.rows[0].tags == "warm"
        assert bank.rows[0].note == "first"
        assert bank.rows[0].source_kind == "file"
        assert bank.rows[0].source_path == "patches/a.syx"
        assert bank.rows[1].source_kind == "bank"
        assert bank.rows[2].source_kind == "device"
        assert bank.rows[2].source_label == "USER"
        assert app.last_status == "handed 3 row(s) to the sender"
        assert app.last_status_refused is False
        # The handler opens its own screens; the library stays put.
        assert screen.chain_live is False
        assert pilot.app.screen is screen


async def test_i_sends_only_the_current_view_in_id_order() -> None:
    banks, handler = _record_banks()
    screen = LibraryScreen(_store(), favorites=favorites, send_handler=handler)
    screen._view = "favs"
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("i")
        await pilot.pause()
        assert len(banks) == 1
        assert [(row.name, row.slot) for row in banks[0].rows] == [
            ("Patch", 2)
        ]
        assert pilot.app.last_status == "handed 1 row(s) to the sender"


async def test_i_refuses_a_mixed_kind_view() -> None:
    banks, handler = _record_banks()
    screen = LibraryScreen(_mixed_store(), send_handler=handler)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("i")
        await pilot.pause()
        assert app.last_status == "send needs a single record kind"
        assert app.last_status_refused is True
        assert banks == []
        assert pilot.app.screen is screen


async def test_i_refuses_without_a_handler_and_names_the_seam() -> None:
    screen = LibraryScreen(_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("i")
        await pilot.pause()
        assert "send_handler" in app.last_status
        assert app.last_status_refused is True
        assert pilot.app.screen is screen


async def test_i_send_is_refused_while_a_chain_is_live() -> None:
    banks, handler = _record_banks()
    screen = LibraryScreen(_store(), send_handler=handler)
    screen._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("i")
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert banks == []


async def test_a_handler_refusal_becomes_the_send_result() -> None:
    # A planner that refuses -- an unwired seam, a selection the device
    # cannot take -- is reported, not raised: the browser stays up and the
    # reason is the last thing shown.
    def refusing(bank: SourceBank) -> None:
        raise ValueError("the selection holds more rows than the bank takes")

    screen = LibraryScreen(_store(), send_handler=refusing)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("i")
        await pilot.pause()
        assert app.last_status == (
            "send: the selection holds more rows than the bank takes"
        )
        assert app.last_status_refused is True
        assert app.screen is screen  # no exception tore the app down
        assert screen.chain_live is False
        # And the screen is still responsive afterwards.
        await pilot.press("v")
        await pilot.pause()
        assert app.last_status == "view: favourites only"


async def test_a_handler_failure_of_any_type_is_reported_not_raised() -> None:
    def broken(bank: SourceBank) -> None:
        raise RuntimeError("the import executor never opened")

    screen = LibraryScreen(_store(), send_handler=broken)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("i")
        await pilot.pause()
        assert app.last_status == "send: the import executor never opened"
        assert app.last_status_refused is True
        assert app.screen is screen


# --- preview -----------------------------------------------------------------


class FakePreviewer:
    """A synchronous adapter that returns one verdict and records its calls."""

    def __init__(
        self,
        outcome: str,
        detail: str = "",
        played: bool = False,
    ) -> None:
        self.outcome = outcome
        self.detail = detail
        self.played = played
        self.calls: list[tuple[bytes, str, bool]] = []
        self.auditions = 0

    def preview(
        self, record: bytes, kind: str, *, play: bool = False
    ) -> PreviewResult:
        self.calls.append((bytes(record), kind, play))
        if play:
            self.auditions += 1
        return PreviewResult(self.outcome, self.detail, self.played)


class FakeGate:
    """The app's write gate, with both spellings of "locked"."""

    def __init__(self, *, armed: bool = True, refusal: str = "") -> None:
        self.armed = armed
        self.refusal = refusal or "write gate is locked (press w)"

    def check(self) -> str | None:
        return None if self.armed else self.refusal

    def toggle(self) -> bool:
        self.armed = not self.armed
        return self.armed

    def describe(self) -> str:
        return "write gate ARMED" if self.armed else "write gate locked"


@pytest.mark.parametrize(
    ("outcome", "detail", "expected", "refused"),
    [
        (PREVIEW_VERIFIED, "", "preview: loaded and verified", False),
        (
            PREVIEW_REMAP,
            "2 offsets rewritten",
            "preview: loaded; 2 offsets rewritten",
            False,
        ),
        (PREVIEW_MISMATCH, "offset 3", "preview mismatch: offset 3", True),
        (
            PREVIEW_REFUSED,
            "write gate is locked (press w)",
            "preview: write gate is locked (press w)",
            True,
        ),
        (
            PREVIEW_FAILED,
            "bridge closed",
            "preview failed: bridge closed",
            True,
        ),
    ],
)
async def test_l_maps_every_preview_outcome(
    outcome: str, detail: str, expected: str, refused: bool
) -> None:
    previewer = FakePreviewer(outcome, detail)
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert app.last_status == expected
        assert app.last_status_refused is refused
        assert previewer.calls == [(b"AB\x01\x02\x03", "patch", False)]
        assert pilot.app.screen is screen


async def test_a_failed_audition_after_a_verified_load_is_named() -> None:
    # The verdict stayed verified but the audition never happened: the
    # reason rides ``detail`` with ``played=False``, so the line shows
    # both instead of reporting a success that did not entirely happen.
    previewer = FakePreviewer(
        PREVIEW_VERIFIED, detail="audition failed: no voices"
    )
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert app.last_status == (
            "preview: loaded and verified; audition failed: no voices"
        )
        assert app.last_status_refused is False
        assert pilot.app.screen is screen


async def test_a_verified_load_with_a_played_audition_names_nothing() -> None:
    # A verified verdict with a successful audition carries no detail, and
    # the line stays the plain one.
    previewer = FakePreviewer(PREVIEW_VERIFIED, detail="", played=True)
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert app.last_status == "preview: loaded and verified"
        assert app.last_status_refused is False


async def test_preview_refusal_names_the_arming_key() -> None:
    gate = FakeGate(armed=False, refusal="write gate is locked (press w)")
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(_store(), write_gate=gate, previewer=previewer)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert "press w" in app.last_status
        assert app.last_status_refused is True
        assert previewer.calls == []  # nothing was sent to the device


async def test_l_refuses_without_a_previewer_or_mid_chain() -> None:
    screen = LibraryScreen(_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert app.last_status == "no previewer"
        assert app.last_status_refused is True

    previewer = FakePreviewer(PREVIEW_VERIFIED)
    busy = LibraryScreen(_store(), previewer=previewer)
    busy._chain_live = True
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(busy)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert "chain" in app.last_status
        assert app.last_status_refused is True
        assert previewer.calls == []


async def test_l_refuses_without_a_write_gate() -> None:
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(_store(), previewer=previewer)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("l")
        await pilot.pause()
        assert (
            app.last_status
            == "preview: no write gate: the application did not pass one"
        )
        assert app.last_status_refused is True
        assert previewer.calls == []
        assert pilot.app.screen is screen


# --- preview toggles ---------------------------------------------------------


async def test_a_and_p_toggle_and_persist_to_ui_state(tmp_path: Any) -> None:
    path = tmp_path / "ui-state.toml"
    screen = LibraryScreen(_store(), ui_state_path=str(path))
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("a")
        await pilot.pause()
        assert app.last_status == "auto-preview on"
        assert app.last_status_refused is False
        assert screen._auto_preview is True
        await pilot.press("p")
        await pilot.pause()
        assert app.last_status == "auto-play on"
        assert screen._auto_play is True
        await pilot.press("a")
        await pilot.press("p")
        await pilot.pause()
        assert app.last_status == "auto-play off"
        assert screen._auto_preview is False
        assert screen._auto_play is False
        # The last toggle of each key is what the file remembers.
        assert path.exists()
        settings = config.Settings("vinsynlib", str(tmp_path / "config.toml"))
        assert settings.load_ui_bool("library.autopreview", str(path)) is False
        assert settings.load_ui_bool("library.autoplay", str(path)) is False

    # A fresh screen with the same path restores both toggles.
    settings.save_ui_state("library.autopreview", True, str(path))
    settings.save_ui_state("library.autoplay", True, str(path))
    second = LibraryScreen(_store(), ui_state_path=str(path))
    assert second._auto_preview is True
    assert second._auto_play is True


async def test_ui_state_settings_seam_writes_the_applications_file(
    tmp_path: Any,
) -> None:
    path = tmp_path / "ui-state.toml"
    settings = config.Settings("othertool", str(tmp_path / "config.toml"))
    screen = LibraryScreen(
        _store(), ui_state_path=str(path), ui_state_settings=settings
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("a")
        await pilot.press("p")
        await pilot.pause()
        assert screen._auto_preview is True
        assert screen._auto_play is True
        # Both toggles live in the file the application owns, under the
        # application's own name.
        assert settings.load_ui_bool("library.autopreview", str(path)) is True
        assert settings.load_ui_bool("library.autoplay", str(path)) is True
    # The owner guard stays the truth: a file headed by another tool's
    # name reads as nothing to that tool, the library's default included.
    stranger = config.Settings("vinsynlib", str(tmp_path / "config.toml"))
    assert stranger.load_ui_bool("library.autopreview", str(path)) is None
    assert stranger.load_ui_bool("library.autoplay", str(path)) is None


async def test_ui_state_settings_seam_restores_the_toggles(
    tmp_path: Any,
) -> None:
    path = tmp_path / "ui-state.toml"
    settings = config.Settings("othertool", str(tmp_path / "config.toml"))
    settings.save_ui_state("library.autopreview", True, str(path))
    settings.save_ui_state("library.autoplay", False, str(path))
    screen = LibraryScreen(
        _store(), ui_state_path=str(path), ui_state_settings=settings
    )
    assert screen._auto_preview is True
    assert screen._auto_play is False


async def test_toggles_are_session_only_without_a_path() -> None:
    first = LibraryScreen(_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(first)
        await pilot.pause()
        await pilot.press("a")
        await pilot.press("p")
        await pilot.pause()
        assert first._auto_preview is True
        assert first._auto_play is True
    assert LibraryScreen(_store())._auto_preview is False
    assert LibraryScreen(_store())._auto_play is False


async def test_auto_play_reaches_the_preview_adapter(tmp_path: Any) -> None:
    # ``p`` is the only switch for auditioning: with it off the adapter is
    # told not to play, and the next preview after toggling it on is told
    # to. Both the manual ``l`` and the debounced path share this call.
    path = tmp_path / "ui-state.toml"
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(
        _store(),
        previewer=previewer,
        write_gate=FakeGate(),
        ui_state_path=str(path),
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("l")
        await pilot.pause()
        assert previewer.calls == [(b"AB\x01\x02\x03", "patch", False)]
        assert previewer.auditions == 0
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("l")
        await pilot.pause()
        assert previewer.calls[-1] == (b"AB\x01\x02\x03", "patch", True)
        assert previewer.auditions == 1
        # The toggle was persisted on the way, so a fresh screen loads it.
        settings = config.Settings("vinsynlib", str(tmp_path / "config.toml"))
        assert settings.load_ui_bool("library.autoplay", str(path)) is True
    second = LibraryScreen(_store(), ui_state_path=str(path))
    assert second._auto_play is True


async def test_auto_preview_fires_after_the_debounce_on_a_move() -> None:
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        assert previewer.calls == []  # turning it on previews nothing
        await pilot.press("down")
        await pilot.pause()
        assert previewer.calls == []  # the debounce has not elapsed yet
        await pilot.pause(0.6)
        assert previewer.calls == [(b"AB\x04\x05\x06", "patch", False)]
        assert pilot.app.last_status == "preview: loaded and verified"


async def test_auto_preview_does_nothing_when_off() -> None:
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("down")
        await pilot.pause(0.6)
        assert previewer.calls == []


async def test_auto_preview_is_skipped_behind_another_screen() -> None:
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("a")
        await pilot.press("down")
        await pilot.pause()
        await pilot.app.push_screen(ReportScreen("busy", ["nothing"]))
        await pilot.pause(0.6)
        assert previewer.calls == []


async def test_auto_preview_is_skipped_while_gate_is_locked() -> None:
    gate = FakeGate(armed=False)
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(_store(), write_gate=gate, previewer=previewer)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("a")
        await pilot.press("down")
        await pilot.pause()
        screen._fire_auto_preview()
        assert previewer.calls == []
        assert pilot.app.last_status == "auto-preview on"


async def test_refill_cancels_a_pending_auto_preview() -> None:
    previewer = FakePreviewer(PREVIEW_VERIFIED)
    screen = LibraryScreen(
        _store(), previewer=previewer, write_gate=FakeGate()
    )
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await pilot.press("a")
        await pilot.press("down")
        await pilot.pause()
        assert screen._preview_timer is not None
        screen._refill_keeping_place()
        assert screen._preview_timer is None
        await pilot.pause(0.6)
        assert previewer.calls == []


# --- the write gate ----------------------------------------------------------


async def test_w_toggles_the_gate_and_names_the_new_state() -> None:
    gate = FakeGate(armed=False)
    screen = LibraryScreen(_store(), write_gate=gate)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("w")
        await pilot.pause()
        assert app.last_status == "write gate ARMED"
        assert app.last_status_refused is False
        assert gate.armed is True
        assert gate.check() is None
        await pilot.press("w")
        await pilot.pause()
        assert app.last_status == "write gate locked"
        assert gate.armed is False
        assert "press w" in gate.check()


async def test_w_is_refused_without_a_gate() -> None:
    screen = LibraryScreen(_store())
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("w")
        await pilot.pause()
        assert app.last_status == "no write gate"
        assert app.last_status_refused is True


# --- the consumer subclass's public surface ----------------------------------


class MainRouteScreen(LibraryScreen):
    """A consumer's device key, spelled only through the public surface.

    The shape nanosyned's one device key takes: a key the family does
    not bind, a pass over the current view's rows, the writes through
    the store, and a refill and status line to close. It reaches
    nothing underscored -- that is the point under test.
    """

    BINDINGS: ClassVar[list[Any]] = [Binding("M", "main_route", "Main route")]

    def action_main_route(self) -> None:
        """Rewrite the current view's records to Main outputs (``M``)."""
        if self.refuse_if_busy() is not None:
            return
        rows = self.current_rows()
        if not rows:
            self.say("no rows to rewrite")
            return
        changes = [
            (row.id, b"ZZ\x01\x02\x03")
            for row in rows
            if bytes(row.record)[:2] != b"ZZ"
        ]
        if not changes:
            self.say("all rows already route to Main")
            return
        for row_id, record in changes:
            self.library.set_record(row_id, record)
        self.refill_keeping_place()
        self.say(f"rewrote {len(changes)} row(s) to Main outputs")


async def test_a_consumer_subclass_drives_the_public_surface() -> None:
    store = _store()
    screen = MainRouteScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        # The store is the coerced one; the rows are the view's snapshot.
        assert screen.library is store
        rows = screen.current_rows()
        assert isinstance(rows, tuple)
        assert [row.id for row in rows] == [1, 2, 3]
        # Under a live chain the refusal is rendered and its sentence
        # returned; free, it says nothing and answers None.
        busy = "busy — a chain is live; action refused"
        screen._chain_live = True
        assert screen.refuse_if_busy() == busy
        assert app.last_status == busy
        assert app.last_status_refused is True
        screen._chain_live = False
        assert screen.refuse_if_busy() is None
        assert app.last_status == busy
        # say() reports through the status line in both styles.
        screen.say("device says hello", refused=True)
        assert app.last_status == "device says hello"
        assert app.last_status_refused is True
        screen.say("device says hi")
        assert app.last_status == "device says hi"
        assert app.last_status_refused is False
        # current_rows follows the view, search and rating filters, not
        # the whole store.
        await pilot.press("v")
        await pilot.pause()
        assert [row.id for row in screen.current_rows()] == [2]
        await pilot.press("v")
        await pilot.pause()
        assert [row.id for row in screen.current_rows()] == [1, 3]
        await pilot.press("v")
        await pilot.pause()
        assert [row.id for row in screen.current_rows()] == [1, 2, 3]
        # The device key writes through the store, refills keeping the
        # place, and reports through the status line.
        table = screen.query_one("#library-table", DataTable)
        table.move_cursor(row=1)
        await pilot.pause()
        await pilot.press("M")
        await pilot.pause()
        assert [store.get(row_id).name for row_id in (1, 2, 3)] == [
            "ZZ",
            "ZZ",
            "ZZ",
        ]
        assert table.cursor_row == 1  # the refill kept the place
        assert app.last_status == "rewrote 3 row(s) to Main outputs"
        assert app.last_status_refused is False
        # A second press finds nothing left to rewrite.
        await pilot.press("M")
        await pilot.pause()
        assert app.last_status == "all rows already route to Main"


async def test_the_public_surface_delegates_one_way_to_the_privates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _store()
    screen = LibraryScreen(store)
    async with BrowserApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        # The privates are unchanged and still the implementation: the
        # public spellings call them, never the other way round, so a
        # subclass overriding a public accessor cannot break the base
        # screen's own keys.
        assert isinstance(screen._rows, list)
        assert [row.id for row in screen._rows] == [1, 2, 3]
        assert screen._library is store
        assert screen._refuse_if_busy() is False

        def not_public(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("a private called a public accessor")

        monkeypatch.setattr(screen, "current_rows", not_public)
        monkeypatch.setattr(screen, "say", not_public)
        monkeypatch.setattr(screen, "refuse_if_busy", not_public)
        monkeypatch.setattr(screen, "refill_keeping_place", not_public)
        screen._say("the private's own line")
        screen._refill_keeping_place()
        assert str(screen.query_one("#library-status", Static).render()) == (
            "the private's own line"
        )
        assert isinstance(screen._rows, list)


# --- sqlite failures in callbacks are results, not crashes ------------------
#
# A locked or read-only database makes every write raise
# ``sqlite3.OperationalError``. Inside a Textual dismiss callback that
# exception escapes the screen and can take the app down (or leave a
# chain live), so each callback below must catch it, render it refused
# through the status line, and leave the screen usable.


def _set_query_only(store: SyxLibrary, on: bool = True) -> None:
    """Switch the in-memory store read-only (or back), reads unaffected."""
    store._db.execute(f"PRAGMA query_only={'ON' if on else 'OFF'}")


async def test_stop_revert_sqlite_failure_reports_and_releases_chain() -> None:
    store = _import_store()
    screen = LibraryScreen(store, import_source=lambda: [FULL, FULL, FRESH])
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_policy(pilot, 0)
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        # The keep-or-revert choice is up; now the store turns read-only,
        # so the revert the user picks next must fail as a result.
        _set_query_only(store)
        await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert screen.chain_live is False
        assert screen._import_token is None
        assert "revert failed" in app.last_status
        assert "readonly" in app.last_status
        assert "reverted 0 row(s) of 1" in app.last_status
        assert app.last_status_refused is True
        # The inserted row is still there: nothing was reverted, and the
        # failure did not pretend otherwise.
        assert store.count() == 2
        _set_query_only(store, on=False)
        # The screen is still responsive after the refused revert.
        await pilot.press("v")
        await pilot.pause()
        assert app.last_status == "view: favourites only"


async def test_tags_sqlite_failure_reports_instead_of_escaping() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("t")
        await pilot.pause()
        field = pilot.app.screen.query_one(Input)
        field.value = "cool, bright"
        _set_query_only(store)
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert screen.chain_live is False
        assert "readonly" in app.last_status
        assert app.last_status_refused is True
        assert store.get(1).tags == "warm"  # unchanged: the write refused
        _set_query_only(store, on=False)


async def test_erase_sqlite_failure_reports_instead_of_escaping() -> None:
    store = _store()
    screen = LibraryScreen(store, favorites=favorites)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("E")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        _set_query_only(store)
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert screen.chain_live is False
        assert "readonly" in app.last_status
        assert app.last_status_refused is True
        assert store.count() == 3
        _set_query_only(store, on=False)


async def test_dedupe_merge_sqlite_failure_reports_instead_of_escaping(
) -> None:
    store = _dedupe_store()
    screen = LibraryScreen(store)
    async with CallbackApp().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        app = cast(CallbackApp, pilot.app)
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        assert screen.chain_live is True
        _set_query_only(store)
        await pilot.press("y")
        await pilot.pause()
        assert pilot.app.screen is screen
        assert screen.chain_live is False
        assert screen._dedupe_token is None
        assert screen._import_token is None
        # Every merge discard refused, so the group is named refused in
        # the closing line rather than counted as cleaned.
        assert app.last_status == (
            "cleaned: 0 discarded in 0 groups; "
            "discards refused in 1 group(s)"
        )
        assert store.count() == 3
        _set_query_only(store, on=False)


def test_import_run_revert_keeps_unprocessed_ids_on_sqlite_failure(
    monkeypatch: Any,
) -> None:
    store = _import_store()
    second = store.insert_record(
        b"CD\x01\x02\x03\x00", kind="patch", name="Second"
    )
    first_row = store.get(1)
    second_row = store.get(second)
    run = ImportRun()
    run.record_insert(first_row.id, first_row.full_digest)
    run.record_insert(second_row.id, second_row.full_digest)
    original = store.discard

    def fail_second(record_id: int, **kwargs: Any) -> None:
        if record_id == second:
            raise sqlite3.OperationalError("database is locked")
        original(record_id, **kwargs)

    monkeypatch.setattr(store, "discard", fail_second)
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        run.revert(store)
    # The row dealt with before the failure is off the ledger; the
    # unprocessed id stays, so a retry can revert exactly what remains
    # and the caller can report how many landed before the failure.
    assert run.inserted_ids == [(second_row.id, second_row.full_digest)]
    assert store.count() == 1
