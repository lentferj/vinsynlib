"""D04 fresh-row preflights, fail-closed seams and legacy isolation."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.similarity import SimilarityReport, SimilarPair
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
        for data, rating in (
            (b"AA\x01\x02\x03", 5),
            (b"BB\x01\x02\x03", 0),
            (b"CC\x01\x02\x03", 0),
        ):
            lib.insert_record(data, kind="patch", rating=rating)
        yield lib


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


class Tracked:
    def __init__(self, inner: SyxLibrary) -> None:
        self.inner = inner
        self.deletes: list[int] = []
        self.reads: list[int] = []
        self.read_error: Exception | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def get(self, record_id: int) -> SyxRecord:
        assert threading.current_thread() is threading.main_thread()
        self.reads.append(record_id)
        if self.read_error is not None:
            raise self.read_error
        return self.inner.get(record_id)

    def discard(self, record_id: int, **kwargs: Any) -> None:
        self.deletes.append(record_id)
        self.inner.discard(record_id, **kwargs)


async def test_nonfirst_guard_changes_while_confirmation_open(
    library: SyxLibrary,
) -> None:
    lib = Tracked(library)
    blocked = False
    seen: list[int] = []
    changes: list[int] = []

    def guard(row: SyxRecord) -> str | None:
        assert lib.deletes == []
        seen.append(row.id)
        return "now linked" if blocked and row.id == 3 else None

    screen = DedupeScreen(
        lib, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("k")
        assert isinstance(app.screen, ConfirmScreen)
        assert seen == [2, 3]
        blocked = True
        await pilot.press("y")
        assert seen == [2, 3, 2, 3]
        assert lib.reads == [2, 3, 2, 3]
        assert lib.deletes == []
        assert library.get(1).active
        assert [r.id for r in library.list_records()] == [1, 2, 3]
        assert changes == []
        assert screen._status == "keep best refused: row 3: now linked"
        assert screen.query_one("#dedupe-status", Static).has_class("refused")


@pytest.mark.parametrize("phase", ["preconfirm", "answer"])
async def test_guard_receives_fresh_store_row_not_table_snapshot(
    library: SyxLibrary, phase: str
) -> None:
    seen: list[str] = []

    def guard(row: SyxRecord) -> str | None:
        seen.append(row.note)
        return row.note or None

    screen = DedupeScreen(library, discard_guard=guard)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        screen.query_one(DataTable).move_cursor(row=1)
        if phase == "answer":
            await pilot.press("d")
            assert isinstance(app.screen, ConfirmScreen)
            assert seen == [""]
        library.set_note(2, "[red]new link[/red]")
        await pilot.press("d" if phase == "preconfirm" else "y")
        assert screen._status == "discard refused: row 2: [red]new link[/red]"
        assert str(screen.query_one("#dedupe-status", Static).render()) == (
            screen._status
        )
        assert library.get(2).active
        assert seen[-1] == "[red]new link[/red]"


@pytest.mark.parametrize("phase", ["preconfirm", "answer"])
@pytest.mark.parametrize("operation", ["keep best", "merge", "discard"])
async def test_guard_exceptions_fail_closed(
    library: SyxLibrary, phase: str, operation: str
) -> None:
    lib = Tracked(library)
    fail = phase == "preconfirm"
    changes: list[int] = []

    def guard(_row: SyxRecord) -> str | None:
        if fail:
            raise RuntimeError("[red]guard failure[/red]")
        return None

    screen = DedupeScreen(
        lib, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    key = {"keep best": "k", "merge": "m", "discard": "d"}[operation]
    async with app.run_test() as pilot:
        await pilot.pause()
        if operation != "keep best":
            screen.query_one(DataTable).move_cursor(row=1)
        await pilot.press(key)
        if phase == "answer":
            assert isinstance(app.screen, ConfirmScreen)
            fail = True
            await pilot.press("y")
        assert screen._status == (
            f"{operation} refused: row 2: discard guard failed: "
            "[red]guard failure[/red]"
        )
        assert screen.query_one("#dedupe-status", Static).has_class("refused")
        assert lib.deletes == []
        assert changes == []


@pytest.mark.parametrize("phase", ["preconfirm", "answer"])
async def test_store_read_error_names_record_and_refuses(
    library: SyxLibrary, phase: str
) -> None:
    lib = Tracked(library)
    seen: list[int] = []
    changes: list[int] = []

    def guard(row: SyxRecord) -> str | None:
        seen.append(row.id)
        return None

    screen = DedupeScreen(
        lib, discard_guard=guard, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        if phase == "answer":
            await pilot.press("k")
            assert isinstance(app.screen, ConfirmScreen)
        lib.read_error = sqlite3.Error("read locked")
        await pilot.press("k" if phase == "preconfirm" else "y")
        assert screen._status == (
            "keep best refused: row 2: cannot read current row: read locked"
        )
        assert lib.deletes == []
        assert changes == []


async def test_nonfirst_other_disappears_before_answer_no_screen_deletions(
    library: SyxLibrary,
) -> None:
    lib = Tracked(library)
    changes: list[int] = []
    screen = DedupeScreen(
        lib,
        discard_guard=lambda _row: None,
        on_changed=lambda: changes.append(1),
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("k")
        assert isinstance(app.screen, ConfirmScreen)
        library.discard(3)
        await pilot.press("y")
        assert lib.deletes == []
        assert [r.id for r in library.list_records()] == [1, 2]
        assert screen._status.startswith(
            "keep best refused: row 3: cannot read current row: "
        )
        assert changes == []


@pytest.mark.parametrize("kind", ["none", "wrong-id"])
async def test_invalid_current_record_fails_closed(
    library: SyxLibrary, kind: str
) -> None:
    lib: Any = Tracked(library)
    lib.get = lambda _rid: None if kind == "none" else library.get(1)
    screen = DedupeScreen(lib, discard_guard=lambda _row: None)
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        screen.query_one(DataTable).move_cursor(row=1)
        await pilot.press("d")
        reason = (
            "row not found" if kind == "none" else "current row id changed"
        )
        assert screen._status == (
            f"discard refused: row 2: cannot read current row: {reason}"
        )
        assert lib.deletes == []


@pytest.mark.parametrize("configured", [False, True])
async def test_legacy_default_does_not_require_get(
    library: SyxLibrary, configured: bool
) -> None:
    lib = Tracked(library)
    lib.read_error = AssertionError("legacy store has no get")
    options: dict[str, Any] = {"discard_guard": None} if configured else {}
    screen = DedupeScreen(lib, **options)
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("k", "y")
        assert lib.reads == []
        assert lib.deletes == [2, 3]
        assert [r.id for r in library.list_records()] == [1]


async def test_empty_reason_still_refuses(library: SyxLibrary) -> None:
    screen = DedupeScreen(library, discard_guard=lambda _row: "")
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("k")
        assert app.screen is screen
        assert screen._status == "keep best refused: row 2: "
        assert len(library.list_records()) == 3


async def test_cancel_stale_and_unmounted_answers_never_recheck_guard(
    library: SyxLibrary,
) -> None:
    seen: list[int] = []

    def guard(row: SyxRecord) -> str | None:
        seen.append(row.id)
        return None

    screen = DedupeScreen(library, discard_guard=guard)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("k", "n")
        assert seen == [2, 3]
        await pilot.press("k")
        screen.action_reload()
        await pilot.press("y")
        assert seen == [2, 3, 2, 3]
        await pilot.press("k")
        screen.on_unmount()
        await pilot.press("y")
        assert seen == [2, 3, 2, 3, 2, 3]
        assert len(library.list_records()) == 3


async def test_guard_unmount_prevents_confirmation(
    library: SyxLibrary,
) -> None:
    screen: DedupeScreen

    def guard(_row: SyxRecord) -> str | None:
        screen.on_unmount()
        return None

    screen = DedupeScreen(library, discard_guard=guard)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("k")
        assert app.screen is screen
        assert len(library.list_records()) == 3


@pytest.mark.parametrize("key", ["H", "1", "2"])
async def test_similarity_hides_and_worker_ignore_discard_guard(
    library: SyxLibrary, key: str
) -> None:
    provider_threads: list[int] = []

    def guard(_row: SyxRecord) -> str | None:
        pytest.fail("similarity worker/review/hide must not ask discard_guard")

    def provider(
        rows: tuple[Any, ...],
        _cancel: Callable[[], bool],
        _progress: Callable[[int, int], None],
    ) -> SimilarityReport:
        provider_threads.append(threading.get_ident())
        return SimilarityReport((SimilarPair(rows[0], rows[1], 99, 1),))

    screen = DedupeScreen(
        library, discard_guard=guard, similar_provider=provider
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("s")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert provider_threads[0] != threading.get_ident()
        await pilot.press("m", "d")
        assert "review only" in screen._status
        await pilot.press(key)
        assert len(library.list_hidden()) == 1
