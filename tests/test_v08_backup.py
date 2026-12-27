# SPDX-License-Identifier: GPL-2.0-or-later
"""Backups retain SQLite connection affinity and caller-owned paths."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib.syxdb import SyxLibrary
from vinsynlib.ui import library as ui
from vinsynlib.ui.busy import BusyScreen


async def test_real_backup_with_companion_is_main_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    companion = tmp_path / "links.json"
    companion.write_text("invented")
    destination = tmp_path / "backup"
    calls: list[int] = []
    provider_calls: list[int] = []
    original = SyxLibrary.backup_to

    def backup(self: Any, target: Path, **kwargs: Any) -> Any:
        calls.append(threading.get_ident())
        assert isinstance(app.screen, BusyScreen)
        return original(self, target, **kwargs)

    def directory() -> Path:
        provider_calls.append(threading.get_ident())
        return destination

    monkeypatch.setattr(SyxLibrary, "backup_to", backup)
    with SyxLibrary(str(tmp_path / "library.db")) as db:
        screen = ui.LibraryScreen(
            db, backup_dir=directory, backup_companions=[companion]
        )
        app = App[None]()
        async with app.run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            assert provider_calls == []
            await pilot.press("B")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert calls == [threading.get_ident()]
            assert provider_calls == [threading.get_ident()]
            assert (destination / companion.name).read_text() == "invented"
            assert (destination / "library.db").exists()
            message = str(screen.query_one("#library-status", Static).render())
            assert message.startswith("library backup: ")
            assert f"file(s) in {destination}" in message
            assert not screen.chain_live


async def test_empty_in_memory_backup_message(tmp_path: Path) -> None:
    with SyxLibrary(":memory:") as db:
        screen = ui.LibraryScreen(db, backup_dir=lambda: tmp_path / "unused")
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_backup_library()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert str(
                screen.query_one("#library-status", Static).render()
            ) == ("library backup: nothing to copy (in-memory library)")
            assert not screen.chain_live


async def test_busy_reentry_and_companions_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending: list[Any] = []
    copied: list[Any] = []
    directories: list[int] = []

    class Store:
        def list_records(self, **filters: Any) -> list[Any]:
            return []

        def backup_to(self, destination: Path, **kwargs: Any) -> list[Any]:
            copied.append((destination, kwargs["companions"]))
            return [(Path("a"), destination / "a")]

    def busy(app: Any, work: Any, done: Any, **kwargs: Any) -> None:
        assert kwargs["thread"] is False
        pending.append((work, done))

    def directory() -> Path:
        directories.append(1)
        screen.action_backup_library()
        return tmp_path / "backup"

    monkeypatch.setattr(ui, "run_busy", busy)
    companions = [tmp_path / "one"]
    screen = ui.LibraryScreen(
        Store(), backup_dir=directory, backup_companions=companions
    )
    companions.append(tmp_path / "two")
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_backup_library()
        screen.action_backup_library()
        assert directories == [1] and len(pending) == 1
        assert screen.chain_live
        work, done = pending[0]
        done(work(), None)
        assert copied == [(tmp_path / "backup", (tmp_path / "one",))]
        assert not screen.chain_live
        before = str(screen.query_one("#library-status", Static).render())
        done(None, OSError("stale"))
        assert (
            str(screen.query_one("#library-status", Static).render()) == before
        )


@pytest.mark.parametrize("where", ["directory", "backup", "launch"])
async def test_backup_errors_release_and_are_rendered(
    where: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Store:
        def list_records(self, **filters: Any) -> list[Any]:
            return []

        def backup_to(self, destination: Path, **kwargs: Any) -> list[Any]:
            raise OSError("disk full")

    def directory() -> Path:
        if where == "directory":
            raise ValueError("directory failed")
        return tmp_path / "backup"

    if where == "launch":

        def busy(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("launch failed")

        monkeypatch.setattr(ui, "run_busy", busy)
    screen = ui.LibraryScreen(Store(), backup_dir=directory)
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_backup_library()
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()
        status = screen.query_one("#library-status", Static)
        assert str(status.render()).startswith("library backup failed: ")
        assert status.has_class("refused")
        assert not screen.chain_live
