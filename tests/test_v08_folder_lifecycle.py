"""F02 independent lifecycle/adversarial tests with real Textual pilots."""

from __future__ import annotations

import asyncio
import gc
import threading
import weakref
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest
from textual.app import App
from textual.screen import ModalScreen

from vinsynlib.ingest import ParsedRecord, ParsedUnit
from vinsynlib.staging import ImportFile
from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
)
from vinsynlib.ui import folderimport
from vinsynlib.ui.folderimport import (
    FolderImport,
    FolderImportController,
    pick_folder_import,
)
from vinsynlib.ui.ingest import IngestProgressScreen
from vinsynlib.ui.modals import ChoiceScreen
from vinsynlib.ui.picker import FilePickerScreen


class Codec(RecordCodec):
    kinds = {"generic": KindSpec("generic", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return "Invented"

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


class Host:
    def __init__(self, app: App[None], library: SyxLibrary) -> None:
        self.app = app
        self.library = library
        self.is_mounted = True
        self.messages: list[tuple[str, bool]] = []
        self.busy: str | None = None
        self.refills = 0

    def say(self, text: str, *, refused: bool = False) -> None:
        self.messages.append((text, refused))

    def refuse_if_busy(self) -> str | None:
        return self.busy

    def refill_keeping_place(self) -> None:
        self.refills += 1


def parse(files: Sequence[ImportFile]) -> ParsedUnit:
    item = files[0]
    return ParsedUnit(
        item.display_path,
        (item.provenance,),
        "generic",
        (ParsedRecord("generic", item.local_path.read_bytes()),),
    )


@pytest.mark.parametrize("cancel_api", [False, True])
async def test_last_file_stop_cancels_all_and_prevents_overlapping_read(
    tmp_path: Path,
    cancel_api: bool,
) -> None:
    (tmp_path / "input.syx").write_bytes(b"ABCD")
    entered, release = threading.Event(), threading.Event()
    complete: list[object] = []

    def parser(files: Sequence[ImportFile]) -> ParsedUnit:
        entered.set()
        release.wait(5)
        return parse(files)

    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            controller = FolderImportController(
                host, FolderImport(parser, on_complete=complete.append)
            )
            controller.start()
            await pilot.pause()
            assert isinstance(pilot.app.screen, FilePickerScreen)
            pilot.app.screen.dismiss(str(tmp_path))
            assert await asyncio.to_thread(entered.wait, 3)
            await pilot.pause()
            progress = pilot.app.screen
            assert isinstance(progress, IngestProgressScreen)
            if cancel_api:
                controller.cancel()
            else:
                await pilot.press("escape")
            assert controller.active
            controller.start()
            assert pilot.app.screen is progress
            release.set()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert not controller.active
            assert library.count() == 0 and not complete
            assert host.messages[-1] == ("import cancelled", False)


async def test_picker_cancel_remembered_once_double_start_and_busy(
    tmp_path: Path,
) -> None:
    answers: list[tuple[int, str | None, str]] = []
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            options = FolderImport(
                parse,
                start_path=tmp_path,
                on_picked=lambda p, r: answers.append(
                    (threading.get_ident(), p, r)
                ),
            )
            controller = FolderImportController(host, options)
            host.busy = "another chain"
            controller.start()
            assert not controller.active
            assert host.messages[-1] == ("another chain", True)
            host.busy = None
            controller.start()
            await pilot.pause()
            picker = pilot.app.screen
            controller.start()
            assert pilot.app.screen is picker
            await pilot.press("escape")
            await pilot.pause()
            assert not controller.active
            assert answers == [(threading.get_ident(), None, str(tmp_path))]
            assert library.count() == 0


async def test_cancel_picker_closes_it_when_topmost() -> None:
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            base_screen = pilot.app.screen
            controller = FolderImportController(host, FolderImport(parse))
            controller.start()
            await pilot.pause()
            picker = pilot.app.screen
            assert isinstance(picker, FilePickerScreen)

            controller.cancel()
            await pilot.pause()
            assert pilot.app.screen is base_screen
            assert picker not in pilot.app.screen_stack
            assert not controller.active


async def test_cancel_picker_defers_close_when_covered() -> None:
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            base_screen = pilot.app.screen
            controller = FolderImportController(host, FolderImport(parse))
            controller.start()
            await pilot.pause()
            picker = pilot.app.screen
            assert isinstance(picker, FilePickerScreen)

            cover: ModalScreen[None] = ModalScreen()
            await pilot.app.push_screen(cover)
            controller.cancel()
            assert pilot.app.screen is cover
            assert not controller.active

            pilot.app.pop_screen()
            await pilot.pause()
            assert pilot.app.screen is base_screen
            assert picker not in pilot.app.screen_stack


async def test_unmount_invalidates_read_and_does_not_pop_covering_modal(
    tmp_path: Path,
) -> None:
    (tmp_path / "input.syx").write_bytes(b"ABCD")
    entered, release = threading.Event(), threading.Event()

    def parser(files: Sequence[ImportFile]) -> ParsedUnit:
        entered.set()
        release.wait(5)
        return parse(files)

    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            controller = FolderImportController(host, FolderImport(parser))
            controller.start()
            await pilot.pause()
            pilot.app.screen.dismiss(str(tmp_path))
            assert await asyncio.to_thread(entered.wait, 3)
            await pilot.pause()
            cover: ModalScreen[None] = ModalScreen()
            await pilot.app.push_screen(cover)
            host.is_mounted = False
            controller.cancel()
            assert pilot.app.screen is cover
            release.set()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert pilot.app.screen is cover
            assert not controller.active
            assert library.count() == 0 and host.refills == 0
            pilot.app.pop_screen()
            await pilot.pause()
            assert not isinstance(pilot.app.screen, IngestProgressScreen)


async def test_stale_picker_and_policy_callbacks_cannot_repeat_or_commit(
    tmp_path: Path,
) -> None:
    path = tmp_path / "input.syx"
    path.write_bytes(b"ABCD")
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            controller = FolderImportController(host, FolderImport(parse))
            controller.start()
            await pilot.pause()
            old_picker = pilot.app.screen
            old_token = controller._token
            assert old_token is not None
            controller.cancel()
            controller.start()
            await pilot.pause()
            new_picker = pilot.app.screen
            assert isinstance(old_picker, FilePickerScreen)
            controller._picked(old_token, old_picker, str(path))
            assert pilot.app.screen is new_picker and controller.active
            new_picker.dismiss(str(path))
            await pilot.pause()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(pilot.app.screen, ChoiceScreen)
            token = controller._token
            assert token is not None
            # Use a duplicate/stale answer after cancel, no hidden writes.
            controller.cancel()
            batch = folderimport._read_source(
                str(path),
                FolderImport(parse),
                threading.Event(),
                lambda *_: None,
            )
            controller._policy(token, batch, 2)
            await pilot.pause()
            assert library.count() == 0 and not controller.active


async def test_cancel_before_inline_commit_has_zero_writes(
    tmp_path: Path,
) -> None:
    path = tmp_path / "input.syx"
    path.write_bytes(b"ABCD")
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            controller = FolderImportController(host, FolderImport(parse))
            controller.start()
            await pilot.pause()
            pilot.app.screen.dismiss(str(path))
            await pilot.pause()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(pilot.app.screen, ChoiceScreen)
            # Directly emulate answer, cancelling before busy's paint delay.
            pilot.app.screen.dismiss(0)
            pilot.app.call_later(controller.cancel)
            await pilot.pause()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert library.count() == 0 and not controller.active


async def test_unexpected_error_cleans_temp_and_reports_display_path(
    tmp_path: Path,
) -> None:
    path = tmp_path / "source.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("inside.syx", b"ABCD")
    local_paths: list[Path] = []

    def parser(files: Sequence[ImportFile]) -> ParsedUnit:
        local_paths.append(files[0].local_path)
        raise LookupError(f"bad {files[0].local_path}")

    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            controller = FolderImportController(host, FolderImport(parser))
            controller.start()
            await pilot.pause()
            pilot.app.screen.dismiss(str(path))
            await pilot.pause()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert not controller.active and library.count() == 0
            assert host.messages[-1] == ("bad source.zip!inside.syx", True)
            assert all(not local.exists() for local in local_paths)


async def test_convenience_helper_uses_weak_persistent_host_registry(
    tmp_path: Path,
) -> None:
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)
            options = FolderImport(parse, start_path=tmp_path)
            pick_folder_import(host, options)
            await pilot.pause()
            picker = pilot.app.screen
            pick_folder_import(host, FolderImport(parse))
            assert pilot.app.screen is picker
            await pilot.press("escape")
            await pilot.pause()
            retained = weakref.ref(host)
            del host
            gc.collect()
            assert retained() is None


async def test_picked_hook_can_cancel_without_starting_parse(
    tmp_path: Path,
) -> None:
    calls: list[object] = []
    parse_calls: list[object] = []
    with SyxLibrary(":memory:", codec=Codec()) as library:
        async with App[None]().run_test() as pilot:
            host = Host(pilot.app, library)

            def on_picked(*args: Any) -> None:
                controller.cancel()

            controller = FolderImportController(
                host,
                FolderImport(
                    parse_calls.append,
                    on_picked=on_picked,
                ),
            )
            controller.start()
            await pilot.pause()
            pilot.app.screen.dismiss(str(tmp_path))
            await pilot.pause()
            assert not calls and not controller.active
