# SPDX-License-Identifier: GPL-2.0-or-later
"""Preview worker handoff without device access."""

from __future__ import annotations

from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui import library as ui


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 2)}

    def name(self, record: bytes, kind: str) -> str:
        return "Invented"

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


class Gate:
    def check(self) -> None:
        return None


class Preview:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, str, bool]] = []

    def preview(
        self, record: bytes, kind: str, *, play: bool = False
    ) -> ui.PreviewResult:
        self.calls.append((record, kind, play))
        return ui.PreviewResult(ui.PREVIEW_VERIFIED)


def store() -> SyxLibrary:
    db = SyxLibrary(":memory:", codec=Codec())
    db.insert_record(b"ab", kind="patch", name="A")
    db.insert_record(b"cd", kind="patch", name="B")
    return db


def status(screen: ui.LibraryScreen) -> Static:
    return screen.query_one("#library-status", Static)


async def test_runtime_host_callback_only_and_later_result() -> None:
    calls: list[Any] = []
    with store() as db:
        screen = ui.LibraryScreen(
            db, preview_request=calls.append, write_gate=Gate()
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            assert isinstance(screen, ui.PreviewHost)
            assert screen.preview_source() == (b"ab", "patch")
            assert screen.preview_refusal() is None
            assert screen.play_after_load() is False
            await pilot.press("l")
            assert calls == [screen]
            assert screen._preview_in_flight
            screen.show_preview_result(ui.PreviewResult(ui.PREVIEW_UNVERIFIED))
            assert not screen._preview_in_flight
            assert (
                str(status(screen).render()) == "preview: sent, not read back"
            )
            assert not status(screen).has_class("refused")


async def test_auto_callback_and_debounce_refill_suppression() -> None:
    calls: list[Any] = []
    previewer = Preview()
    with store() as db:
        screen = ui.LibraryScreen(
            db,
            previewer=previewer,
            preview_request=calls.append,
            write_gate=Gate(),
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_toggle_auto_preview()
            assert calls == []
            screen.query_one(DataTable).move_cursor(row=1)
            await pilot.pause(0.6)
            assert calls == [screen]
            screen.refill_keeping_place()
            await pilot.pause(0.6)
            assert calls == [screen]
            assert previewer.calls == []


async def test_manual_and_auto_previewers_are_distinct() -> None:
    manual, auto = Preview(), Preview()
    with store() as db:
        screen = ui.LibraryScreen(
            db, previewer=manual, auto_previewer=auto, write_gate=Gate()
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_preview()
            screen._auto_preview = True
            screen._fire_auto_preview()
            assert manual.calls == [(b"ab", "patch", False)]
            assert auto.calls == [(b"ab", "patch", False)]


async def test_callback_exception_never_falls_back() -> None:
    def request(host: ui.PreviewHost) -> None:
        raise TypeError("worker unavailable")

    previewer = Preview()
    with store() as db:
        screen = ui.LibraryScreen(
            db,
            previewer=previewer,
            preview_request=request,
            write_gate=Gate(),
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_preview()
            assert str(status(screen).render()) == (
                "preview failed: worker unavailable"
            )
            assert previewer.calls == []
            assert status(screen).has_class("refused")


@pytest.mark.parametrize("detail", ["", "[red]transport-only"])
async def test_unverified_is_not_verified_or_refused(detail: str) -> None:
    with store() as db:
        screen = ui.LibraryScreen(db)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.show_preview_result(
                ui.PreviewResult(ui.PREVIEW_UNVERIFIED, detail=detail)
            )
            message = str(status(screen).render())
            assert message == "preview: sent, not read back" + (
                f"; {detail}" if detail else ""
            )
            assert "verified" not in message
            assert not status(screen).has_class("refused")
