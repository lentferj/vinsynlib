# SPDX-License-Identifier: GPL-2.0-or-later
"""Mutation guards are optional, fail-closed injection seams."""

from __future__ import annotations

from typing import Any

from textual.app import App
from textual.widgets import Static

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary, SyxRecord
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.library import LibraryScreen


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 2)}

    def name(self, record: bytes, kind: str) -> str:
        return "Invented"

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


def store() -> SyxLibrary:
    db = SyxLibrary(":memory:", codec=Codec())
    db.insert_record(
        b"ab", kind="patch", name="Best", rating=5, tags="keep", note="one"
    )
    db.insert_record(
        b"ab", kind="patch", name="Other", rating=2, tags="other", note="two"
    )
    db.insert_record(b"ab", kind="patch", name="Third", rating=1)
    return db


def message(screen: LibraryScreen) -> str:
    return str(screen.query_one("#library-status", Static).render())


class ListingDiscardAdapter:
    """Pre-guard store shape: listing and discard, but no ``get`` method."""

    def __init__(self, library: SyxLibrary) -> None:
        self.library = library

    @property
    def codec(self) -> RecordCodec | None:
        return self.library.codec

    def list_records(self, **kwargs: Any) -> list[SyxRecord]:
        return self.library.list_records(**kwargs)

    def duplicate_groups(self) -> list[Any]:
        return self.library.duplicate_groups()

    def discard(self, record_id: int, **kwargs: Any) -> None:
        self.library.discard(record_id, **kwargs)


async def test_unguarded_erase_keeps_support_for_stores_without_get() -> None:
    with store() as db:
        screen = LibraryScreen(ListingDiscardAdapter(db))
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("E", "y")
            assert db.count() == 2
            assert message(screen) == "erased row 1 'Best'"


async def test_unguarded_legacy_dedupe_supports_stores_without_get() -> None:
    with store() as db:
        screen = LibraryScreen(ListingDiscardAdapter(db))
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D", "D", "y")
            assert db.count() == 1
            assert message(screen) == "cleaned: 2 discarded in 1 groups"


async def test_erase_guard_blocks_before_confirm() -> None:
    with store() as db:
        screen = LibraryScreen(db, erase_guard=lambda row: "linked preset")
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("E")
            assert pilot.app.screen is screen
            assert message(screen) == (
                "erase refused for row 1 'Best': linked preset"
            )
            assert db.count() == 3


async def test_erase_guard_rechecked_after_confirmation() -> None:
    calls: list[int] = []
    blocked = False

    def guard(row: SyxRecord) -> str | None:
        calls.append(row.id)
        return "now linked" if blocked else None

    with store() as db:
        screen = LibraryScreen(db, erase_guard=guard)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("E")
            assert isinstance(pilot.app.screen, ConfirmScreen)
            blocked = True
            await pilot.press("y")
            assert calls == [1, 1]
            assert db.count() == 3
            assert "now linked" in message(screen)


async def test_dedupe_guard_checks_all_candidates_before_prompt() -> None:
    calls: list[int] = []

    def guard(row: SyxRecord) -> str | None:
        calls.append(row.id)
        return "required by parent" if row.id == 2 else None

    with store() as db:
        screen = LibraryScreen(db, discard_guard=guard)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D")
            assert calls == []
            await pilot.press("D")
            assert pilot.app.screen is screen
            assert calls == [2, 3]
            assert db.count() == 3
            assert message(screen).startswith(
                "cleaned: 0 discarded in 0 groups; "
                "discards refused in 1 group(s)"
            )
            assert "discard refused for row 2 'Other': required by parent" in (
                message(screen)
            )


async def test_dedupe_rechecks_all_before_any_mutation() -> None:
    calls: list[int] = []
    blocked = False

    def guard(row: SyxRecord) -> str | None:
        calls.append(row.id)
        return "dependency changed" if blocked and row.id == 3 else None

    with store() as db:
        screen = LibraryScreen(db, discard_guard=guard)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D", "D")
            assert isinstance(pilot.app.screen, ConfirmScreen)
            blocked = True
            await pilot.press("y")
            assert calls == [2, 3, 2, 3]
            assert db.count() == 3
            assert "0 discarded in 0 groups" in message(screen)
            assert "row 3 'Third': dependency changed" in message(screen)
            assert not screen.chain_live


async def test_allowing_guards_preserve_annotation_merge() -> None:
    with store() as db:
        screen = LibraryScreen(db, discard_guard=lambda row: None)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D", "D", "y")
            assert db.count() == 1
            best: Any = db.get(1)
            assert best.rating == 5
            assert best.tags == "keep"
            assert best.note == "one"
            assert message(screen) == "cleaned: 2 discarded in 1 groups"
