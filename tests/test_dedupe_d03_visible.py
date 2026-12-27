"""D03 preview dispatch, structured results and persisted opt-in toggles."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from vinsynlib.config import Settings
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.dedupe import DedupeScreen
from vinsynlib.ui.help import HelpModal
from vinsynlib.ui.library import PreviewResult


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 5)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


def store() -> SyxLibrary:
    lib = SyxLibrary(":memory:", codec=Codec())
    lib.insert_record(b"AA\x01\x02\x03", kind="patch", rating=5)
    lib.insert_record(b"BB\x01\x02\x03", kind="patch")
    return lib


class Host(App[None]):
    def __init__(self, screen: DedupeScreen) -> None:
        super().__init__()
        self.initial = screen

    def on_mount(self) -> None:
        self.push_screen(self.initial)


class Preview:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, str, bool]] = []

    def preview(
        self, record: bytes, kind: str, *, play: bool = False
    ) -> PreviewResult:
        self.calls.append((record, kind, play))
        return PreviewResult("verified", played=play)


async def test_sync_preview_selected_row_and_play() -> None:
    with store() as lib:
        preview = Preview()
        screen = DedupeScreen(
            lib, previewer=preview, write_gate=SimpleNamespace(armed=True)
        )
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            await pilot.press("p", "down", "l")
            assert preview.calls == [(lib.get(2).record, "patch", True)]
            assert screen._status == "preview: loaded and verified"
            assert screen.preview_source() == (lib.get(2).record, "patch")
            assert screen.play_after_load() is True


async def test_callback_precedence_busy_and_frozen_source() -> None:
    with store() as lib:
        preview = Preview()
        calls: list[Any] = []
        screen = DedupeScreen(
            lib,
            previewer=preview,
            preview_request=calls.append,
            write_gate=SimpleNamespace(armed=True),
        )
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            await pilot.press("l", "down", "l")
            assert calls == [screen]
            assert preview.calls == []
            assert screen._status == "preview: busy"
            assert screen.preview_source() == (lib.get(1).record, "patch")
            assert screen.preview_refusal() is None
            screen.show_preview_result(PreviewResult("unverified"))
            assert screen._status == "preview: sent, not read back"
            assert screen.preview_source() == (lib.get(2).record, "patch")
            await pilot.press("l")
            assert calls == [screen, screen]
            screen.show_preview_result(PreviewResult("verified"))


@pytest.mark.parametrize(
    ("outcome", "detail", "played", "message", "refused"),
    [
        (
            "verified",
            "audition failed",
            False,
            "preview: loaded and verified; audition failed",
            False,
        ),
        (
            "verified",
            "hidden detail",
            True,
            "preview: loaded and verified",
            False,
        ),
        ("remap", "map", False, "preview: loaded; map", False),
        ("mismatch", "offset 2", False, "preview mismatch: offset 2", True),
        ("refused", "locked", False, "preview: locked", True),
        ("failed", "timeout", False, "preview failed: timeout", True),
        ("unverified", "", False, "preview: sent, not read back", False),
        ("odd", "x", False, "preview: odd: x", True),
    ],
)
async def test_result_messages(
    outcome: str, detail: str, played: bool, message: str, refused: bool
) -> None:
    with store() as lib:
        screen = DedupeScreen(lib)
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            screen.show_preview_result(PreviewResult(outcome, detail, played))
            assert screen._status == message
            assert (
                screen.query_one("#dedupe-status", Static).has_class("refused")
                is refused
            )


async def test_auto_callback_debounce_no_mount_or_rebuild_preview() -> None:
    with store() as lib:
        sources: list[Any] = []

        def request(host: Any) -> None:
            sources.append(host.preview_source())
            host.show_preview_result(PreviewResult("verified"))

        screen = DedupeScreen(
            lib,
            preview_request=request,
            write_gate=SimpleNamespace(armed=True),
        )
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            assert screen._auto_preview is False
            await pilot.press("a")
            await pilot.pause(0.6)
            assert sources == []
            screen.query_one(DataTable).move_cursor(row=1)
            await pilot.pause(0.2)
            assert sources == []
            await pilot.pause(0.4)
            assert sources == [(lib.get(2).record, "patch")]
            await pilot.press("r")
            await pilot.pause(0.6)
            assert len(sources) == 1


async def test_toggles_shared_and_permission_overrides_persisted(
    tmp_path: Path,
) -> None:
    settings = Settings("dedupe-test")
    path = str(tmp_path / "config.toml")
    settings.save_ui_state("library.autopreview", True, path)
    settings.save_ui_state("library.autoplay", True, path)
    with store() as lib:
        screen = DedupeScreen(
            lib, ui_state=(settings, path), auto_preview=False
        )
        async with Host(screen).run_test() as pilot:
            await pilot.pause()
            assert screen._auto_preview is False
            assert screen.play_after_load() is True
            assert screen.check_action("toggle_auto_preview", ()) is False
            await pilot.press("a", "down", "p")
            await pilot.pause(0.6)
            assert screen._preview_timer is None
            assert settings.load_ui_state("library.autopreview", path) is True
            assert settings.load_ui_state("library.autoplay", path) is False


async def test_help_only_when_passed() -> None:
    with store() as lib:
        screen = DedupeScreen(
            lib, help_sections=(("Keys", (("", "project text"),)),)
        )
        app = Host(screen)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert screen.check_action("help", ()) is True
            await pilot.press("question_mark")
            assert isinstance(app.screen, HelpModal)
