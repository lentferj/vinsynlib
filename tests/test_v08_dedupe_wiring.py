# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""B08: explicit shared-modal opt-in and mounted library refresh."""

from __future__ import annotations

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


def store() -> SyxLibrary:
    lib = SyxLibrary(":memory:", codec=Codec())
    lib.insert_record(b"A\x01\x02", kind="patch")
    lib.insert_record(b"B\x01\x02", kind="patch")
    lib.insert_record(b"C\x03\x04", kind="patch")
    return lib


async def test_default_d_still_reports_before_cleaning() -> None:
    app = BrowserApp()
    screen = LibraryScreen(store())
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        assert app.screen is screen
        assert "D again to clean" in app.last_status
        assert screen.library.count() == 3


async def test_opt_in_opens_the_shared_modal_and_refreshes_after_change() -> (
    None
):
    lib = store()
    app = BrowserApp()
    screen = LibraryScreen(lib, dedupe_screen=True)
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.pause()
        await pilot.press("D")
        await pilot.pause()
        modal = app.screen
        assert type(modal).__name__ == "DedupeScreen"
        modal.query_one("#dedupe-table", DataTable).move_cursor(row=1)
        await pilot.press("d", "y")
        await pilot.pause()
        assert lib.count() == 2
        assert len(screen.current_rows()) == 2
        lib.insert_record(b"D\x05\x06", kind="patch")
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is screen
        assert len(screen.current_rows()) == 3


async def test_repeated_d_and_busy_d_do_not_stack_modals() -> None:
    app = BrowserApp()
    screen = LibraryScreen(store(), dedupe_screen=True)
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.pause()
        screen._chain_live = True
        screen.action_dedupe()
        assert app.screen is screen
        assert app.last_status_refused
        screen._chain_live = False
        screen.action_dedupe()
        await pilot.pause()
        modal = app.screen
        count = len(app.screen_stack)
        screen.action_dedupe()
        await pilot.pause()
        assert app.screen is modal
        assert len(app.screen_stack) == count
