# SPDX-License-Identifier: GPL-2.0-or-later
"""Three explicit confirmations before shared-service deletion."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from textual.app import App
from textual.widgets import Input, Static

from vinsynlib import syxdb
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.library import LibraryScreen
from vinsynlib.ui.prompt import PromptScreen


class Codec(syxdb.RecordCodec):
    kinds = {"patch": syxdb.KindSpec("patch", 2)}

    def name(self, record: bytes, kind: str) -> str:
        return "Invented"

    def sound_mask(self, kind: str) -> syxdb.Mask:
        return syxdb.Mask()


class Sidecar:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.write_text('{"links": 2}')
        self.threads: list[int] = []

    def stats(self, path: Path | None = None) -> dict[str, int]:
        self.threads.append(threading.get_ident())
        return dict(json.loads((path or self.path).read_text()))

    def clear(self) -> dict[str, int]:
        before = self.stats()
        self.path.write_text('{"links": 0}')
        return before


def store(path: str = ":memory:") -> syxdb.SyxLibrary:
    db = syxdb.SyxLibrary(path, codec=Codec())
    db.insert_record(b"ab", kind="patch")
    hidden = db.insert_record(b"cd", kind="patch")
    db.hide(hidden)
    return db


def status(screen: LibraryScreen) -> str:
    return str(screen.query_one("#library-status", Static).render())


async def phrase_prompt(pilot: Any) -> None:
    await pilot.press("C")
    assert isinstance(pilot.app.screen, ConfirmScreen)
    await pilot.press("y")
    consequence = pilot.app.screen
    assert isinstance(consequence, ConfirmScreen)
    assert consequence.prompt_text == (
        "Clear the library anyway (step 2 of 3)?\n"
        "This operation cannot be undone from this library.\n"
        "A backup copy is made before anything is removed."
    )
    await pilot.press("y")
    assert isinstance(pilot.app.screen, PromptScreen)
    assert pilot.app.screen._prompt_text == (
        "Final confirmation (step 3 of 3): type "
        "CLEAR LIBRARY exactly to clear the library."
    )


async def test_real_clear_counts_hidden_and_backs_up_sidecar(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "backup"
    allocations: list[int] = []

    def directory() -> Path:
        allocations.append(threading.get_ident())
        return destination

    sidecar = Sidecar(tmp_path / "links.json")
    with store(str(tmp_path / "library.db")) as db:
        screen = LibraryScreen(
            db, backup_dir=directory, clear_sidecars=[sidecar]
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            assert allocations == [] and sidecar.threads == []
            await pilot.press("C")
            scope = pilot.app.screen
            assert isinstance(scope, ConfirmScreen)
            assert str(tmp_path / "library.db") in scope.prompt_text
            assert "2 record(s)" in scope.prompt_text
            assert str(sidecar.path) in scope.prompt_text
            assert "links 2" in scope.prompt_text
            assert screen.chain_live
            assert allocations == []
            await pilot.press("y", "y")
            assert isinstance(pilot.app.screen, PromptScreen)
            assert allocations == []
            pilot.app.screen.query_one(Input).value = "CLEAR LIBRARY"
            await pilot.press("enter")
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert allocations == [threading.get_ident()]
            assert all(t == threading.get_ident() for t in sidecar.threads)
            assert db.count(inactive=True) == 0
            assert sidecar.stats() == {"links": 0}
            assert json.loads((destination / "links.json").read_text()) == (
                {"links": 2}
            )
            with syxdb.SyxLibrary(str(destination / "library.db")) as backup:
                assert backup.count(inactive=True) == 2
            assert status(screen) == (
                f"library cleared: 2 record(s) removed; backup: {destination}"
            )
            assert not screen.chain_live
            assert screen.current_rows() == ()


@pytest.mark.parametrize("step", [1, 2, 3])
async def test_cancel_at_each_step_has_no_destination_or_mutation(
    step: int, tmp_path: Path
) -> None:
    calls: list[int] = []

    def directory() -> Path:
        calls.append(1)
        return tmp_path / "unused"

    with store() as db:
        screen = LibraryScreen(db, backup_dir=directory, clear_sidecars=())
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await pilot.press("C")
            for _ in range(step - 1):
                await pilot.press("y")
            await pilot.press("escape")
            assert pilot.app.screen is screen
            assert status(screen) == "clear library cancelled"
            assert db.count(inactive=True) == 2
            assert calls == []
            assert not screen.chain_live


@pytest.mark.parametrize(
    "phrase", ["clear library", " CLEAR LIBRARY", "CLEAR LIBRARY "]
)
async def test_phrase_exact_no_whitespace_normalization(
    phrase: str, tmp_path: Path
) -> None:
    calls: list[int] = []

    def directory() -> Path:
        calls.append(1)
        return tmp_path

    with store() as db:
        screen = LibraryScreen(db, backup_dir=directory, clear_sidecars=())
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await phrase_prompt(pilot)
            pilot.app.screen.query_one(Input).value = phrase
            await pilot.press("enter")
            assert status(screen) == (
                "clear library refused: type CLEAR LIBRARY exactly"
            )
            assert db.count(inactive=True) == 2
            assert calls == []
            assert not screen.chain_live


async def test_records_only_memory_clear_and_no_midi_gate(
    tmp_path: Path,
) -> None:
    with store() as db:
        screen = LibraryScreen(
            db, backup_dir=lambda: tmp_path / "unused", clear_sidecars=()
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await phrase_prompt(pilot)
            pilot.app.screen.query_one(Input).value = "CLEAR LIBRARY"
            await pilot.press("enter")
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert status(screen) == (
                "library cleared: 2 record(s) removed "
                "(in-memory library, no backup)"
            )
            assert db.count(inactive=True) == 0
            assert not (tmp_path / "unused").exists()


@pytest.mark.parametrize("where", ["directory", "service"])
async def test_clear_error_releases_ownership(
    where: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def directory() -> Path:
        if where == "directory":
            raise OSError("directory failure")
        return tmp_path / "backup"

    def clear(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("service failure")

    monkeypatch.setattr(syxdb, "clear_library", clear)
    with store() as db:
        screen = LibraryScreen(db, backup_dir=directory, clear_sidecars=())
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(screen)
            await pilot.pause()
            await phrase_prompt(pilot)
            pilot.app.screen.query_one(Input).value = "CLEAR LIBRARY"
            await pilot.press("enter")
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert status(screen) == f"clear library refused: {where} failure"
            assert screen.query_one("#library-status", Static).has_class(
                "refused"
            )
            assert db.count(inactive=True) == 2
            assert not screen.chain_live
