"""D03 fail-closed gates, callback errors and lifecycle safety."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.similarity import SimilarityReport, SimilarPair
from vinsynlib.ui.dedupe import DedupeScreen
from vinsynlib.ui.library import PreviewResult


class Store:
    codec = object()

    def __init__(self) -> None:
        self.rows = tuple(
            SimpleNamespace(
                id=i, name=f"R{i}", kind="patch", record=bytes([i])
            )
            for i in range(1, 4)
        )
        self.hidden: list[int] = []

    def duplicate_groups(self) -> list[Any]:
        return []

    def list_records(self) -> tuple[Any, ...]:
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


def report(
    rows: tuple[Any, ...],
    _cancel: Callable[[], bool],
    _progress: Callable[[int, int], None],
) -> SimilarityReport:
    return SimilarityReport(
        (
            SimilarPair(rows[0], rows[1], 99, 1),
            SimilarPair(rows[1], rows[2], 98, 2),
        ),
        scanned=3,
    )


async def open_similar(app: Host, pilot: Any) -> None:
    await pilot.press("s")
    await app.workers.wait_for_complete()
    await pilot.pause()


@pytest.mark.parametrize(
    "gate", [None, object(), SimpleNamespace(armed=False)]
)
async def test_missing_unsupported_locked_gate_never_calls_callback(
    gate: Any,
) -> None:
    calls: list[Any] = []
    screen = DedupeScreen(
        Store(),
        similar_provider=report,
        write_gate=gate,
        preview_request=calls.append,
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("l")
        assert calls == []
        assert "preview: " in screen._status
        assert screen.query_one("#dedupe-status", Static).has_class("refused")


async def test_check_precedence_refuse_context_and_gate_exception() -> None:
    contexts: list[str] = []

    def refuse(context: str) -> str:
        contexts.append(context)
        return "locked by check"

    gate = SimpleNamespace(
        armed=True,
        check=lambda: "locked by check",
        refuse=refuse,
    )
    screen = DedupeScreen(
        Store(),
        similar_provider=report,
        write_gate=gate,
        preview_request=lambda _host: pytest.fail("must not request"),
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("l")
        assert contexts == []
        assert screen._status == "preview: locked by check"
        del gate.check
        gate.armed = False
        await pilot.press("l")
        assert contexts == ["the preview"]

        def broken() -> bool:
            raise RuntimeError("gate blew up")

        gate.check = broken
        await pilot.press("l")
        assert screen._status == "preview: gate refused: gate blew up"


async def test_check_none_allows_without_armed_attribute() -> None:
    calls: list[Any] = []
    screen = DedupeScreen(
        Store(),
        similar_provider=report,
        write_gate=SimpleNamespace(check=lambda: None),
        preview_request=calls.append,
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("l")
        assert calls == [screen]
        screen.show_preview_result(PreviewResult("verified"))


async def test_auto_return_to_anchor_cancels_stale_timer() -> None:
    calls: list[Any] = []
    screen = DedupeScreen(
        Store(),
        similar_provider=report,
        write_gate=SimpleNamespace(armed=True),
        preview_request=calls.append,
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("a", "right", "left")
        await pilot.pause(0.6)
        assert calls == []
        assert screen._preview_timer is None


async def test_callback_exception_no_sync_fallback() -> None:
    callbacks: list[Any] = []

    def broken(host: Any) -> None:
        callbacks.append(host)
        raise RuntimeError("[red]broken[/red]")

    screen = DedupeScreen(
        Store(),
        similar_provider=report,
        preview_request=broken,
        previewer=SimpleNamespace(
            preview=lambda *_a, **_kw: pytest.fail("no fallback")
        ),
        write_gate=SimpleNamespace(armed=True),
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("l", "l")
        assert callbacks == [screen, screen]
        assert screen._status == "preview failed: [red]broken[/red]"
        assert not screen._preview_in_flight
        assert screen._request_source is None


async def test_auto_side_then_hide_rebuild_is_silent() -> None:
    sources: list[Any] = []

    def request(host: Any) -> None:
        sources.append(host.preview_source())
        host.show_preview_result(PreviewResult("verified"))

    lib = Store()
    screen = DedupeScreen(
        lib,
        similar_provider=report,
        preview_request=request,
        write_gate=SimpleNamespace(armed=True),
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("a", "right")
        await pilot.pause(0.6)
        assert sources == [(bytes([2]), "patch")]
        await pilot.press("right")
        await pilot.pause(0.6)
        assert len(sources) == 1
        await pilot.press("left", "1")
        await pilot.pause(0.6)
        assert lib.hidden == [1]
        assert len(sources) == 1
        screen.query_one(DataTable).move_cursor(row=0)
        await pilot.pause(0.6)
        assert len(sources) == 1


async def test_auto_teardown_and_late_result_safe() -> None:
    calls: list[Any] = []
    screen = DedupeScreen(
        Store(),
        similar_provider=report,
        preview_request=calls.append,
        write_gate=SimpleNamespace(armed=True),
    )
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        await pilot.press("a", "right")
        screen.on_unmount()
        assert screen._preview_timer is None
        before = screen._status
        screen.show_preview_result(PreviewResult("failed", "late"))
        screen.action_preview()
        await pilot.pause(0.6)
        assert calls == []
        assert screen._status == before


async def test_arm_callback_then_lock_and_disabled_help_hint() -> None:
    gate = SimpleNamespace(armed=False)
    arms: list[Callable[[], None]] = []
    toggles: list[bool] = []

    def toggle() -> None:
        gate.armed = not gate.armed
        toggles.append(gate.armed)

    gate.toggle = toggle
    screen = DedupeScreen(
        Store(), write_gate=gate, arm_write=arms.append, auto_preview=False
    )
    async with Host(screen).run_test() as pilot:
        await pilot.pause()
        hint = str(screen.query_one("#dedupe-hint", Static).render())
        assert "a auto-preview" not in hint and "? help" not in hint
        assert screen.check_action("help", ()) is False
        await pilot.press("w")
        assert len(arms) == 1 and toggles == []
        gate.armed = True
        arms[0]()
        assert screen._status == "write gate ARMED"
        await pilot.press("w")
        assert toggles == [False]
        assert screen._status == "write gate locked"
        screen.on_unmount()
        arms[0]()


async def test_current_completion_ignores_later_progress() -> None:
    screen = DedupeScreen(Store(), similar_provider=report)
    app = Host(screen)
    async with app.run_test() as pilot:
        await open_similar(app, pilot)
        screen._mode = "similar"
        token = object()
        screen._scan_token = token
        screen._scan_done(token, SimilarityReport(scanned=3))
        before = screen._status
        screen._scan_progress(token, 9, 99)
        assert screen._status == before
