# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent phase/token, busy and read-only scope tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib import syxdb
from vinsynlib.ui import library as ui


class Store:
    path = ":memory:"

    def list_records(self, **filters: Any) -> list[Any]:
        return []


@pytest.mark.parametrize(
    ("sidecars", "directory", "enabled"),
    [(None, True, False), ((), False, False), ((), True, True)],
)
def test_clear_opt_in_distinguishes_none_and_empty(
    sidecars: Any, directory: bool, enabled: bool
) -> None:
    screen = ui.LibraryScreen(
        Store(),
        clear_sidecars=sidecars,
        backup_dir=(lambda: Path("never")) if directory else None,
    )
    assert screen.check_action("clear_library", ()) is enabled


async def test_duplicate_callbacks_only_advance_and_clear_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    callbacks: list[Any] = []
    jobs: list[Any] = []
    directories: list[int] = []
    clears: list[Any] = []

    def directory() -> Path:
        directories.append(1)
        return tmp_path / "backup"

    def clear(db: Any, **kwargs: Any) -> syxdb.ClearReport:
        clears.append((db, kwargs))
        return syxdb.ClearReport(None, 0, (), ":memory:")

    def busy(app: Any, work: Any, done: Any, **kwargs: Any) -> None:
        assert kwargs["thread"] is False
        jobs.append((work, done))

    def push(modal: Any, callback: Any = None, **kwargs: Any) -> None:
        callbacks.append(callback)

    monkeypatch.setattr(syxdb, "clear_library", clear)
    monkeypatch.setattr(ui, "run_busy", busy)
    sidecars: list[syxdb.Sidecar] = []
    db = Store()
    screen = ui.LibraryScreen(
        db, backup_dir=directory, clear_sidecars=sidecars
    )
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        monkeypatch.setattr(pilot.app, "push_screen", push)
        screen.action_clear_library()
        assert len(callbacks) == 1
        screen.action_clear_library()
        assert len(callbacks) == 1
        first = callbacks[0]
        first(True)
        first(True)
        assert len(callbacks) == 2
        second = callbacks[1]
        second(True)
        second(True)
        assert len(callbacks) == 3
        third = callbacks[2]
        third("CLEAR LIBRARY")
        third("CLEAR LIBRARY")
        assert directories == [1] and len(jobs) == 1
        work, done = jobs[0]
        report = work()
        assert work() is None
        done(report, None)
        done(None, RuntimeError("stale"))
        first(True)
        assert clears == [
            (db, {"backup_dir": tmp_path / "backup", "sidecars": ()})
        ]
        assert not screen.chain_live


@pytest.mark.parametrize("step", [0, 1, 2])
async def test_foreign_busy_at_every_callback_refuses_without_destination(
    step: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    callbacks: list[Any] = []
    calls: list[int] = []

    def directory() -> Path:
        calls.append(1)
        return tmp_path

    def push(modal: Any, callback: Any = None, **kwargs: Any) -> None:
        callbacks.append(callback)

    screen = ui.LibraryScreen(Store(), backup_dir=directory, clear_sidecars=())
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        monkeypatch.setattr(pilot.app, "push_screen", push)
        screen.action_clear_library()
        for index in range(step):
            callbacks[index](True)
        screen._chain_live = True
        callbacks[step]("CLEAR LIBRARY" if step == 2 else True)
        assert calls == []
        assert "busy" in str(
            screen.query_one("#library-status", Static).render()
        )
        assert screen._chain_live is True
        screen._chain_live = False
        assert not screen.chain_live


@pytest.mark.parametrize("where", ["records", "stats"])
async def test_scope_read_errors_fail_closed(
    where: str, tmp_path: Path
) -> None:
    class Broken(Store):
        def list_records(self, **filters: Any) -> list[Any]:
            if where == "records" and filters.get("inactive"):
                raise OSError("scope failed")
            return []

    class Sidecar:
        path = tmp_path / "sidecar"

        def stats(self, path: Path | None = None) -> dict[str, int]:
            raise OSError("scope failed")

        def clear(self) -> dict[str, int]:
            raise AssertionError("scope must not mutate")

    screen = ui.LibraryScreen(
        Broken(),
        backup_dir=lambda: tmp_path / "unused",
        clear_sidecars=[Sidecar()],
    )
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_clear_library()
        assert pilot.app.screen is screen
        assert str(screen.query_one("#library-status", Static).render()) == (
            "clear library refused: scope failed"
        )
        assert not screen.chain_live


async def test_unmount_invalidates_phrase_and_deferred_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    callbacks: list[Any] = []
    jobs: list[Any] = []
    clears: list[int] = []

    def push(modal: Any, callback: Any = None, **kwargs: Any) -> None:
        callbacks.append(callback)

    def busy(app: Any, work: Any, done: Any, **kwargs: Any) -> None:
        jobs.append((work, done))

    def clear(*args: Any, **kwargs: Any) -> Any:
        clears.append(1)
        raise AssertionError("unmounted clear")

    monkeypatch.setattr(ui, "run_busy", busy)
    monkeypatch.setattr(syxdb, "clear_library", clear)
    screen = ui.LibraryScreen(
        Store(), backup_dir=lambda: tmp_path, clear_sidecars=()
    )
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        monkeypatch.setattr(pilot.app, "push_screen", push)
        screen.action_clear_library()
        callbacks[0](True)
        callbacks[1](True)
        callbacks[2]("CLEAR LIBRARY")
        screen.on_unmount()
        work, done = jobs[0]
        assert work() is None
        done(None, RuntimeError("late"))
        callbacks[2]("CLEAR LIBRARY")
        assert clears == []
        assert not screen.chain_live


def test_clear_binding_and_conditional_hint() -> None:
    assert any(
        b.key == "C" and b.action == "clear_library"
        for b in ui.LibraryScreen.BINDINGS
    )
    assert not any(h.startswith("C ") for h in ui.KEY_HINTS)
