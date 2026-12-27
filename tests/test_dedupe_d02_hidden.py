"""D02 stale worker and teardown adversarial checks."""

from __future__ import annotations

import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.similarity import SimilarityReport, SimilarPair
from vinsynlib.ui.dedupe import DedupeScreen


class Store:
    codec = object()

    def __init__(self) -> None:
        self.rows = tuple(
            SimpleNamespace(id=i, name=f"R{i}", kind="patch", record=b"x")
            for i in range(1, 4)
        )
        self.hidden: list[int] = []

    def duplicate_groups(self) -> list[Any]:
        return []

    def list_records(self) -> tuple[Any, ...]:
        assert threading.current_thread() is threading.main_thread()
        return self.rows

    def hide(self, rid: int) -> bool:
        self.hidden.append(rid)
        return True


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


def fast(
    rows: tuple[Any, ...],
    _cancel: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SimilarityReport:
    progress(1, 2)
    return SimilarityReport(
        (
            SimilarPair(rows[0], rows[1], 99, 1),
            SimilarPair(rows[1], rows[2], 98, 2),
        ),
        scanned=3,
        unverified=4,
        truncated=5,
        cancelled=True,
    )


async def test_summary_and_search_survives_rescan_hide() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=fast)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.press("s")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert screen._status == (
            "2 similar pair(s) among 3 record(s); "
            "5 lower-ranked pair(s) not shown; "
            "4 record(s) skipped: not verifiable; scan stopped"
        )
        screen._set_search("r3")
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert screen._search == "r3"
        assert len(screen._pairs) == 1
        await pilot.press("2")
        assert lib.hidden == [3]
        assert screen._search == "r3"
        assert len(screen._all_pairs) == 1
        assert screen._pairs == []


async def test_stale_results_progress_errors_and_completion_ignored() -> None:
    entered, release = threading.Event(), threading.Event()
    cancels: list[Callable[[], bool]] = []
    rows = Store().rows

    def blocked(
        snapshot: tuple[Any, ...],
        cancel: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> SimilarityReport:
        cancels.append(cancel)
        entered.set()
        assert release.wait(5)
        return fast(snapshot, cancel, progress)

    screen = DedupeScreen(Store(), similar_provider=blocked)
    app = Host(screen)
    async with app.run_test() as pilot:
        try:
            await pilot.press("s")
            for _ in range(100):
                if entered.is_set():
                    break
                await pilot.pause()
            assert entered.is_set()
            token = screen._scan_token
            assert token is not None
            await pilot.press("r")
            assert cancels[0]()
            screen._scan_progress(token, 999, 999)
            screen._scan_failed(token, "stale")
            screen._scan_done(
                token,
                SimilarityReport(
                    (SimilarPair(rows[0], rows[1], 1, 99),), scanned=100
                ),
            )
            assert "stale" not in screen._status
            assert screen._all_pairs == []
            await pilot.press("s")
            assert all(cancel() for cancel in cancels)
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert screen._mode == "exact"
            assert screen._pairs == []
            assert screen._status == "no duplicates"
        finally:
            release.set()


async def test_hide_cancels_pending_result_resurrection() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=fast)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.press("s")
        await app.workers.wait_for_complete()
        await pilot.pause()
        token = object()
        cancel = threading.Event()
        screen._scan_token = token
        screen._scan_cancel = cancel
        await pilot.press("1")
        assert cancel.is_set()
        screen._scan_done(
            token, fast(lib.rows, lambda: False, lambda *_: None)
        )
        assert all(1 not in (p.a.id, p.b.id) for p in screen._all_pairs)
        assert screen.query_one(DataTable).row_count == 1


async def test_unmount_cancels_and_ignores_posts() -> None:
    screen = DedupeScreen(Store(), similar_provider=fast)
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        token, cancel = object(), threading.Event()
        screen._scan_token, screen._scan_cancel = token, cancel
        before = screen._status
        screen.on_unmount()
        screen._scan_done(token, SimilarityReport(scanned=999))
        screen._scan_progress(token, 999, 999)
        assert cancel.is_set()
        assert screen._status == before


@pytest.mark.parametrize("stage", ["read", "provider", "compare"])
async def test_seam_errors_are_styled(stage: str) -> None:
    lib = Store()

    def bad(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("broken seam")

    screen = DedupeScreen(
        lib,
        similar_provider=bad if stage == "provider" else fast,
        compare_lines=bad,
    )
    if stage == "read":
        lib.list_records = bad  # type: ignore[method-assign]
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.press("s")
        await app.workers.wait_for_complete()
        await pilot.pause()
        if stage == "compare":
            await pilot.press("enter")
        assert "refused: broken seam" in screen._status
        assert screen.query_one("#dedupe-status", Static).has_class("refused")
