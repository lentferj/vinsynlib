# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""0.8.1: the optional per-record extra column in the dedupe modal."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable

from vinsynlib.similarity import SimilarityReport, SimilarPair
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui import dedupe
from vinsynlib.ui.browser import BrowserApp
from vinsynlib.ui.dedupe import DedupeScreen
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
    return lib


def provider(
    rows: tuple[Any, ...],
    cancel: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SimilarityReport:
    return SimilarityReport(
        (SimilarPair(rows[0], rows[1], 97.0, 1.0),), scanned=len(rows)
    )


def tag(record: Any) -> str:
    if record.id == 2:
        raise RuntimeError("no tag")
    return f"[b]{record.name}"


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


def labels(table: DataTable[Any]) -> list[str]:
    return [str(c.label) for c in table.columns.values()]


def keys(table: DataTable[Any]) -> list[str]:
    return [str(k.value) for k in table.columns]


async def test_exact_view_has_extra_column_after_id() -> None:
    screen = DedupeScreen(store(), extra_column=("tag", tag))
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        table = screen.query_one(DataTable)
        assert labels(table) == [
            "group",
            "id",
            "tag",
            "name",
            "kind",
            "tier",
            "source",
        ]
        assert len(set(keys(table))) == len(keys(table))
        first = table.get_row_at(0)
        second = table.get_row_at(1)
        assert first[1] == "1" and first[2] == "[b]A" and first[3] == "A"
        assert second[1] == "2" and second[2] == ""


async def test_similar_view_has_extra_column_after_each_id() -> None:
    screen = DedupeScreen(
        store(), similar_provider=provider, extra_column=("tag", tag)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.press("s")
        await app.workers.wait_for_complete()
        await pilot.pause()
        table = screen.query_one(DataTable)
        assert labels(table) == [
            "score",
            "id",
            "tag",
            "first",
            "id",
            "tag",
            "second",
            "what differs",
        ]
        assert len(set(keys(table))) == len(keys(table))
        row = table.get_row_at(0)
        assert row[:7] == ["97.0", "1", "[b]A", "▶ A", "2", "", "  B"]
        # back in exact mode the column is rebuilt there too
        await pilot.press("s")
        await pilot.pause()
        assert labels(table)[:3] == ["group", "id", "tag"]


async def test_no_extra_column_by_default() -> None:
    screen = DedupeScreen(store(), similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        table = screen.query_one(DataTable)
        assert labels(table) == [
            "group",
            "id",
            "name",
            "kind",
            "tier",
            "source",
        ]
        await pilot.press("s")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert labels(table) == [
            "score",
            "id",
            "first",
            "id",
            "second",
            "what differs",
        ]


@pytest.mark.parametrize("wired", [True, False])
async def test_library_screen_forwards_extra_column(
    monkeypatch: pytest.MonkeyPatch, wired: bool
) -> None:
    passed: list[dict[str, Any]] = []
    real = dedupe.DedupeScreen.__init__

    def spy(self: Any, *args: Any, **kwargs: Any) -> None:
        passed.append(kwargs.copy())
        real(self, *args, **kwargs)

    monkeypatch.setattr(dedupe.DedupeScreen, "__init__", spy)
    column = ("tag", lambda record: str(record.id))
    screen = LibraryScreen(
        store(),
        dedupe_screen=True,
        extra_column=column if wired else None,
    )
    app = BrowserApp()
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.press("D")
        await pilot.pause()
        assert len(passed) == 1
        if wired:
            assert passed[0]["extra_column"] is column
            modal = app.screen
            assert isinstance(modal, DedupeScreen)
            table = modal.query_one(DataTable)
            assert labels(table)[:3] == ["group", "id", "tag"]
        else:
            assert "extra_column" not in passed[0]
