# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""B09: shared folder opt-in versus the unchanged legacy row seam."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from vinsynlib.ingest import ParsedRecord, ParsedUnit
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui import library as ui
from vinsynlib.ui.browser import BrowserApp


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 3)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:1].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 8))


async def until(pilot: Any, condition: Any) -> None:
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.01)
        await pilot.pause()
    raise AssertionError("screen did not reach the expected state")


def parse(files: Any) -> ParsedUnit:
    file = files[0]
    return ParsedUnit(
        file.display_path,
        (file.provenance,),
        "invented",
        (ParsedRecord("patch", file.local_path.read_bytes()),),
    )


def test_missing_configuration_is_rejected_at_construction() -> None:
    lib = SyxLibrary(":memory:", codec=Codec())
    with pytest.raises(
        ValueError, match="allow_folder_import requires folder_import="
    ):
        ui.LibraryScreen(lib, allow_folder_import=True)


async def test_configuration_alone_does_not_replace_legacy_import() -> None:
    called: list[str] = []

    def legacy() -> list[ui.SourceRow]:
        called.append("legacy")
        return []

    options = ui.FolderImport(parse=parse)
    screen = ui.LibraryScreen(
        SyxLibrary(":memory:", codec=Codec()),
        folder_import=options,
        import_source=legacy,
    )
    app = BrowserApp()
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.press("I")
        await pilot.pause()
        assert called == ["legacy"]
        assert app.screen is screen
        assert app.last_status == "nothing to import"


async def test_enabled_shared_flow_uses_parser_and_main_thread_store(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.syx").write_bytes(b"A\x01\x02")
    options = ui.FolderImport(
        parse=parse, extensions=(".syx",), start_path=tmp_path
    )
    lib = SyxLibrary(":memory:", codec=Codec())
    legacy: list[str] = []
    screen = ui.LibraryScreen(
        lib,
        allow_folder_import=True,
        folder_import=options,
        import_source=lambda: legacy.append("wrong"),
    )
    app = BrowserApp()
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.press("I")
        await until(
            pilot, lambda: type(app.screen).__name__ == "_FolderPicker"
        )
        await pilot.press("ctrl+d")
        await until(
            pilot, lambda: type(app.screen).__name__ == "_FolderChoice"
        )
        await pilot.press("enter")
        await until(pilot, lambda: not screen.chain_live)
        assert not legacy
        assert lib.count() == 1
        (row,) = lib.list_records()
        assert row.source_path == str(tmp_path / "a.syx")
        assert app.screen is screen
