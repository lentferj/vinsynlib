# SPDX-License-Identifier: GPL-2.0-or-later
"""Hidden browser and ledger contract; self-contained synthetic codec."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib.syxdb import (
    DuplicatePolicy,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
)
from vinsynlib.ui.library import KEY_HINTS, LibraryScreen, SourceRow
from vinsynlib.ui.modals import RatingFilter


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:1].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 8), (24, 8))


def store() -> SyxLibrary:
    return SyxLibrary(":memory:", codec=Codec())


def text(screen: LibraryScreen, widget: str = "status") -> str:
    return str(screen.query_one(f"#library-{widget}", Static).render())


async def test_hide_restore_cycle_and_empty_state() -> None:
    with store() as db:
        first = db.insert_record(b"A\x01\x02\x03", kind="patch")
        db.insert_record(b"B\x02\x03\x04", kind="patch")
        screen = LibraryScreen(db)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("H")
            assert [r.id for r in screen.current_rows()] == [2]
            assert text(screen) == (
                "hid row 1 'A' — v cycles to the hidden view, "
                "H there restores it"
            )
            for expected in ("favs", "non-favs", "hidden"):
                screen.action_cycle_view()
                assert screen.view == expected
            assert [r.id for r in screen.current_rows()] == [first]
            await pilot.press("H")
            assert text(screen) == "restored row 1 'A'"
            assert "nothing is hidden" in text(screen, "title")
            assert "nothing is hidden" in text(screen, "detail").lower()
            screen.action_cycle_view()
            assert screen.view == "all"
            assert len(screen.current_rows()) == 2
    assert KEY_HINTS.count("H hide/restore") == 1


async def test_hidden_keeps_search_rating_order_and_no_favourite_filter() -> (
    None
):
    with store() as db:
        for name, rating in (("Zulu", 5), ("Alpha", 4), ("Low", 1)):
            rid = db.insert_record(
                b"A\x01\x02\x03", kind="patch", name=name, rating=rating
            )
            db.hide(rid)
        db.insert_record(b"B\x01\x02\x03", kind="patch", name="Active")
        screen = LibraryScreen(db)
        screen._view = "hidden"
        screen._search = "a|z"
        screen._rating_filter = RatingFilter(stars=4, at_least=True)
        screen._order = "name"
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            assert [r.name for r in screen.current_rows()] == ["Alpha", "Zulu"]
            title = text(screen, "title")
            assert all(
                x in title for x in ("hidden", "a|z", "≥ 4", "sort name")
            )


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize(
    "policy",
    [DuplicatePolicy.DISCARD_SOUND, DuplicatePolicy.DISCARD_FULL],
)
def test_hidden_filter_ignores_name_and_fx(
    apply: bool, policy: DuplicatePolicy
) -> None:
    with store() as db:
        rid = db.insert_record(b"A\x01\x02\x03", kind="patch")
        db.hide(rid)
        screen = LibraryScreen(db)
        hidden = SourceRow("Renamed", b"Z\x01\x02\x09", "patch")
        fresh = SourceRow("Fresh", b"B\x02\x02\x03", "patch")
        rows, count, note = screen.filter_import_rows(
            [hidden, fresh], policy, apply=apply
        )
        assert rows == [fresh] and rows[0] is fresh
        assert (count, note) == (1, " (1 already hidden)")


async def test_all_hidden_live_and_dry_uniform_ledger() -> None:
    with store() as db:
        rid = db.insert_record(b"A\x01\x02\x03", kind="patch")
        db.hide(rid)
        screen = LibraryScreen(db)
        rows = [SourceRow("Z", b"Z\x01\x02\x04", "patch")]
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen._run_import(rows, DuplicatePolicy.DISCARD_SOUND)
            assert text(screen) == (
                "imported 0, skipped 0, asked 0 (1 already hidden)"
            )
            screen._run_import(
                rows, DuplicatePolicy.DISCARD_SOUND, apply=False
            )
            assert text(screen) == (
                "imported 0, skipped 0, asked 0 (dry run) (1 already hidden)"
            )
            assert not screen.chain_live
            assert len(db.list_records(inactive=True)) == 1


async def test_custom_filter_once_capture_tail_and_failure() -> None:
    class Screen(LibraryScreen):
        calls: ClassVar[list[bool]] = []
        broken = False

        def filter_import_rows(
            self,
            rows: list[SourceRow],
            policy: DuplicatePolicy,
            *,
            apply: bool,
        ) -> tuple[list[SourceRow], int, str]:
            self.calls.append(apply)
            if self.broken:
                raise LookupError("hook unavailable")
            return [], len(rows), " (1 already hidden)"

    with store() as db:
        screen = Screen(db)
        row = SourceRow("A", b"A\x01\x02\x03", "patch")
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen._run_import(
                [row],
                DuplicatePolicy.BYPASS,
                verb="captured",
                noun="capture",
                tail=" from BANK; 1 failed slot(s): 7: timeout",
                include_asked=False,
            )
            assert text(screen) == (
                "captured 0, skipped 0 from BANK; 1 failed slot(s): 7: timeout"
                " (1 already hidden)"
            )
            screen._run_import([row], DuplicatePolicy.BYPASS, apply=False)
            assert screen.calls == [True, False]
            screen.broken = True
            screen._run_import([row], DuplicatePolicy.BYPASS)
            assert text(screen) == "import stopped: hook unavailable"
            assert not db.list_records(inactive=True)
            assert not screen.chain_live


async def test_public_cycle_ignores_old_private_cycle() -> None:
    class Screen(LibraryScreen):
        view_cycle: ClassVar[tuple[str, ...]] = ("all", "hidden")
        _VIEW_CYCLE = ("all", "favs")

    with store() as db:
        screen = Screen(db)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_cycle_view()
            assert screen.view == "hidden"
            screen.action_cycle_view()
            assert screen.view == "all"


async def test_unsupported_store_keeps_three_cycle_and_refuses_h() -> None:
    class Store:
        def list_records(self, **filters: Any) -> list[Any]:
            assert "hidden_only" not in filters
            return []

    screen = LibraryScreen(Store())
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        for expected in ("favs", "non-favs", "all"):
            screen.action_cycle_view()
            assert screen.view == expected
        assert screen.check_action("toggle_hide", ()) is False
        screen.action_toggle_hide()
        assert text(screen) == "no hide/restore store"
