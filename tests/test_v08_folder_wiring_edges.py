# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""B09: ownership covers the picker and its late callbacks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vinsynlib.ingest import ParsedUnit
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui import library as ui
from vinsynlib.ui.browser import BrowserApp


class Codec(RecordCodec):
    kinds = {"patch": KindSpec("patch", 3)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:1].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 8))


def parse(_files: Any) -> ParsedUnit | None:
    raise AssertionError("no selection has been made")


async def test_active_picker_refuses_mutation_second_i_and_parent_close(
    tmp_path: Path,
) -> None:
    lib = SyxLibrary(":memory:", codec=Codec())
    lib.insert_record(b"A\x01\x02", kind="patch")
    screen = ui.LibraryScreen(
        lib,
        allow_folder_import=True,
        folder_import=ui.FolderImport(parse=parse, start_path=tmp_path),
    )
    app = BrowserApp()
    async with app.run_test() as pilot:
        await app.push_screen(screen)
        await pilot.press("I")
        await pilot.pause()
        picker = app.screen
        stack_len = len(app.screen_stack)
        assert screen.chain_live
        screen.action_import()
        screen.action_erase()
        screen.action_toggle_hide()
        screen.action_quit()
        screen.action_close()
        await pilot.pause()
        assert app.screen is picker
        assert len(app.screen_stack) == stack_len
        assert lib.get(1).active
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is screen
        assert not screen.chain_live
        assert lib.count() == 1


def test_folder_import_is_reexported_from_library() -> None:
    from vinsynlib.ui.folderimport import FolderImport

    assert ui.FolderImport is FolderImport
    assert "FolderImport" in ui.__all__
