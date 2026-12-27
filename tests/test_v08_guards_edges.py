# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent fail-closed and cancellation guard edges."""

from __future__ import annotations

from typing import Any

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.library import LibraryScreen


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 2)}

    def name(self, record: bytes, kind: str) -> str:
        return "[red]row"

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


@pytest.mark.parametrize("reason", ["", "[red]linked", "exception"])
async def test_erase_empty_reason_or_guard_exception_blocks(
    reason: str,
) -> None:
    def guard(row: Any) -> str | None:
        if reason == "exception":
            raise TypeError("guard backend offline")
        return reason

    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="patch")
        screen = LibraryScreen(db, erase_guard=guard)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_erase()
            assert pilot.app.screen is screen
            assert db.count() == 1
            status = screen.query_one("#library-status", Static)
            assert status.has_class("refused")
            assert "row 1 '[red]row'" in str(status.render())
            expected = "guard failed: guard backend offline"
            assert (expected if reason == "exception" else reason) in str(
                status.render()
            )


async def test_cancel_and_busy_callback_do_not_write() -> None:
    calls: list[int] = []

    def guard(row: Any) -> None:
        calls.append(row.id)

    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="patch")
        screen = LibraryScreen(db, erase_guard=guard)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("E", "n")
            assert calls == [1]
            await pilot.press("E")
            screen._chain_live = True
            await pilot.press("y")
            assert calls == [1, 1]
            assert db.count() == 1
            screen._chain_live = False


async def test_discard_guard_exception_is_named_and_chain_released() -> None:
    def guard(row: Any) -> None:
        raise LookupError("dependencies offline")

    with SyxLibrary(":memory:", codec=Codec()) as db:
        for rating in (5, 1):
            db.insert_record(b"ab", kind="patch", rating=rating)
        screen = LibraryScreen(db, discard_guard=guard)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("D", "D")
            assert db.count() == 2
            assert not screen.chain_live
            message = str(screen.query_one("#library-status", Static).render())
            assert "discards refused in 1 group(s)" in message
            assert "guard failed: dependencies offline" in message
