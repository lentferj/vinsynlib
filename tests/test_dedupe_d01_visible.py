"""D01 visible acceptance: invented five-byte patches, real SQLite store."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.dedupe import (
    DedupeScreen,
    discard,
    duplicate_groups,
    keep_best,
    merge,
)


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 5)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def library() -> Iterator[Any]:
    with SyxLibrary(":memory:", codec=Codec()) as store:
        store.insert_record(
            b"AA\x01\x02\x03", kind="patch", name="Alpha", rating=5
        )
        store.insert_record(
            b"BB\x01\x02\x03",
            kind="patch",
            name="Beta",
            note="fold me",
            source_label="BANK",
        )
        yield store


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


def test_helpers_fold_and_discard(library: Any) -> None:
    group = duplicate_groups(library)[0]
    assert keep_best(library, group) == 1
    assert library.get(1).note == "fold me"
    assert duplicate_groups(library) == []
    second = library.insert_record(b"CC\x01\x02\x03", kind="patch")
    merge(library, second, 1)
    third = library.insert_record(b"DD\x01\x02\x03", kind="patch")
    discard(library, third)
    assert len(library.list_records()) == 1


async def test_exact_columns_and_rows(library: Any) -> None:
    screen = DedupeScreen(library)
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        table = screen.query_one(DataTable)
        assert [str(c.label) for c in table.columns.values()] == [
            "group",
            "id",
            "name",
            "kind",
            "tier",
            "source",
        ]
        assert table.get_row_at(0) == ["1", "1", "Alpha", "patch", "full", ""]
        assert table.get_row_at(1)[-1] == "BANK"
        assert screen._status == "1 duplicate group(s), 2 row(s)"


@pytest.mark.parametrize("key", ["k", "b", "enter", "m", "d"])
async def test_danger_confirmation_and_one_change(
    library: Any, key: str
) -> None:
    changes: list[int] = []
    screen = DedupeScreen(library, on_changed=lambda: changes.append(1))
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        if key in ("m", "d"):
            screen.query_one(DataTable).move_cursor(row=1)
        await pilot.press(key)
        confirm = app.screen
        assert isinstance(confirm, ConfirmScreen)
        expected = {
            "m": (
                "Merge row 2 'Beta' into survivor 1? "
                "Annotations are folded in."
            ),
            "d": "Discard row 2 'Beta'? This cannot be undone.",
        }.get(key, "Keep best row 1 'Alpha', discard 1 duplicate(s)?")
        assert confirm.prompt_text == expected
        assert confirm.danger and confirm.cancel_text == "Keep"
        assert changes == []
        await pilot.press("y")
        await pilot.pause()
        assert changes == [1]
        assert screen.query_one(DataTable).row_count == 0
        assert len(library.list_records()) == 1
        assert library.get(1).note == ("" if key == "d" else "fold me")


async def test_cancel_hide_and_reload(library: Any) -> None:
    changes: list[int] = []
    screen = DedupeScreen(library, on_changed=lambda: changes.append(1))
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("k", "n")
        assert changes == []
        await pilot.press("down", "H")
        assert library.get(2).active is False
        assert changes == [1]
        assert screen._status == (
            "hid row 2 'Beta'; restore it from the library: "
            "v to the hidden view, then H"
        )
        library.restore(2)
        await pilot.press("r")
        assert screen.query_one(DataTable).row_count == 2


@pytest.mark.parametrize("key", ["escape", "q", "backspace"])
async def test_close(library: Any, key: str) -> None:
    screen = DedupeScreen(library)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press(key)
        await pilot.pause()
        assert app.screen is not screen


async def test_missing_codec_refuses() -> None:
    screen = DedupeScreen(object())
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        assert screen._status == "dedupe refused: no library codec"
        assert screen.query_one("#dedupe-status", Static).has_class("refused")
