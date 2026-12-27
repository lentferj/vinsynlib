"""D04 dependency policy, using real stores and invented patches."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    SyxRecord,
)
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.dedupe import DedupeScreen


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 5)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def library() -> Iterator[SyxLibrary]:
    with SyxLibrary(":memory:", codec=Codec()) as lib:
        lib.insert_record(
            b"AA\x01\x02\x03", kind="patch", name="Best", rating=5
        )
        lib.insert_record(
            b"BB\x01\x02\x03", kind="patch", name="Other", note="fold me"
        )
        yield lib


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


@pytest.mark.parametrize(
    ("key", "operation"),
    [
        ("k", "keep best"),
        ("b", "keep best"),
        ("enter", "keep best"),
        ("m", "merge"),
        ("d", "discard"),
    ],
)
async def test_guard_refuses_before_confirmation(
    library: SyxLibrary, key: str, operation: str
) -> None:
    seen: list[int] = []
    changes: list[int] = []

    def guard(record: SyxRecord) -> str | None:
        assert threading.current_thread() is threading.main_thread()
        seen.append(record.id)
        return "referenced by row 99"

    screen = DedupeScreen(
        library, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        if key in ("m", "d"):
            screen.query_one(DataTable).move_cursor(row=1)
        await pilot.press(key)
        assert app.screen is screen
        assert seen == [2]
        assert screen._status == (
            f"{operation} refused: row 2: referenced by row 99"
        )
        assert screen.query_one("#dedupe-status", Static).has_class("refused")
        assert [r.id for r in library.list_records()] == [1, 2]
        assert changes == []


@pytest.mark.parametrize(
    ("key", "operation"),
    [("k", "keep best"), ("m", "merge"), ("d", "discard")],
)
async def test_guard_is_rechecked_after_answer(
    library: SyxLibrary, key: str, operation: str
) -> None:
    locked = False
    seen: list[SyxRecord] = []
    changes: list[int] = []

    def guard(record: SyxRecord) -> str | None:
        seen.append(record)
        return "new dependency" if locked else None

    screen = DedupeScreen(
        library, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        if key in ("m", "d"):
            screen.query_one(DataTable).move_cursor(row=1)
        await pilot.press(key)
        assert isinstance(app.screen, ConfirmScreen)
        assert [r.id for r in seen] == [2]
        locked = True
        await pilot.press("y")
        assert screen._status == f"{operation} refused: row 2: new dependency"
        assert [r.id for r in seen] == [2, 2]
        assert seen[0] is not seen[1]
        assert [r.id for r in library.list_records()] == [1, 2]
        assert changes == []


@pytest.mark.parametrize("key", ["k", "m"])
async def test_survivor_not_guarded_when_not_discarded(
    library: SyxLibrary, key: str
) -> None:
    seen: list[int] = []
    changes: list[int] = []

    def guard(record: SyxRecord) -> str | None:
        seen.append(record.id)
        return "survivor protected" if record.id == 1 else None

    screen = DedupeScreen(
        library, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        if key == "m":
            screen.query_one(DataTable).move_cursor(row=1)
        await pilot.press(key, "y")
        assert seen == [2, 2]
        assert [r.id for r in library.list_records()] == [1]
        assert library.get(1).note == "fold me"
        assert changes == [1]


async def test_discard_survivor_is_guarded(library: SyxLibrary) -> None:
    seen: list[int] = []

    def guard(record: SyxRecord) -> str | None:
        seen.append(record.id)
        return "survivor protected"

    screen = DedupeScreen(library, discard_guard=guard)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("d")
        assert app.screen is screen
        assert seen == [1]
        assert screen._status == "discard refused: row 1: survivor protected"
        assert [r.id for r in library.list_records()] == [1, 2]


async def test_guarded_nonfirst_other_refuses_whole_group(
    library: SyxLibrary,
) -> None:
    library.insert_record(b"CC\x01\x02\x03", kind="patch")
    seen: list[int] = []
    changes: list[int] = []

    def guard(record: SyxRecord) -> str | None:
        seen.append(record.id)
        return "last other is linked" if record.id == 3 else None

    screen = DedupeScreen(
        library, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("k")
        assert app.screen is screen
        assert seen == [2, 3]
        assert screen._status == (
            "keep best refused: row 3: last other is linked"
        )
        assert [r.id for r in library.list_records()] == [1, 2, 3]
        assert library.get(1).note == ""
        assert changes == []


async def test_exact_hide_is_not_guarded(library: SyxLibrary) -> None:
    changes: list[int] = []

    def guard(_record: SyxRecord) -> str | None:
        pytest.fail("reversible hide must not ask discard_guard")

    screen = DedupeScreen(
        library, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("H")
        assert library.get(1).active is False
        assert library.get(2).active is True
        assert changes == [1]
