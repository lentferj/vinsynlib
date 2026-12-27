# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional browsing features use the shared plain-text modals."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from textual.app import App
from textual.binding import Binding
from textual.widgets import DataTable, Static

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary, SyxRecord
from vinsynlib.ui.detail import RecordDetailScreen
from vinsynlib.ui.help import HelpModal
from vinsynlib.ui.library import KEY_HINTS, LibraryScreen
from vinsynlib.ui.modals import RatingFilter


class Codec(RecordCodec):
    kinds = {"a": KindSpec("a", 2), "b": KindSpec("b", 2)}

    def name(self, record: bytes, kind: str) -> str:
        return "Invented"

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


def store() -> SyxLibrary:
    db = SyxLibrary(":memory:", codec=Codec())
    for kind in ("a", "b", "a"):
        db.insert_record(b"ab", kind=kind, name=kind, rating=4)
    return db


async def test_kind_cycle_title_preserves_filters_and_esc_layers() -> None:
    with store() as db:
        screen = LibraryScreen(db, kind_cycle=["a", "b"])
        screen._search = "a|b"
        screen._rating_filter = RatingFilter(stars=4, at_least=True)
        screen._order = "name"
        screen._view = "non-favs"
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("T")
            assert [r.kind for r in screen.current_rows()] == ["a", "a"]
            title = str(screen.query_one("#library-title", Static).render())
            assert all(
                x in title for x in ("kind a", "a|b", "≥ 4", "sort name")
            )
            assert str(
                screen.query_one("#library-status", Static).render()
            ) == ("kind: a (2 row(s))")
            await pilot.press("T")
            assert [r.kind for r in screen.current_rows()] == ["b"]
            await pilot.press("T")
            assert len(screen.current_rows()) == 3
            await pilot.press("T", "escape")
            assert screen.search == ""
            assert screen.rating_filter is not None
            await pilot.press("escape")
            assert screen.rating_filter is None
            assert len(screen.current_rows()) == 2
            await pilot.press("escape")
            assert len(screen.current_rows()) == 3
            assert screen.view == "non-favs"
            await pilot.press("escape")
            assert screen.view == "all"
            await pilot.press("escape")
            assert pilot.app.screen is not screen


async def test_detail_and_help_raw_text_safe_once() -> None:
    calls: list[int] = []

    def detail(row: SyxRecord) -> list[str]:
        calls.append(row.id)
        return ["[red]raw[/red]", r"C:\folder\file"]

    sections = (("Project", (("x", "[red]plain"),)),)
    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="a", name="[red]name")
        screen = LibraryScreen(
            db, detail_provider=detail, help_sections=sections
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("d")
            modal = pilot.app.screen
            assert isinstance(modal, RecordDetailScreen)
            assert calls == [1]
            assert modal.lines == ["[red]raw[/red]", r"C:\folder\file"]
            title = str(
                modal.query_one("#record-detail-title", Static).render()
            )
            assert title == "Detail — [red]name"
            await pilot.press("d", "question_mark")
            help_modal = pilot.app.screen
            assert isinstance(help_modal, HelpModal)
            assert help_modal.sections == sections
            assert str(
                help_modal.query_one("#help-title", Static).render()
            ) == ("Sysex library — keys")


async def test_home_end_priority_stay_in_library() -> None:
    class Parent(App[None]):
        BINDINGS: ClassVar[list[Any]] = [
            Binding("home", "navigate", "Parent home"),
            Binding("end", "navigate", "Parent end"),
        ]
        navigations = 0

        def action_navigate(self) -> None:
            self.navigations += 1

    with store() as db:
        screen = LibraryScreen(db)
        parent = Parent()
        async with parent.run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("end")
            assert screen.query_one(DataTable).cursor_row == 2
            await pilot.press("home")
            assert screen.query_one(DataTable).cursor_row == 0
            assert parent.navigations == 0
    assert "home first row" in KEY_HINTS
    assert "end last row" in KEY_HINTS


@pytest.mark.parametrize("kinds", [[""], [" "], ["a", "a"], [" a"], ["a "]])
def test_invalid_kind_cycle_rejected(kinds: list[str]) -> None:
    with store() as db, pytest.raises(ValueError):
        LibraryScreen(db, kind_cycle=kinds)


async def test_kind_filter_also_narrows_hidden() -> None:
    with store() as db:
        for row in db.list_records():
            db.hide(row.id)
        screen = LibraryScreen(db, kind_cycle=("b",))
        screen._view = "hidden"
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_cycle_kind()
            assert [r.kind for r in screen.current_rows()] == ["b"]
