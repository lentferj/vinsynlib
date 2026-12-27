# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""B08: option handoff, dependency guard, and absence of project adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from textual.widgets import DataTable, Static

from vinsynlib import config
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui import dedupe
from vinsynlib.ui.browser import BrowserApp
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


async def test_hooks_are_passed_not_guessed_or_called(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    passed: list[dict[str, Any]] = []
    real = dedupe.DedupeScreen.__init__

    def spy(self: Any, *args: Any, **kwargs: Any) -> None:
        passed.append(kwargs.copy())
        real(self, *args, **kwargs)

    monkeypatch.setattr(dedupe.DedupeScreen, "__init__", spy)
    settings = config.Settings("invented")
    ui_path = str(tmp_path / "ui.toml")
    gate = object()
    previewer = object()

    def callback(*_args: Any) -> Any:
        raise AssertionError("hooks must not be called when opening dedupe")

    screen = LibraryScreen(
        store(),
        dedupe_screen=True,
        previewer=previewer,  # type: ignore[arg-type]
        preview_request=callback,
        auto_preview=False,
        write_gate=gate,
        similar_provider=callback,
        similar_kind="patch",
        dedupe_compare_lines=callback,
        dedupe_help_sections=(),
        arm_write=callback,
        ui_state_settings=settings,
        ui_state_path=ui_path,
    )
    app = BrowserApp()
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.press("D")
        await pilot.pause()
        assert len(passed) == 1
        opts = passed[0]
        assert opts["previewer"] is previewer
        assert opts["preview_request"] is callback
        assert opts["auto_preview"] is False
        assert opts["write_gate"] is gate
        assert opts["similar_provider"] is callback
        assert opts["similar_kind"] == "patch"
        assert opts["compare_lines"] is callback
        assert opts["help_sections"] == ()
        assert opts["arm_write"] is callback
        assert opts["ui_state"] == (settings, ui_path)
        assert callable(opts["on_changed"])


async def test_opt_in_does_not_bypass_discard_guard() -> None:
    lib = store()
    app = BrowserApp()
    screen = LibraryScreen(
        lib, dedupe_screen=True, discard_guard=lambda _row: "still referenced"
    )
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.press("D")
        await pilot.pause()
        modal = app.screen
        modal.query_one("#dedupe-table", DataTable).move_cursor(row=1)
        await pilot.press("d")
        await pilot.pause()
        assert app.screen is modal
        assert lib.count() == 2
        status = str(modal.query_one("#dedupe-status", Static).render())
        assert "still referenced" in status
