# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent lifecycle and conditional-backup checks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib.ui import library as ui


class Store:
    def __init__(self) -> None:
        self.backups = 0

    def list_records(self, **filters: Any) -> list[Any]:
        return []

    def backup_to(self, destination: Path, **kwargs: Any) -> list[Any]:
        self.backups += 1
        return []


async def test_unwired_and_busy_precede_provider() -> None:
    screen = ui.LibraryScreen(Store())
    assert screen.check_action("backup_library", ()) is False
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_backup_library()
        assert str(screen.query_one("#library-status", Static).render()) == (
            "no backup directory provider"
        )
        screen._chain_live = True
        screen.action_backup_library()
        assert "busy" in str(
            screen.query_one("#library-status", Static).render()
        )
        screen._chain_live = False


async def test_unmounted_work_and_completion_do_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending: list[Any] = []

    def busy(app: Any, work: Any, done: Any, **kwargs: Any) -> None:
        pending.append((work, done))

    monkeypatch.setattr(ui, "run_busy", busy)
    db = Store()
    screen = ui.LibraryScreen(db, backup_dir=lambda: tmp_path / "backup")
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_backup_library()
        await pilot.app.pop_screen()
        await pilot.pause()
        work, done = pending[0]
        result = work()
        done(result, None)
        done(None, OSError("late error"))
        assert db.backups == 0
        assert not screen.chain_live


def test_backup_binding_is_present_but_hint_conditional() -> None:
    assert any(
        b.key == "B" and b.action == "backup_library"
        for b in ui.LibraryScreen.BINDINGS
    )
    assert not any(h.startswith("B ") for h in ui.KEY_HINTS)
