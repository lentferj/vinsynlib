# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""0.8.1: batch hide of one side in the similar view (``B``)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, TypeVar

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.similarity import SimilarityReport, SimilarPair
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.dedupe import DedupeScreen
from vinsynlib.ui.modals import ChoiceScreen
from vinsynlib.ui.prompt import PromptScreen

NAMES = ["Alpha", "Beta", "Gamma", "Delta", "Eps"]
# (first index, second index, score) over the rows above
LINKS = [(0, 1, 99.0), (1, 2, 95.0), (0, 2, 91.0), (2, 3, 85.0), (3, 4, 80.0)]


class Store:
    codec = object()

    def __init__(self, *, fail: tuple[int, ...] = ()) -> None:
        self.rows = [
            SimpleNamespace(id=i, name=n, kind="patch", record=bytes([i]))
            for i, n in enumerate(NAMES, 1)
        ]
        self.hidden: list[int] = []
        self.fail = fail

    def duplicate_groups(self) -> list[Any]:
        return []

    def list_records(self, **_filters: Any) -> list[Any]:
        return [r for r in self.rows if r.id not in self.hidden]

    def hide(self, rid: int) -> bool:
        if rid in self.fail:
            raise KeyError(f"no row {rid}")
        if rid in self.hidden:
            return False
        self.hidden.append(rid)
        return True


class TxStore(Store):
    def __init__(self) -> None:
        super().__init__()
        self.log: list[str] = []

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.log.append("begin")
        yield
        self.log.append("commit")

    def hide(self, rid: int) -> bool:
        self.log.append(f"hide {rid}")
        return super().hide(rid)


def provider(
    rows: tuple[Any, ...],
    cancel: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SimilarityReport:
    by_pos = list(rows)
    pairs = tuple(
        SimilarPair(by_pos[a], by_pos[b], score, 100.0 - score)
        for a, b, score in LINKS
        if a < len(by_pos) and b < len(by_pos)
    )
    return SimilarityReport(pairs, scanned=len(rows))


def empty_provider(
    rows: tuple[Any, ...],
    cancel: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SimilarityReport:
    return SimilarityReport((), scanned=len(rows))


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


async def scan(app: Host, pilot: Any) -> None:
    await pilot.press("s")
    await app.workers.wait_for_complete()
    await pilot.pause()


async def answer(app: Host, pilot: Any, value: Any) -> None:
    app.screen.dismiss(value)
    await pilot.pause()


T = TypeVar("T")


def top(app: Host, kind: type[T]) -> T:
    screen = app.screen
    assert isinstance(screen, kind)
    return screen


def on_top(app: Host, screen: DedupeScreen) -> bool:
    return app.screen_stack[-1] is screen


def pair_ids(screen: DedupeScreen) -> list[tuple[int, int]]:
    return [(p.a.id, p.b.id) for p in screen._all_pairs]


def refused(screen: DedupeScreen) -> bool:
    return screen.query_one("#dedupe-status", Static).has_class("refused")


async def test_refused_outside_similar_view() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await pilot.pause()
        assert screen.check_action("batch_hide", ()) is True
        await pilot.press("B")
        assert on_top(app, screen)
        assert screen._status == "B batch-hides in the similar view (s)"
        assert refused(screen)
        assert lib.hidden == []


async def test_not_offered_without_provider() -> None:
    screen = DedupeScreen(Store())
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        assert screen.check_action("batch_hide", ()) is False
        await pilot.press("B")
        assert screen._pending is None


async def test_lower_b_still_keeps_best_in_exact_view() -> None:
    screen = DedupeScreen(Store(), similar_provider=provider)
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press("b")
        assert screen._status == "no duplicate group selected"


async def test_refused_with_no_pairs_shown() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=empty_provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        assert on_top(app, screen)
        assert screen._status == "batch hide refused: no pairs shown"
        assert refused(screen)


async def test_refused_while_scan_runs() -> None:
    screen = DedupeScreen(Store(), similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        screen._scan_token = object()
        screen._scan_cancel = threading.Event()
        await pilot.press("B")
        assert on_top(app, screen)
        assert screen._status == (
            "batch hide refused: the similar scan is still running"
        )
        assert refused(screen)


async def test_refused_when_busy() -> None:
    screen = DedupeScreen(Store(), similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        screen._pending = object()
        await pilot.press("B")
        assert on_top(app, screen)
        assert screen._status == "batch hide refused: busy"


async def test_side_and_threshold_prompts_and_defaults() -> None:
    screen = DedupeScreen(Store(), similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        choice = app.screen
        assert isinstance(choice, ChoiceScreen)
        assert choice._title == "Batch hide: which side"
        assert choice._choices == [
            "first (1) — keeps the higher id",
            "second (2) — keeps the lower id",
        ]
        assert choice._current == 0
        await answer(app, pilot, 1)
        prompt = app.screen
        assert isinstance(prompt, PromptScreen)
        assert prompt._prompt_text == (
            "Hide side 2 of every shown pair scoring at least (0-100):"
        )
        assert prompt._current == "99.0"
        await answer(app, pilot, None)
        assert on_top(app, screen)
        assert screen._status == "batch hide cancelled"
        assert screen._pending is None

        # the default side follows the current side, the default score the
        # highlighted pair
        await pilot.press("right")
        screen.query_one(DataTable).move_cursor(row=2)
        await pilot.press("B")
        assert top(app, ChoiceScreen)._current == 1
        await answer(app, pilot, 0)
        assert top(app, PromptScreen)._prompt_text.startswith("Hide side 1 ")
        assert top(app, PromptScreen)._current == "91.0"


async def test_escape_on_side_choice_cancels() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        assert isinstance(app.screen, ChoiceScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert on_top(app, screen)
        assert screen._status == "batch hide cancelled"
        assert screen._pending is None
        assert lib.hidden == []


async def test_default_never_excludes_the_highlighted_pair() -> None:
    def odd(
        rows: tuple[Any, ...],
        cancel: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> SimilarityReport:
        return SimilarityReport(
            (SimilarPair(rows[0], rows[1], 89.46, 1.0),), scanned=len(rows)
        )

    screen = DedupeScreen(Store(), similar_provider=odd)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 0)
        assert top(app, PromptScreen)._current == "89.4"


@pytest.mark.parametrize("bad", ["abc", "nan", "101", "-1", "inf", ""])
async def test_bad_threshold_reprompts_with_typed_text(bad: str) -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, bad)
        assert isinstance(app.screen, PromptScreen)
        assert top(app, PromptScreen)._current == bad
        assert screen._status == (
            f"batch hide refused: '{bad}' is not a score from 0 to 100"
        )
        assert refused(screen)
        await answer(app, pilot, "89 %")
        assert isinstance(app.screen, ConfirmScreen)
        assert top(app, ConfirmScreen).prompt_text == (
            "Hide 2 record(s): side 2 of 3 shown pair(s) scoring at least "
            "89.0?"
        )
        assert lib.hidden == []


async def test_confirm_no_hides_nothing() -> None:
    lib = Store()
    changes: list[int] = []
    screen = DedupeScreen(
        lib, similar_provider=provider, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "90")
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("n")
        await pilot.pause()
        assert on_top(app, screen)
        assert lib.hidden == []
        assert changes == []
        assert len(screen._all_pairs) == len(LINKS)
        assert screen._pending is None


async def test_confirm_yes_hides_side_prunes_and_notifies_once() -> None:
    lib = Store()
    changes: list[int] = []
    screen = DedupeScreen(
        lib, similar_provider=provider, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "90")
        assert top(app, ConfirmScreen).prompt_text == (
            "Hide 2 record(s): side 2 of 3 shown pair(s) scoring at least "
            "90.0?"
        )
        await pilot.press("y")
        await pilot.pause()
        assert on_top(app, screen)
        assert lib.hidden == [2, 3]
        assert pair_ids(screen) == [(4, 5)]
        assert screen.query_one(DataTable).row_count == 1
        assert changes == [1]
        assert screen._status == (
            "batch hid 2 record(s) (side 2, score ≥ 90.0); restore them from "
            "the library: v to the hidden view, then H"
        )
        assert not refused(screen)


async def test_side_one_keeps_the_higher_ids() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 0)
        await answer(app, pilot, "85")
        assert top(app, ConfirmScreen).prompt_text == (
            "Hide 3 record(s): side 1 of 4 shown pair(s) scoring at least "
            "85.0?"
        )
        await pilot.press("y")
        await pilot.pause()
        assert lib.hidden == [1, 2, 3]
        assert pair_ids(screen) == [(4, 5)]


async def test_search_narrows_the_batch() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("slash")
        await answer(app, pilot, "^delta$")
        assert [(p.a.id, p.b.id) for p in screen._pairs] == [(3, 4), (4, 5)]
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "0")
        assert top(app, ConfirmScreen).prompt_text == (
            "Hide 2 record(s): side 2 of 2 shown pair(s) scoring at least 0.0?"
        )
        await pilot.press("y")
        await pilot.pause()
        assert lib.hidden == [4, 5]
        # unshown pairs without a hidden id stay; the search still applies
        assert pair_ids(screen) == [(1, 2), (2, 3), (1, 3)]
        assert screen._search == "^delta$"
        assert screen._pairs == []


async def test_no_pair_above_threshold_says_so() -> None:
    lib = Store()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 0)
        await answer(app, pilot, "99.5")
        assert on_top(app, screen)
        assert screen._status == (
            "batch hide: no shown pair scores at least 99.5"
        )
        assert screen._pending is None
        assert lib.hidden == []


async def test_failed_hide_is_counted_and_the_rest_are_hidden() -> None:
    lib = Store(fail=(3,))
    changes: list[int] = []
    screen = DedupeScreen(
        lib, similar_provider=provider, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "80")
        assert top(app, ConfirmScreen).prompt_text.startswith(
            "Hide 4 record(s): "
        )
        await pilot.press("y")
        await pilot.pause()
        assert lib.hidden == [2, 4, 5]
        assert pair_ids(screen) == [(1, 3)]
        assert changes == [1]
        assert screen._status == (
            "batch hid 3 record(s) (side 2, score ≥ 80.0); restore them from "
            "the library: v to the hidden view, then H; 1 failed "
            "(first: row 3: 'no row 3')"
        )
        assert refused(screen)


async def test_already_hidden_counts_as_no_change() -> None:
    lib = Store()
    changes: list[int] = []
    screen = DedupeScreen(
        lib, similar_provider=provider, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        lib.hidden.append(2)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "90")
        await pilot.press("y")
        await pilot.pause()
        assert lib.hidden == [2, 3]
        assert changes == [1]
        assert screen._status.endswith("; 1 no change (already hidden)")
        assert pair_ids(screen) == [(4, 5)]


async def test_batch_runs_in_one_transaction_when_offered() -> None:
    lib = TxStore()
    screen = DedupeScreen(lib, similar_provider=provider)
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "90")
        await pilot.press("y")
        await pilot.pause()
        assert lib.log == ["begin", "hide 2", "hide 3", "commit"]


class FailingTxStore(Store):
    @contextmanager
    def transaction(self) -> Iterator[None]:
        saved = list(self.hidden)
        yield
        self.hidden[:] = saved
        raise RuntimeError("commit failed")


async def test_failed_transaction_is_refused_and_not_pruned() -> None:
    lib = FailingTxStore()
    changes: list[int] = []
    screen = DedupeScreen(
        lib, similar_provider=provider, on_changed=lambda: changes.append(1)
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await scan(app, pilot)
        await pilot.press("B")
        await answer(app, pilot, 1)
        await answer(app, pilot, "90")
        await pilot.press("y")
        await pilot.pause()
        assert lib.hidden == []
        assert len(screen._all_pairs) == len(LINKS)
        assert changes == [1]
        assert screen._status == (
            "batch hide refused: commit failed; r rescans"
        )
        assert refused(screen)


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 3)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:1].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 24))


async def test_real_store_batch_with_a_vanished_row() -> None:
    with SyxLibrary(":memory:", codec=Codec()) as lib:
        for letter in "ABCDE":
            lib.insert_record(letter.encode() + b"\x01\x02", kind="patch")
        screen = DedupeScreen(lib, similar_provider=provider)
        app = Host(screen)
        async with app.run_test() as pilot:
            await scan(app, pilot)
            lib.discard(3)
            await pilot.press("B")
            await answer(app, pilot, 1)
            await answer(app, pilot, "90")
            await pilot.press("y")
            await pilot.pause()
            assert [r.id for r in lib.list_records()] == [1, 4, 5]
            assert lib.get(2).active is False
            assert "batch hid 1 record(s)" in screen._status
            assert "1 failed (first: row 3: " in screen._status
