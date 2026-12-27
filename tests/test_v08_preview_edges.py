# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent preview safety and preference checks."""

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
    armed = True


class Settings:
    def __init__(self) -> None:
        self.values = {"library.autopreview": True, "library.autoplay": False}
        self.saves: list[str] = []

    def load_ui_state(self, key: str, path: str, **kwargs: Any) -> bool:
        return self.values[key]

    def save_ui_state(self, key: str, value: bool, path: str) -> None:
        self.values[key] = value
        self.saves.append(key)


@pytest.mark.parametrize(
    "blocked", ["chain", "gate", "selection", "in-flight"]
)
async def test_guards_precede_callback(blocked: str) -> None:
    calls: list[Any] = []
    with SyxLibrary(":memory:", codec=Codec()) as db:
        if blocked != "selection":
            db.insert_record(b"ab", kind="patch")
        gate = Gate()
        screen = ui.LibraryScreen(
            db, preview_request=calls.append, write_gate=gate
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen._chain_live = blocked == "chain"
            screen._preview_in_flight = blocked == "in-flight"
            gate.armed = blocked != "gate"
            screen.action_preview()
            assert calls == []
            assert screen.query_one("#library-status", Static).has_class(
                "refused"
            )
            screen._chain_live = False


async def test_disabled_permission_preserves_saved_toggle() -> None:
    settings: Any = Settings()
    calls: list[Any] = []
    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="patch")
        db.insert_record(b"cd", kind="patch")
        screen = ui.LibraryScreen(
            db,
            auto_preview=False,
            preview_request=calls.append,
            write_gate=Gate(),
            ui_state_path="unused",
            ui_state_settings=settings,
        )
        assert not screen._auto_preview
        assert settings.saves == []
        assert screen.check_action("toggle_auto_preview", ()) is False
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_toggle_auto_preview()
            assert "disabled" in str(
                screen.query_one("#library-status", Static).render()
            )
            screen._auto_preview = True
            screen.query_one(DataTable).move_cursor(row=1)
            await pilot.pause()
            assert screen._preview_timer is None
            screen._fire_auto_preview()
            assert calls == []
            screen.action_toggle_auto_play()
            assert settings.values["library.autopreview"] is True
            assert settings.values["library.autoplay"] is True


async def test_auto_callback_error_and_foreground_chain_skip() -> None:
    calls: list[object] = []

    def request(host: ui.PreviewHost) -> None:
        calls.append(host)
        raise RuntimeError("auto failed")

    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="patch")
        screen = ui.LibraryScreen(
            db, preview_request=request, write_gate=Gate()
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen._auto_preview = True
            screen._chain_live = True
            screen._fire_auto_preview()
            assert calls == []
            screen._chain_live = False
            screen._fire_auto_preview()
            assert calls == [screen]
            assert "auto failed" in str(
                screen.query_one("#library-status", Static).render()
            )


def test_host_exports_and_no_gate_fail_closed() -> None:
    assert "PreviewHost" in ui.__all__
    assert "PREVIEW_UNVERIFIED" in ui.__all__
    assert ui.PREVIEW_UNVERIFIED == "unverified"
    with SyxLibrary(":memory:") as db:
        assert "no write gate" in str(ui.LibraryScreen(db).preview_refusal())


@pytest.mark.parametrize("auto", [False, True])
async def test_callback_freezes_source_until_result(auto: bool) -> None:
    calls: list[Any] = []
    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="patch")
        db.insert_record(b"cd", kind="patch")
        screen = ui.LibraryScreen(
            db, preview_request=calls.append, write_gate=Gate()
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen._auto_preview = auto
            if auto:
                screen._fire_auto_preview()
            else:
                screen.action_preview()
            assert calls == [screen]
            assert screen.preview_refusal() is None
            assert screen._preview_in_flight
            screen.query_one(DataTable).move_cursor(row=1)
            await pilot.pause()
            screen.refill_keeping_place()
            assert screen.preview_source() == (b"ab", "patch")
            screen.action_preview()
            screen._fire_auto_preview()
            assert calls == [screen]
            screen.show_preview_result(ui.PreviewResult(ui.PREVIEW_VERIFIED))
            assert not screen._preview_in_flight
            assert screen.preview_source() == (b"cd", "patch")
            screen.action_preview()
            assert calls == [screen, screen]
            screen.show_preview_result(ui.PreviewResult(ui.PREVIEW_VERIFIED))


async def test_late_result_after_unmount_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rendered: list[Any] = []
    with SyxLibrary(":memory:", codec=Codec()) as db:
        db.insert_record(b"ab", kind="patch")
        screen = ui.LibraryScreen(
            db, preview_request=lambda host: None, write_gate=Gate()
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_preview()
            await pilot.app.pop_screen()
            await pilot.pause()
            monkeypatch.setattr(screen, "_say_preview_result", rendered.append)
            screen.show_preview_result(ui.PreviewResult(ui.PREVIEW_VERIFIED))
            assert rendered == []
            assert not screen._preview_in_flight


def test_unsupported_gate_is_not_permission() -> None:
    with SyxLibrary(":memory:") as db:
        refusal = ui.LibraryScreen(db, write_gate=object()).preview_refusal()
        assert refusal == "unsupported write gate: pass check() or armed"
