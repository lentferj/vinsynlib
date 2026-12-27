"""D01 edge contracts; independent fixtures, no consumer packages."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.dedupe import DedupeScreen, duplicate_groups, keep_best


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 5)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen
        self.answers: list[Any] = []

    def on_mount(self) -> None:
        self.push_screen(self.initial)


def store(name: str = "Beta") -> SyxLibrary:
    lib = SyxLibrary(":memory:", codec=Codec())
    lib.insert_record(b"AA\x01\x02\x03", kind="patch", rating=5)
    lib.insert_record(b"BB\x01\x02\x03", kind="patch", name=name)
    return lib


def test_none_report_and_helper_errors() -> None:
    assert (
        duplicate_groups(SimpleNamespace(duplicate_groups=lambda: None)) == []
    )
    calls: list[int] = []

    def drop(rid: int, *, merge_into: int) -> None:
        assert merge_into == 1
        calls.append(rid)
        if rid == 2:
            raise KeyError(rid)
        if rid == 3:
            raise ValueError("gone")
        if rid == 5:
            raise sqlite3.Error("locked")

    group = SimpleNamespace(
        best=SimpleNamespace(id=1),
        others=[SimpleNamespace(id=i) for i in range(1, 5)],
    )
    lib = SimpleNamespace(discard=drop)
    assert keep_best(lib, group) == 1
    assert calls == [2, 3, 4]
    group.others = [SimpleNamespace(id=5)]
    with pytest.raises(sqlite3.Error, match="locked"):
        keep_best(lib, group)


class Wrapped:
    def __init__(self, lib: Any) -> None:
        self.inner = lib
        self.fail = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def duplicate_groups(self) -> list[Any]:
        if self.fail:
            raise sqlite3.Error("[red]locked[/red]")
        return list(self.inner.duplicate_groups())


async def test_skip_preserves_target_and_literal_name() -> None:
    with store("[red]Beta[/red]") as lib:
        wrapped: Any = Wrapped(lib)
        good = lib.duplicate_groups()[0]

        def broken_tiers(_codec: Any) -> Any:
            raise ValueError("bad")

        broken = SimpleNamespace(
            digest="bad-digest",
            with_tiers=broken_tiers,
        )
        wrapped.duplicate_groups = lambda: [broken, good]
        screen = DedupeScreen(wrapped)
        app = Host(screen)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert "skipped group 1 (bad-digest): bad" in screen._status
            assert screen.query_one(DataTable).get_row_at(0)[0] == "2"
            screen.query_one(DataTable).move_cursor(row=1)
            await pilot.press("m")
            confirm = app.screen
            assert isinstance(confirm, ConfirmScreen)
            assert confirm.prompt_text == (
                "Merge row 2 '\\[red]Beta\\[/red]' into survivor 1? "
                "Annotations are folded in."
            )
            await pilot.press("y")
            assert len(lib.list_records()) == 1


async def test_read_failure_is_refused() -> None:
    with store() as lib:
        wrapped: Any = Wrapped(lib)
        screen = DedupeScreen(wrapped)
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            wrapped.fail = True
            await pilot.press("r")
            assert screen._status == "dedupe refused: [red]locked[/red]"
            assert screen.query_one(DataTable).row_count == 0
            assert screen.query_one("#dedupe-status", Static).has_class(
                "refused"
            )


async def test_stale_group_refuses_without_redirect() -> None:
    with store() as lib:
        changes: list[int] = []
        screen = DedupeScreen(lib, on_changed=lambda: changes.append(1))
        app = Host(screen)
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("k")
            lib.set_rating(2, 5)
            lib.set_favourite(2, True)
            await pilot.press("y")
            assert len(lib.list_records()) == 2
            assert changes == []
            assert screen._status == "keep best refused: selection changed"


async def test_duplicate_dispatch_and_reload_invalidation() -> None:
    with store() as lib:
        screen = DedupeScreen(lib)
        app = Host(screen)
        async with app.run_test() as pilot:
            await pilot.pause()
            screen.action_keep_best()
            screen.action_keep_best()
            await pilot.pause()
            assert len(app.screen_stack) == 3
            screen.action_reload()
            await pilot.press("y")
            assert len(lib.list_records()) == 2
            screen.on_unmount()
            screen.action_hide()
            screen.action_discard()
            assert len(lib.list_records()) == 2


@pytest.mark.parametrize("action", ["discard", "hide", "keep_best"])
async def test_store_mutation_errors_are_styled(action: str) -> None:
    with store() as lib:
        wrapped: Any = Wrapped(lib)

        def broken(*_args: Any, **_kwargs: Any) -> None:
            raise sqlite3.Error("write locked")

        wrapped.discard = broken
        wrapped.hide = broken
        screen = DedupeScreen(wrapped)
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            getattr(screen, f"action_{action}")()
            await pilot.pause()
            if action != "hide":
                await pilot.press("y")
            assert "refused: write locked" in screen._status
            assert screen.query_one("#dedupe-status", Static).has_class(
                "refused"
            )
            assert len(lib.list_records()) == 2


async def test_partial_keep_best_reports_change_once() -> None:
    with store() as lib:
        lib.insert_record(b"CC\x01\x02\x03", kind="patch")
        changes: list[int] = []
        wrapped: Any = Wrapped(lib)
        calls: list[int] = []

        def partial(rid: int, *, merge_into: int) -> None:
            calls.append(rid)
            if len(calls) == 2:
                raise sqlite3.Error("second failed")
            lib.discard(rid, merge_into=merge_into)

        wrapped.discard = partial
        screen = DedupeScreen(wrapped, on_changed=lambda: changes.append(1))
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            await pilot.press("k", "y")
            assert len(lib.list_records()) == 2
            assert changes == [1]
            assert screen._status == "keep best refused: second failed"
            assert screen.query_one(DataTable).row_count == 2


async def test_callback_failure_does_not_repeat_or_hide_error() -> None:
    with store() as lib:
        changes: list[int] = []

        def changed() -> None:
            changes.append(1)
            raise RuntimeError("refill failed")

        screen = DedupeScreen(lib, on_changed=changed)
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            await pilot.press("k", "y")
            assert changes == [1]
            assert len(lib.list_records()) == 1
            assert screen._status == "on_changed refused: refill failed"


async def test_consumed_and_unmounted_confirmation_cannot_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with store() as lib:
        changes: list[int] = []
        screen = DedupeScreen(lib, on_changed=lambda: changes.append(1))
        app = Host(screen)
        captured: list[Any] = []
        original = app.push_screen

        def push(target: Any, callback: Any = None, **kwargs: Any) -> Any:
            if isinstance(target, ConfirmScreen):
                captured.append(callback)
            return original(target, callback, **kwargs)

        monkeypatch.setattr(app, "push_screen", push)
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("k", "y")
            captured[0](True)
            assert changes == [1]
            assert len(lib.list_records()) == 1
            lib.insert_record(b"CC\x01\x02\x03", kind="patch")
            await pilot.press("r", "k")
            screen.on_unmount()
            captured[1](True)
            assert changes == [1]
            assert len(lib.list_records()) == 2
