"""D02 visible similarity review with independent synthetic rows."""

from __future__ import annotations

import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from textual.app import App
from textual.widgets import DataTable

from vinsynlib.similarity import SimilarityReport, SimilarPair
from vinsynlib.ui.dedupe import DedupeScreen
from vinsynlib.ui.detail import RecordDetailScreen
from vinsynlib.ui.prompt import PromptScreen


class Store:
    codec = object()

    def __init__(self) -> None:
        self.rows = [
            SimpleNamespace(id=i, name=n, kind="patch", record=bytes([i]))
            for i, n in enumerate(["Alpha", "Beta", "Zed"], 1)
        ]
        self.hidden: list[int] = []
        self.threads: list[int] = []
        self.filters: list[dict[str, Any]] = []

    def duplicate_groups(self) -> list[Any]:
        return []

    def list_records(self, **filters: Any) -> list[Any]:
        self.threads.append(threading.get_ident())
        self.filters.append(filters)
        return [r for r in self.rows if r.id not in self.hidden]

    def hide(self, rid: int) -> bool:
        self.hidden.append(rid)
        return True


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


def provider(
    rows: tuple[Any, ...],
    cancel: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SimilarityReport:
    assert isinstance(rows, tuple)
    assert not cancel()
    progress(len(rows), len(rows))
    return SimilarityReport(
        (
            SimilarPair(rows[0], rows[1], 99.0, 1.0),
            SimilarPair(rows[1], rows[2], 98.0, 2.0),
        ),
        scanned=len(rows),
    )


async def scan(app: Host, pilot: Any) -> None:
    await pilot.press("s")
    await app.workers.wait_for_complete()
    await pilot.pause()


async def test_scan_snapshot_columns_and_kind() -> None:
    lib = Store()
    worker_threads: list[int] = []

    def wrapped(
        rows: tuple[Any, ...],
        cancel: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> SimilarityReport:
        worker_threads.append(threading.get_ident())
        return provider(rows, cancel, progress)

    screen = DedupeScreen(lib, similar_provider=wrapped, similar_kind="patch")
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        assert lib.threads == [threading.get_ident()]
        assert worker_threads[0] != lib.threads[0]
        assert lib.filters == [{"kind": "patch"}]
        table = screen.query_one(DataTable)
        assert [str(c.label) for c in table.columns.values()] == [
            "score",
            "id",
            "first",
            "id",
            "second",
            "what differs",
        ]
        assert table.row_count == 2
        assert table.get_row_at(0)[2] == "▶ Alpha"
        assert screen._status == "2 similar pair(s) among 3 record(s)"


async def test_side_hide_prunes_all_pairs_and_notifies_once() -> None:
    lib = Store()
    changes: list[int] = []
    screen = DedupeScreen(
        lib, similar_provider=provider, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("right")
        assert screen.query_one(DataTable).get_row_at(0)[4] == "▶ Beta"
        await pilot.press("H")
        assert lib.hidden == [2]
        assert screen._all_pairs == []
        assert changes == [1]
        assert screen.query_one(DataTable).row_count == 0


async def test_compare_injection_and_review_only() -> None:
    lib = Store()
    seen: list[SimilarPair] = []

    def lines(pair: SimilarPair) -> list[str]:
        seen.append(pair)
        return ["injected comparison"]

    screen = DedupeScreen(lib, similar_provider=provider, compare_lines=lines)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("m", "d")
        assert "review only" in screen._status
        await pilot.press("enter")
        assert isinstance(app.screen, RecordDetailScreen)
        assert app.screen.lines == ["injected comparison"]
        assert len(seen) == 1
        assert lib.hidden == []


async def test_regex_retains_invalid_and_layered_close() -> None:
    screen = DedupeScreen(Store(), similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("slash")
        assert isinstance(app.screen, PromptScreen)
        app.screen.dismiss("zED$")
        await pilot.pause()
        assert len(screen._pairs) == 1
        await pilot.press("slash")
        assert isinstance(app.screen, PromptScreen)
        app.screen.dismiss("(")
        await pilot.pause()
        assert screen._search == "zED$"
        assert "not a valid regular expression" in screen._status
        await pilot.press("q")
        assert screen._search == "" and screen._mode == "similar"
        await pilot.press("backspace")
        assert screen._mode == "exact" and app.screen_stack[-1] is screen
        await pilot.press("escape")
        assert app.screen_stack[-1] is not screen


async def test_provider_not_offered_without_injection() -> None:
    screen = DedupeScreen(Store())
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        assert screen.check_action("toggle_similar", ()) is False
        await pilot.press("s")
        assert screen._mode == "exact"
