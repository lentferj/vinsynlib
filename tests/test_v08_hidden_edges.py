# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent edge checks; never imports another acceptance module."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib.syxdb import DuplicatePolicy
from vinsynlib.ui.library import LibraryScreen, SourceRow
from vinsynlib.ui.modals import RatingFilter


class Store:
    def list_records(self, **filters: Any) -> list[Any]:
        return []


@pytest.mark.parametrize("error", [ValueError, RuntimeError, sqlite3.Error])
@pytest.mark.parametrize("apply", [False, True])
def test_index_build_fallback(error: type[Exception], apply: bool) -> None:
    class Broken(Store):
        def hidden_sounds(self) -> Any:
            raise error("not indexed")

    rows = [SourceRow("X", b"", "patch")]
    result = LibraryScreen(Broken()).filter_import_rows(
        rows, DuplicatePolicy.DISCARD_SOUND, apply=apply
    )
    assert result == (rows, 0, "")
    assert result[0] is not rows


def test_bypass_does_not_build_and_missing_method_falls_back() -> None:
    class NoBuild(Store):
        def hidden_sounds(self) -> Any:
            raise AssertionError("BYPASS must not build")

    rows = [SourceRow("X", b"bad", "patch")]
    for db in (Store(), NoBuild()):
        assert LibraryScreen(db).filter_import_rows(
            rows, DuplicatePolicy.BYPASS, apply=False
        ) == (rows, 0, "")


def test_one_index_per_call_and_invalid_row_kept() -> None:
    class Index:
        def find(self, data: bytes, kind: str) -> list[int]:
            assert kind == "patch"
            if not data:
                raise ValueError("bad")
            return [1]

    class Indexed(Store):
        builds = 0

        def hidden_sounds(self) -> Index:
            self.builds += 1
            return Index()

    db = Indexed()
    bad = SourceRow("bad", b"", "patch")
    rows = [bad, SourceRow("hidden", b"ok", "patch")]
    assert LibraryScreen(db).filter_import_rows(
        rows, DuplicatePolicy.DISCARD_SOUND, apply=False
    ) == ([bad], 1, " (1 already hidden)")
    assert db.builds == 1


def test_hidden_query_exact_keywords() -> None:
    class Query(Store):
        def hide(self, row_id: int) -> bool:
            return True

        def list_records(self, **filters: Any) -> list[Any]:
            assert filters == {
                "hidden_only": True,
                "search": "x",
                "favourites": None,
                "rating_equal": 3,
                "rating_at_least": None,
                "order": "rating",
            }
            return []

    screen = LibraryScreen(Query())
    screen._view = "hidden"
    screen._search = "x"
    screen._rating_filter = RatingFilter(stars=3, at_least=False)
    screen._order = "rating"
    assert screen.visible_records() == []


async def test_hide_busy_precedes_selection_and_capability() -> None:
    screen = LibraryScreen(Store())
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen._chain_live = True
        screen.action_toggle_hide()
        status = screen.query_one("#library-status", Static)
        assert "busy" in str(status.render())
        assert status.has_class("refused")
        screen._chain_live = False


@pytest.mark.parametrize("apply", [False, True])
async def test_custom_filter_exception_is_refused_before_any_write(
    apply: bool,
) -> None:
    class Broken(LibraryScreen):
        def filter_import_rows(
            self,
            rows: list[SourceRow],
            policy: DuplicatePolicy,
            *,
            apply: bool,
        ) -> tuple[list[SourceRow], int, str]:
            raise TypeError("[red]hook error")

    screen = Broken(Store())
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen._run_import([], DuplicatePolicy.BYPASS, apply=apply)
        status = screen.query_one("#library-status", Static)
        assert "hook error" in str(status.render())
        assert status.has_class("refused")
        assert not screen.chain_live
